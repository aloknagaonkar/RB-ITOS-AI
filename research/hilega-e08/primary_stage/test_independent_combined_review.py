"""Actual production policy, isolated owners, synthetic input observations."""
import copy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from datetime import datetime,timedelta

from market_lab.hilega_e08_independent_combined_v1 import (
    CombinedModel, ReviewLedger, LEDGER_NAME, local,
)
from market_lab.hilega_rsi_two_route_v1.engine import Engine

DAY="2026-12-17"
START=local(DAY+"T09:15:00+05:30")
WARM=local("2026-12-16T09:15:00+05:30")


def warm(side="CE"):
    sign=1 if side=="CE" else -1
    out=[]
    for i in range(125):
        p=25000+sign*(-100+i*.5);c=p+sign*.9
        out.append(dict(start=(WARM+timedelta(minutes=3*i)).isoformat(),
                        open=p,high=max(p,c)+.1,low=min(p,c)-.1,close=c))
    return out


def minutes(side="CE", count=375, reverse_from=None):
    sign=1 if side=="CE" else -1
    rows=[];p=25000.
    for i in range(count):
        delta=10.*sign if reverse_from is None or i<reverse_from else -100.*sign
        c=p+delta
        rows.append(dict(timestamp=(START+timedelta(minutes=i)).isoformat(),open=p,
                         high=max(p,c)+.1,low=min(p,c)-.1,close=c))
        p=c
    return rows


def boundary(rows,n=1,delay=1,*,recovered=False,feed_ready=True):
    b=START+timedelta(minutes=3*n);at=(b+timedelta(seconds=delay)).isoformat()
    used=copy.deepcopy(rows[:3*n])
    if n<125:
        used.append(dict(timestamp=rows[3*n]["timestamp"],open=rows[3*n]["open"]))
    return dict(kind="BOUNDARY",boundary=b.isoformat(),source_as_of=at,acquired_at=at,
                processed_at=at,recovered=recovered,feed_ready=feed_ready,minutes=used)


def tick(price, seconds, n=1, age=0, instrument="NSE_INDEX|Nifty 50"):
    at=START+timedelta(minutes=n*3,seconds=seconds)
    return dict(kind="SPOT",instrument=instrument,spot=price,
                exchange_at=(at-timedelta(seconds=age)).isoformat(),
                received_at=at.isoformat(),processed_at=at.isoformat())


def arm_and_exit(m, side="CE"):
    sign=1 if side=="CE" else -1
    ref=25000+sign*30
    m.apply(tick(ref,2));m.apply(tick(ref+sign*45,3))
    return m.apply(tick(ref+sign*25,4))


class StrategyTests(unittest.TestCase):
    def model(self, side="CE", **kw):
        m=CombinedModel(DAY,warm(side),**kw)
        self.addCleanup(m.close)
        return m

    def test_ce_exit_and_fresh_same_side_reentry_existing_engine(self):
        m=self.model()
        base=self.model(trailing_enabled=False)
        rows=minutes()
        first=m.apply(boundary(rows))["decision"]
        base.apply(boundary(rows))
        self.assertEqual(first["events"][0]["side"],"CE")
        self.assertEqual(arm_and_exit(m)["decision"],"E08_MODELED_EXIT")
        self.assertIsNone(m.engine.active)
        self.assertEqual(m.engine.trades[-1]["points"],25.)
        self.assertEqual(base.gate.owner,"BULLISH")
        second=m.apply(boundary(rows,2))["decision"]
        base_second=base.apply(boundary(rows,2))["decision"]
        self.assertEqual(second["events"][0]["event"],"ENTRY")
        self.assertEqual(second["events"][0]["trade_id"],DAY+"-E08C-002")
        self.assertEqual(base_second["events"],[])
        self.assertEqual(base.engine.active["trade_id"],DAY+"-E08C-001")
        self.assertFalse(m.status()["execution_enabled"])
        self.assertFalse(m.status()["broker_orders_sent"])

    def test_pe_symmetric_reentry(self):
        m=self.model("PE");rows=minutes("PE")
        first=m.apply(boundary(rows))["decision"]
        self.assertEqual(first["events"][0]["side"],"PE")
        self.assertEqual(arm_and_exit(m,"PE")["decision"],"E08_MODELED_EXIT")
        self.assertEqual(m.engine.trades[-1]["points"],25.)
        self.assertEqual(m.apply(boundary(rows,2))["decision"]["events"][0]["side"],"PE")

    def test_no_entry_when_original_rules_not_qualified(self):
        m=self.model();rows=minutes()
        m.apply(boundary(rows));arm_and_exit(m)
        # A flat completed candle has no directional colour. Being flat after
        # E08 must not by itself be a new-entry signal.
        for i in range(3,6):
            rows[i].update(open=25030.,high=25031.,low=25029.,close=25030.)
        rows[6]["open"]=25030.
        a=m.apply(boundary(rows,2))["decision"]
        self.assertFalse(any(e["event"]=="ENTRY" for e in a["events"]))
        self.assertIsNone(m.engine.active)

    def test_legacy_exit_before_trailing(self):
        m=self.model();rows=minutes(reverse_from=3)
        m.apply(boundary(rows));m.apply(tick(25030,2))
        a=m.apply(boundary(rows,2))["decision"]
        self.assertTrue(any(e["event"]=="EXIT" for e in a["events"]))
        self.assertNotIn("E08_SPOT_TRAILING",m.engine.trades[0]["exit_reasons"])

    def test_boundary_due_prevents_e08_exit(self):
        m=self.model();m.apply(boundary(minutes(),delay=175))
        m.apply(tick(25030,176));m.apply(tick(25075,177))
        a=m.apply(tick(25055,180))
        self.assertEqual(a["decision"],"BLOCKED")
        self.assertEqual(m.tracker.block_reason,"NATIVE_BOUNDARY_NOT_CURRENT_AT_TRIGGER")
        self.assertEqual(m.gate.owner,"BULLISH")

    def test_feed_gap_blocks_only_e08(self):
        m=self.model();rows=minutes(reverse_from=3)
        m.apply(boundary(rows));m.apply(tick(25030,2));m.apply(tick(25075,3))
        self.assertEqual(m.apply(tick(25055,10))["decision"],"BLOCKED")
        self.assertEqual(m.gate.owner,"BULLISH")
        a=m.apply(boundary(rows,2))["decision"]
        self.assertTrue(any(e["event"]=="EXIT" for e in a["events"]))

    def test_stale_tick_and_disconnection(self):
        for action in ("stale","DISCONNECT","QUEUE_DROP"):
            m=self.model();m.apply(boundary(minutes()));m.apply(tick(25030,2))
            m.apply(tick(25075,3))
            if action=="stale":
                m.apply(tick(25055,4,age=6))
            else:
                m.apply(dict(kind=action,processed_at=(START+timedelta(minutes=3,seconds=4)).isoformat()))
            self.assertNotEqual(m.apply(tick(25055,5))["decision"],"E08_MODELED_EXIT")
            self.assertEqual(m.gate.owner,"BULLISH")

    def test_manual_reset_is_unpriced_and_next_id_unique(self):
        m=self.model();rows=minutes();m.apply(boundary(rows))
        trade_id=m.engine.active["trade_id"]
        m.apply(dict(kind="MANUAL_RESET",trade_id=trade_id,processed_at=(START+timedelta(minutes=3,seconds=2)).isoformat()))
        self.assertIsNone(m.engine.active)
        self.assertIsNone(m.unpriced_exits[0]["exit_price"])
        self.assertEqual(m.engine.trades,[])
        self.assertEqual(m.apply(boundary(rows,2))["decision"]["events"][0]["trade_id"],DAY+"-E08C-002")

    def test_cutoff_closes_without_new_entry(self):
        m=self.model(trailing_enabled=False)
        rows=minutes()
        for n in range(1,126):
            a=m.apply(boundary(rows,n))["decision"]
        self.assertIsNone(m.engine.active)
        self.assertEqual(m.engine.trades[-1]["exit_fill_basis"],"EXACT_1529_CLOSE")
        self.assertFalse(any(e["event"]=="ENTRY" for e in a["events"]))
        self.assertTrue(m.gate.locked)

    def test_disabled_parity_real_native_engine(self):
        m=self.model(trailing_enabled=False);native=Engine(DAY,warm())
        rows=minutes(count=30,reverse_from=18)
        for n in range(1,10):
            inp=boundary(rows,n)
            a=m.apply(inp)["decision"]
            r=rows[3*n-3:3*n];bar=dict(start=r[0]["timestamp"],open=r[0]["open"],
                high=max(x["high"] for x in r),low=min(x["low"] for x in r),close=r[-1]["close"])
            b=native.advance(bar,inp["minutes"])
            # Only the private ID namespace differs.
            strip=lambda es:[{k:v for k,v in e.items() if k!="trade_id"} for e in es]
            self.assertEqual(strip(a["events"]),strip(b["events"]))
            self.assertEqual(a["frame"],b["frame"])
            self.assertEqual(a["entry_evaluation"],b["entry_evaluation"])
            self.assertEqual(a["exit_evaluation"],b["exit_evaluation"])

    def test_no_forming_high_low_close_or_changed_history(self):
        m=self.model();rows=minutes()
        inp=boundary(rows);inp["minutes"][-1]["close"]=99999
        with self.assertRaisesRegex(ValueError,"FORMING_MINUTE_OPEN_ONLY"):m.apply(inp)
        m.apply(boundary(rows))
        inp=boundary(rows,2);inp["minutes"][0]["close"]-=1
        with self.assertRaisesRegex(ValueError,"CONSUMED_CANDLE_CHANGED"):m.apply(inp)

    def test_early_reference_or_duplicate_cannot_force_exit(self):
        m=self.model();m.apply(boundary(minutes()))
        m.apply(tick(25030,1,age=1))
        self.assertIsNone(m.tracker.store.get(m.engine.active["trade_id"]))
        m.apply(tick(25030,2));m.apply(tick(25075,3));m.apply(tick(25075,3))
        self.assertEqual(m.apply(tick(25055,4))["decision"],"E08_MODELED_EXIT")
        self.assertEqual(m.apply(tick(25055,5))["decision"],"NO_ARMED_OWNER")
        self.assertEqual(len(m.engine.trades),1)

    def test_recovered_or_late_boundary_does_not_backfill_entry(self):
        for flags in (dict(recovered=True),dict(delay=181)):
            m=self.model()
            a=m.apply(boundary(minutes(),**flags))["decision"]
            self.assertFalse(a["events"])
            self.assertIsNone(m.engine.active)

    def test_wrong_instrument_rejected(self):
        m=self.model();m.apply(boundary(minutes()))
        with self.assertRaisesRegex(ValueError,"WRONG_SPOT_INSTRUMENT"):
            m.apply(tick(25030,2,instrument="OTHER"))


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/LEDGER_NAME
    def opening(self,**kw):
        r=ReviewLedger(self.path,DAY,warm(),**kw);self.addCleanup(r.close);return r
    def test_restart_does_not_resurrect_closed_owner(self):
        ledger=self.opening()
        ledger.append(boundary(minutes()))
        for p,s in [(25030,2),(25075,3),(25055,4)]:ledger.append(tick(p,s))
        self.assertEqual(ledger.status()["owner"],"NONE")
        ledger.close()
        ledger=self.opening(restart_at=(START+timedelta(minutes=3,seconds=5)).isoformat())
        self.assertEqual(ledger.status()["owner"],"NONE")
        self.assertEqual(ledger.status()["trades"][0]["points"],25.)
        self.assertEqual(ledger.append(boundary(minutes(),2))["decision"]["events"][0]["trade_id"],DAY+"-E08C-002")

    def test_restart_blocks_open_e08_but_preserves_legacy_owner(self):
        ledger=self.opening();ledger.append(boundary(minutes()))
        ledger.append(tick(25030,2));ledger.append(tick(25075,3));ledger.close()
        ledger=self.opening(restart_at=(START+timedelta(minutes=3,seconds=4)).isoformat())
        self.assertEqual(ledger.status()["trailing_block_reason"],"PROCESS_RESTART")
        self.assertEqual(ledger.status()["owner"],"BULLISH")
        self.assertEqual(ledger.append(tick(25055,5))["decision"],"NO_ARMED_OWNER")

    def test_failed_commit_cannot_continue_or_publish_exit(self):
        ledger=self.opening();ledger.append(boundary(minutes()))
        ledger.append(tick(25030,2));ledger.append(tick(25075,3))
        ledger.db.execute("CREATE TRIGGER reject BEFORE INSERT ON review_events BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):ledger.append(tick(25055,4))
        self.assertTrue(ledger.poisoned)
        with self.assertRaisesRegex(ValueError,"REVIEW_REOPEN_REQUIRED"):ledger.status()
        ledger.db.execute("DROP TRIGGER reject")
        ledger.close()
        ledger=self.opening(restart_at=(START+timedelta(minutes=3,seconds=5)).isoformat())
        self.assertEqual(ledger.status()["owner"],"BULLISH")
        self.assertFalse(ledger.status()["trades"])

    def test_tampering_detected(self):
        ledger=self.opening();ledger.append(boundary(minutes()));ledger.close()
        with sqlite3.connect(self.path) as db:db.execute("UPDATE review_events SET hash='bad'")
        with self.assertRaisesRegex(ValueError,"REVIEW_CHAIN_INVALID"):
            self.opening(restart_at=(START+timedelta(minutes=4)).isoformat())

    def test_foreign_database_unchanged(self):
        with sqlite3.connect(self.path) as db:db.execute("CREATE TABLE control(value)")
        before=self.path.read_bytes()
        with self.assertRaisesRegex(ValueError,"FOREIGN_REVIEW_DATABASE"):self.opening()
        self.assertEqual(before,self.path.read_bytes())
        with self.assertRaisesRegex(ValueError,"ISOLATED_REVIEW_DATABASE_NAME_REQUIRED"):
            ReviewLedger(Path(self.tmp.name)/"sim.sqlite",DAY,warm())

    def test_second_writer_rejected(self):
        ledger=self.opening()
        with self.assertRaises(BlockingIOError):self.opening()
        self.assertEqual(ledger.status()["ledger_sequence"],0)


if __name__=="__main__":
    unittest.main()
