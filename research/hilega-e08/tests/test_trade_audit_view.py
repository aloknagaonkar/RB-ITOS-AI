import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from test_independent_combined_review import DAY,warm,minutes,boundary,tick
from test_native_shadow_ledger import T, PID,row
from datetime import timedelta
from market_lab.hilega_e08_trade_audit_v1 import combined_audit, matched_audit
from market_lab.hilega_e08_independent_combined_v1 import ReviewLedger,LEDGER_NAME
from market_lab.hilega_e08_native_shadow_ledger_v1 import NativeShadowLedger

class TradeAudit(unittest.TestCase):
    def test_combined_both_sides_and_exit(self):
        for side,sign in (("CE",1),("PE",-1)):
            with self.subTest(side=side),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)/LEDGER_NAME;l=ReviewLedger(p,DAY,warm(side),profile="20/20")
                try:
                    ref=25000+sign*30;l.append(boundary(minutes(side)))
                    pid=l.model.engine.active["trade_id"]
                    for sec,spot in [(2,ref),(3,ref+sign*20),(4,ref+sign*35)]:l.append(tick(spot,sec))
                    live=combined_audit(p,DAY,pid)
                    self.assertEqual(live["state"]["trailing_stop"],str(ref+sign*15))
                    self.assertTrue(live["state"]["armed"]);self.assertEqual(live["state"]["favourable_excursion"],"35")
                    self.assertEqual([x["event"] for x in live["timeline"]],["ENTRY","REFERENCE_CAPTURED","E08_ARMED","TRAIL_MOVED"])
                    l.append(tick(ref+sign*15,5));d=combined_audit(p,DAY,pid)
                    self.assertEqual(d["exit_reason"],"E08_SPOT_TRAILING");self.assertEqual(d["state"]["phase"],"CLOSED")
                    self.assertEqual(d["timeline"][-1]["event"],"E08_MODELED_EXIT")
                    self.assertFalse(d["execution_enabled"])
                finally:l.close()
    def test_block_gap_and_legacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/LEDGER_NAME;l=ReviewLedger(p,DAY,warm(),profile="20/20")
            try:
                rows=minutes(reverse_from=3);l.append(boundary(rows));pid=l.model.engine.active["trade_id"]
                l.append(tick(25030,2));l.append(tick(25060,3));l.append(tick(25040,11))
                d=combined_audit(p,DAY,pid);self.assertEqual(d["state"]["block_reason"],"SPOT_OBSERVATION_GAP")
                l.append(boundary(rows,2));d=combined_audit(p,DAY,pid)
                self.assertEqual(d["timeline"][-1]["event"],"LEGACY_EXIT");self.assertNotEqual(d["exit_reason"],"E08_SPOT_TRAILING")
            finally:l.close()
    def test_matched_recorded_profile_and_exact_boundary(self):
        for side,sign in (("CE",1),("PE",-1)):
            with tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)/"matched.sqlite3";l=NativeShadowLedger(p,profile="20/20")
                try:
                    l.audit(row(1,entry=(side,PID,1000),published=T),T)
                    for sec,spot in [(1,1000),(2,1000+sign*20),(3,1000+sign*35),(4,1000+sign*15)]:
                        at=T+timedelta(seconds=sec);l.tick(dict(ltpc=dict(ltp=spot,ltt=int(at.timestamp()*1000))),at,at)
                    d=matched_audit(p,entry_at=T.isoformat(),side=side)
                    self.assertEqual(d["configuration"]["profile"],"20/20")
                    self.assertEqual(d["exit_reason"],"E08_SPOT_TRAILING");self.assertTrue(d["baseline_open"])
                    self.assertEqual(d["timeline"][-1]["event"],"E08_MODELED_EXIT")
                    self.assertEqual(matched_audit(p,entry_at=(T+timedelta(seconds=1)).isoformat(),side=side)["status"],"NO_MATCHED_POSITION")
                    with sqlite3.connect(p) as db:db.execute("UPDATE events SET body='{}' WHERE sequence=1")
                    with self.assertRaises((ValueError,KeyError)):matched_audit(p,position_id=PID)
                finally:l.close()
    def test_tamper_and_no_trade(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/LEDGER_NAME;l=ReviewLedger(p,DAY,warm(),profile="20/20")
            try:
                self.assertEqual(combined_audit(p,DAY,"not-found")["status"],"NO_COMBINED_POSITION")
                l.append(boundary(minutes()))
                pid=l.model.engine.active["trade_id"]
                with sqlite3.connect(p) as db:db.execute("UPDATE review_events SET hash='bad' WHERE seq=1")
                with self.assertRaisesRegex(ValueError,"CHAIN_INVALID"):combined_audit(p,DAY,pid)
            finally:l.close()
    def test_no_feed_at_entry_stays_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/LEDGER_NAME;l=ReviewLedger(p,DAY,warm(),profile="20/20")
            try:
                l.append(boundary(minutes(),feed_ready=False));pid=l.model.engine.active["trade_id"]
                l.append(tick(25030,2));l.append(tick(25090,3))
                d=combined_audit(p,DAY,pid)
                self.assertEqual(d["state"]["phase"],"BLOCKED")
                self.assertEqual(d["state"]["block_reason"],"FEED_NOT_READY_AT_ENTRY")
                self.assertIsNone(d["state"]["reference_spot"]);self.assertIsNone(d["state"]["trailing_stop"])
            finally:l.close()
    def test_original_profile_read_only_and_unrecorded_clock(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"matched.sqlite3";l=NativeShadowLedger(p,profile="40/20")
            try:
                l.audit(row(1,entry=("CE",PID,1000),published=T),T)
                l.block("SPOT_STREAM_DISCONNECTED")
                before=l.db.execute("SELECT sequence,body FROM events").fetchall()
                d=matched_audit(p,position_id=PID)
                self.assertEqual(d["configuration"]["profile"],"40/20")
                self.assertEqual(d["timeline"][-1]["event"],"CONTINUITY_BLOCK")
                self.assertIsNone(d["timeline"][-1]["processed_at"])
                self.assertEqual(before,l.db.execute("SELECT sequence,body FROM events").fetchall())
            finally:l.close()
    def test_endpoint_only_accepts_exact_id_and_fixed_path(self):
        from unittest.mock import patch
        from fastapi import HTTPException
        from market_lab.hilega_e08_shadow_api_v1 import combined_live_trade_audit,native_shadow_trade_audit
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp);root=home/"repo";(root/"config").mkdir(parents=True)
            report=home/"e08-20-20-live-validation.test";(report/"combined-20-20").mkdir(parents=True);report.chmod(0o700)
            pointer=root/"config/hilega-e08-combined-live-view.json"
            cfg=dict(model="HILEGA_E08_COMBINED_LIVE_VIEW_V1",profile="20/20",session=DAY,report_directory=str(report))
            pointer.write_text(json.dumps(cfg))
            l=ReviewLedger(report/"combined-20-20"/LEDGER_NAME,DAY,warm(),profile="20/20")
            try:
                with patch("market_lab.hilega_e08_shadow_api_v1.repo",return_value=root),patch("pathlib.Path.home",return_value=home):
                    self.assertEqual(combined_live_trade_audit(DAY+"-E08C-999999")["status"],"NO_COMBINED_POSITION")
                    self.assertEqual(native_shadow_trade_audit(position_id="not-found")["status"],"NO_MATCHED_POSITION")
                    with self.assertRaises(HTTPException):combined_live_trade_audit("../bad")
                    cfg["report_directory"]=str(home);pointer.write_text(json.dumps(cfg))
                    with self.assertRaises(HTTPException):combined_live_trade_audit(DAY+"-E08C-999999")
            finally:l.close()

    def test_archived_combined_trade_audit_is_readonly(self):
        from unittest.mock import patch
        from fastapi import HTTPException
        from market_lab.hilega_e08_shadow_api_v1 import combined_live_trade_audit
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp);root=home/"repo";(root/"config").mkdir(parents=True)
            report=home/"e08-20-20-live-validation.old";(report/"combined-20-20").mkdir(parents=True);report.chmod(0o700)
            old=dict(model="HILEGA_E08_COMBINED_LIVE_VIEW_V1",profile="20/20",session=DAY,report_directory=str(report))
            active=dict(old,session="2026-12-21",report_directory=str(home/"e08-20-20-live-validation.new"))
            (root/"config/hilega-e08-combined-live-view.json").write_text(json.dumps(active))
            archive=root/("config/hilega-e08-combined-live-view-"+DAY+".json")
            archive.write_text(json.dumps(old))
            l=ReviewLedger(report/"combined-20-20"/LEDGER_NAME,DAY,warm(),profile="20/20")
            try:
                l.append(boundary(minutes()));tid=l.model.engine.active["trade_id"]
                before=l.db.execute("SELECT seq,body,hash FROM review_events").fetchall()
                with patch("market_lab.hilega_e08_shadow_api_v1.repo",return_value=root),patch("pathlib.Path.home",return_value=home):
                    proof=combined_live_trade_audit(tid)
                    self.assertTrue(proof["chain_verified"]);self.assertEqual(proof["live_status"],"HISTORICAL_SESSION")
                    self.assertFalse(proof["live_confirmed"]);self.assertFalse(proof["execution_enabled"])
                    self.assertEqual(l.db.execute("SELECT seq,body,hash FROM review_events").fetchall(),before)
                    archive.unlink()
                    with self.assertRaises(HTTPException):combined_live_trade_audit(tid)
            finally:l.close()

    def test_combined_has_separate_bounded_event_budget(self):
        from unittest.mock import patch
        from market_lab import hilega_e08_trade_audit_v1 as audit
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/LEDGER_NAME;l=ReviewLedger(p,DAY,warm(),profile="20/20")
            try:
                l.append(boundary(minutes()));tid=l.model.engine.active["trade_id"]
                l.append(tick(25030,2))
                with patch.object(audit,"MAX_EVENTS",1),patch.object(audit,"MAX_COMBINED_EVENTS",2):
                    self.assertTrue(audit.combined_audit(p,DAY,tid)["chain_verified"])
                with patch.object(audit,"MAX_COMBINED_EVENTS",1):
                    with self.assertRaisesRegex(ValueError,"AUDIT_RESOURCE_LIMIT"):
                        audit.combined_audit(p,DAY,tid)
            finally:l.close()
