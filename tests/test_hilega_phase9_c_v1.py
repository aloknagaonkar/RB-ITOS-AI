"""Offline fixtures for exact display-index, trade projection and cache parity."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from market_lab.hilega_ui_journal_cache_v1 import JournalCache,MAX_CACHE_BYTES,metadata
from market_lab.hilega_directional_trade_dashboard_v1 import project_directional_shadow_dashboard

DAY="2026-12-23";OLD="2026-12-22"
def row(stage="DIRECTIONAL_DECISION",day=DAY,**kwargs):
    return {"stage":stage,"checkpoint":day+"T09:30:00+05:30","status":"PROCESSED",
            "payload":{"session_date":day,"bar_timestamp":day+"T09:30:00+05:30",**kwargs}}
def trade(kind="START",status="ACTIVE",day=DAY,side="BULLISH",version="v1"):
    return row(side+"_OPTION_SHADOW_"+kind,day,status=status,signal_bar=day+"T09:30:00+05:30",
               strategy_version=version,expiry="2026-12-31",
               legs=[dict(instrument_key="NSE_FO|"+str(i),relation_to_atm=i,strike=25000+i*50,
                          entry_open=100,current_points=i,latest_close=100+i,
                          exit_open=100+i if status=="CLOSED" else None,
                          realized_points=i if status=="CLOSED" else None) for i in range(-2,3)])

class CacheTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup)
        self.path=Path(self.t.name)/"journal.jsonl";self.path.touch()
        self.c=JournalCache(self.path,start=False);self.rows=[]
    def append(self,*rows):
        with self.path.open("a") as f:
            for r in rows:f.write(json.dumps(r)+"\n")
        self.rows.extend(rows)
    def refresh(self):
        self.c.refresh()
        self.assertTrue(self.c.ready)
    def dashboard(self):
        self.c.want_dashboard=True;self.c.refresh_dashboard()
        self.assertEqual(self.c.read_dashboard(),project_directional_shadow_dashboard(self.rows))
    def test_exact_reads_and_append(self):
        self.append(row(day=OLD),row(),row("GAP",minute_timestamp=DAY+"T09:31:00"))
        self.refresh();self.assertEqual(self.c.read(),self.rows)
        offset=self.c.offset;read=self.c.bytes_read
        self.refresh();self.assertEqual(self.c.offset,offset);self.assertEqual(self.c.bytes_read,read)
        self.append(row());self.refresh();self.assertEqual(self.c.read(),self.rows)
        self.assertEqual(self.c.bytes_read,self.path.stat().st_size)
    def test_select_session_stage_limit_and_recent(self):
        self.append(row(day="2026-12-21"),row(day=OLD),row(),row("OTHER"))
        self.refresh()
        self.assertEqual(self.c.select(stages={"DIRECTIONAL_DECISION"},day=DAY),self.rows[2:3])
        self.assertEqual(self.c.select(stages={"DIRECTIONAL_DECISION"},limit=2),self.rows[1:3])
        self.assertEqual(self.c.read_recent(2),self.rows[1:])
        self.assertEqual(self.c.latest_candle_session(),DAY)
    def test_three_minute_version(self):
        self.append(row(decision_interval_minutes=3,decision_timestamp=DAY+"T09:30:00",strategy_version="old"))
        self.refresh();self.assertTrue(self.c.has_three_minute(DAY,"old"))
        self.assertFalse(self.c.has_three_minute(DAY,"new"))
        self.append(row("OTHER",decision_interval_minutes=3,decision_timestamp=DAY+"T09:30:00"))
        self.refresh();self.assertTrue(self.c.has_three_minute(DAY,"new"))
    def test_dashboard_first_latest_failure_pending_recovery_release(self):
        self.append(trade("ENTRY_RETRY","FAIL"),trade("START"),trade("UPDATE"),trade("UPDATE"))
        self.refresh();self.dashboard()
        self.append(trade("EXIT","PENDING_EXACT_EXIT"),trade("RECOVERY","CLOSED",day=OLD,side="BEARISH"),
                    trade("START",side="BEARISH"),trade("EXIT","CLOSED",version="v2"))
        self.refresh();self.dashboard()
        self.append(row("BEARISH_OPTION_MANUAL_RELEASE",prior_snapshot={"signal_bar":DAY+"T09:30:00+05:30"}))
        self.refresh();self.dashboard()
    def test_dashboard_tie_order_and_reversal(self):
        self.append(trade("ENTRY_RETRY","FAIL",side="BEARISH"),trade(),trade("START",side="BEARISH"),
                    trade("EXIT","CLOSED"),trade("UPDATE",side="BEARISH"))
        self.refresh();self.dashboard()
    def test_status_bundle_global_count_and_last_state(self):
        self.append(row(day=OLD),row("DIRECTIONAL_LIVE_BOOTSTRAP",day=OLD),row("OTHER",day=OLD),
                    trade(day=OLD),row("OTHER"),row())
        self.refresh();rows,counts=self.c.status_bundle(DAY,OLD)
        self.assertEqual(rows,[self.rows[i] for i in (0,1,3,5)])
        self.assertEqual(counts,{"DIRECTIONAL_DECISION":2,"DIRECTIONAL_LIVE_BOOTSTRAP":1,"OTHER":2,"BULLISH_OPTION_SHADOW_START":1})
    def test_partial_append_never_exposes_partial_record(self):
        self.append(row());self.refresh()
        raw=json.dumps(row()).encode()
        with self.path.open("ab") as f:f.write(raw[:10])
        self.refresh();self.assertEqual(self.c.read(),self.rows)
        with self.path.open("ab") as f:f.write(raw[10:]+b"\n")
        self.rows.append(row());self.refresh();self.assertEqual(self.c.read(),self.rows)
    def test_replacement_truncation_and_rewrite(self):
        self.append(row());self.refresh()
        self.path.write_bytes(b"")
        with self.assertRaises(Exception):self.c.read()
        self.refresh();self.assertEqual(self.c.read(),[])
        self.append(row());self.refresh()
        raw=self.path.read_bytes();self.path.write_bytes(raw.replace(b"PROCESSED",b"RECOVERED"))
        with self.assertRaises(Exception):self.c.read()
        self.refresh();p=self.path.with_suffix(".new");p.write_bytes(raw);p.replace(self.path)
        with self.assertRaises(Exception):self.c.read()
    def test_invalid_json_fails_closed(self):
        self.append(row());self.refresh()
        with self.path.open("ab") as f:f.write(b"{bad}\n")
        with self.assertRaises(ValueError):self.c.refresh()
        with self.assertRaises(Exception):self.c.read()
    def test_missing_journal_and_symlink(self):
        self.path.unlink();self.refresh();self.assertEqual(self.c.read(),[])
        target=self.path.with_suffix(".target");target.touch();self.path.symlink_to(target)
        with self.assertRaises(OSError):self.c.refresh()
    def test_lru_bound(self):
        for i in range(12):self.append(row("S"+str(i),unused="z"*(768*1024)))
        while not self.c.ready:self.c.refresh()
        for i in range(12):self.assertEqual(self.c.select(stages={"S"+str(i)}),[self.rows[i]])
        self.assertLessEqual(self.c.cached_bytes,MAX_CACHE_BYTES)
        self.assertLessEqual(len(self.c.decoded),8)
        self.assertEqual(len(self.c.refs),12)

if __name__=="__main__":unittest.main()
