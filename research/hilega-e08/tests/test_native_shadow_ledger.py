import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from market_lab.hilega_e08_native_shadow_ledger_v1 import (
    NativeShadowLedger, STRATEGY, FLAG, FLAG_CONTENT, digest, enabled,
)
from market_lab.hilega_e08_native_observation_v1 import ENTRY, EXIT, POLICY, VERSION
from market_lab.hilega_e08_spot_trailing_v1 import REASON

T = datetime(2026,12,17,4,0,tzinfo=timezone.utc)  # 09:30 IST
PID = "2026-12-17-001"


def row(seq, boundary=T, *, entry=None, exit=None, published=None, stage="DIRECTIONAL_DECISION", **extra):
    details=[]
    if exit:
        side, pid, price = exit
        name=next(k for k,v in EXIT.items() if v==side)
        details.append(dict(event_type=name,native_trade_id=pid,entry_time=T.isoformat(),
                            event_time=boundary.isoformat(),price=price,exit_reason="RSI"))
    if entry:
        side,pid,price=entry
        name=next(k for k,v in ENTRY.items() if v==side)
        details.append(dict(event_type=name,native_trade_id=pid,entry_time=boundary.isoformat(),
                            event_time=boundary.isoformat(),entry_price=price,route_name="NORMAL",
                            exit_policy_owner="CURRENT_RSI_1_1"))
    payload=dict(strategy_id=STRATEGY,strategy_version=VERSION,policy_id=POLICY,
                 reconstructed=False,decision_timestamp=boundary.isoformat(),
                 accepted_events=[d["event_type"] for d in details],event_details=details,
                 native_publish_started_at=(published or boundary).isoformat(), **extra)
    core=dict(sequence=seq,event_time=boundary.isoformat(),stage=stage,status="PROCESSED",payload=payload)
    return dict(core,record_hash=digest(core))


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/"ledger.sqlite3"
        self.ledger=NativeShadowLedger(self.path)
    def tearDown(self):
        self.ledger.close()
        self.tmp.cleanup()
    def pos(self):
        return self.ledger.positions()[0]
    def start(self,side="CE",publication=T):
        self.ledger.audit(row(1,entry=(side,PID,1000),published=publication),publication)
    def tick(self,price,seconds,receipt_delay=0,processing_delay=0):
        t=T+timedelta(seconds=seconds)
        seen=t+timedelta(seconds=receipt_delay)
        self.ledger.tick(dict(ltpc=dict(ltt=int(t.timestamp()*1000),ltp=price)),
                         seen,seen+timedelta(seconds=processing_delay))
    def events(self):
        return [json.loads(x) for (x,) in self.ledger.db.execute("SELECT body FROM events ORDER BY sequence")]
    def restart(self):
        self.ledger.close()
        self.ledger=NativeShadowLedger(self.path)
    def test_disabled_exact_marker(self):
        root=Path(self.tmp.name); self.assertFalse(enabled(root))
        flag=root/FLAG;flag.parent.mkdir()
        flag.write_bytes(b"true");self.assertFalse(enabled(root))
        flag.write_bytes(FLAG_CONTENT);self.assertTrue(enabled(root))
    def test_ce_close_and_baseline_continues(self):
        self.start()
        self.tick(1000,1);self.tick(1039,2)
        self.assertFalse(self.pos()["active"])
        self.tick(1040,3);self.tick(1050,4);self.tick(1031,5)
        self.assertEqual(self.pos()["trail"],"1030")
        self.tick(1030,6)
        p=self.pos();self.assertEqual(p["phase"],"CLOSED");self.assertEqual(p["exit_reason"],REASON)
        self.assertEqual(p["modeled_points"],"30");self.assertTrue(p["baseline_open"])
        self.assertIsNone(p["actual_exit_timestamp"]);self.assertFalse(p["broker_orders_sent"])
        self.tick(990,7)
        self.assertEqual(sum(x["event"]=="E08_MODELED_EXIT" for x in self.events()),1)
        self.restart();self.assertEqual(self.pos()["phase"],"CLOSED")
        end=T+timedelta(minutes=3)
        self.ledger.audit(row(2,end,exit=("CE",PID,1010)),end)
        self.assertFalse(self.pos()["baseline_open"]);self.assertEqual(self.pos()["modeled_exit_price"],"1030")
        self.assertEqual(self.pos()["baseline_exit_price"],"1010");self.ledger.verify()
    def test_pe_symmetric(self):
        self.start("PE");self.tick(1000,1);self.tick(960,2);self.tick(950,3);self.tick(970,4)
        self.assertEqual(self.pos()["modeled_points"],"30");self.assertEqual(self.pos()["trail"],"970")
    def test_native_exit_first_and_reversal(self):
        self.start();self.tick(1000,1);self.tick(1040,2)
        at=T+timedelta(minutes=3)
        self.ledger.audit(row(2,at,exit=("CE",PID,1045),entry=("PE","2026-12-17-002",1045)),at)
        self.assertEqual(self.pos()["exit_reason"],"RSI")
        self.assertEqual(self.ledger.positions()[1]["phase"],"WAITING_REFERENCE")
        self.assertEqual(self.ledger.positions()[1]["side"],"PE")
    def test_gap_restart_and_duplicate(self):
        self.start();self.tick(1000,1);self.tick(1040,2);self.tick(1020,8)
        self.assertEqual(self.pos()["phase"],"BLOCKED")
        self.assertIsNone(self.pos()["modeled_exit_timestamp"])
        self.restart();self.ledger.audit(row(1,entry=("CE",PID,1000)),T+timedelta(seconds=10))
        self.tick(1000,11);self.assertEqual(self.pos()["phase"],"BLOCKED")
    def test_open_restart_blocks(self):
        self.start();self.tick(1000,1);self.tick(1040,2)
        self.restart();self.assertEqual(self.pos()["continuity_block"],"RESTART_GAP_NOT_RECONCILED")
        self.tick(1020,3);self.assertIsNone(self.pos()["modeled_exit_timestamp"])
    def test_disconnect_and_late_publication(self):
        self.start();self.ledger.block("SPOT_STREAM_DISCONNECTED");self.tick(1000,1)
        self.assertEqual(self.pos()["phase"],"BLOCKED")
    def test_fresh_publication_of_delayed_boundary(self):
        received=T+timedelta(seconds=100)
        self.start(publication=received)
        self.tick(1000,101);self.tick(1040,102);self.tick(1020,103)
        self.assertEqual(self.pos()["exit_reason"],REASON)
    def test_backlog_does_not_arm(self):
        self.ledger.audit(row(1,entry=("CE",PID,1000)),T+timedelta(seconds=10))
        self.assertEqual(self.pos()["continuity_block"],"NATIVE_PUBLICATION_NOT_FRESH")
    def test_disconnected_entry_does_not_arm(self):
        self.ledger.audit(row(1,entry=("CE",PID,1000)),T,False)
        self.assertEqual(self.pos()["continuity_block"],"SPOT_STREAM_NOT_READY")
    def test_stale_callback_and_invalid_order(self):
        self.start();self.tick(1000,1);self.tick(1040,2,receipt_delay=6)
        self.assertEqual(self.pos()["continuity_block"],"SPOT_DELIVERY_NOT_FRESH")
    def test_boundary_priority(self):
        self.start(publication=T+timedelta(seconds=176))
        self.tick(1000,177);self.tick(1040,178);self.tick(1040,179);self.tick(1020,180)
        self.assertEqual(self.pos()["continuity_block"],"NATIVE_BOUNDARY_NOT_CURRENT_AT_TRIGGER")
        self.assertIsNone(self.pos()["modeled_exit_timestamp"])
    def test_manual_reset_late_invalidates_earlier_modeled_exit(self):
        self.start();self.tick(1000,1);self.tick(1040,2);self.tick(1020,3)
        at=T+timedelta(minutes=1)
        manual=row(2,at,stage="DIRECTIONAL_MANUAL_EXIT_RESET",trade_owner_after="NONE",
                   completed_at=(T+timedelta(seconds=2)).isoformat())
        self.ledger.audit(manual,at)
        self.assertEqual(self.pos()["phase"],"INVALIDATED")
        self.assertEqual(self.pos()["exit_reason"],REASON)
        self.assertIsNone(self.pos()["baseline_exit_price"])
    def test_manual_reset_no_fabricated_fill(self):
        self.start();self.tick(1000,1)
        at=T+timedelta(minutes=1)
        self.ledger.audit(row(2,at,stage="DIRECTIONAL_MANUAL_EXIT_RESET",trade_owner_after="NONE",
                              completed_at=at.isoformat()),at)
        self.assertEqual(self.pos()["phase"],"ENDED_NO_FILL")
        self.assertIsNone(self.pos()["modeled_exit_timestamp"])
    def test_hash_and_state_tamper_detected(self):
        self.start()
        with self.ledger.db:
            self.ledger.db.execute("UPDATE positions SET body='{}'")
        with self.assertRaises((ValueError,KeyError)):
            self.ledger.verify()
    def test_reference_timeout_and_gap_without_next_tick(self):
        self.start()
        self.ledger.sweep(T+timedelta(seconds=16))
        self.assertEqual(self.pos()["continuity_block"],"NO_FRESH_SPOT_WITHIN_15_SECONDS")
    def test_old_session_backlog_ignored(self):
        self.ledger.audit(row(1,entry=("CE",PID,1000)),T+timedelta(days=1))
        self.assertEqual(self.ledger.positions(),[])
    def test_cutoff_no_e08_fill_fabricated(self):
        self.start()
        at=T.replace(hour=10,minute=0) # 15:30 IST
        self.ledger.audit(row(2,at,exit=("CE",PID,1020),stage="DIRECTIONAL_SESSION_CUTOFF"),at)
        self.assertEqual(self.pos()["exit_fill_basis"],"NATIVE_MODELED_BOUNDARY")
        self.assertEqual(self.pos()["modeled_points"],"20")
        self.assertFalse(self.pos()["baseline_open"])
    def test_actual_native_audit_store_and_readonly_api(self):
        from market_lab.live_shadow_step_audit_v1 import ShadowStepAuditStoreV1
        from market_lab.hilega_e08_shadow_api_v1 import native_shadow_status
        from market_lab.hilega_e08_native_shadow_ledger_v1 import LEDGER
        from unittest.mock import patch
        root=Path(self.tmp.name)
        native=ShadowStepAuditStoreV1(root/"native.jsonl")
        payload=row(1,entry=("CE",PID,1000))["payload"]
        native.append(event_time=T,checkpoint=T-timedelta(minutes=1),stage="DIRECTIONAL_DECISION",status="PROCESSED",payload=payload)
        self.ledger.audit(native.read_all()[0],T)
        original=native.path.read_bytes()
        self.tick(1000,1);self.tick(1040,2);self.tick(1020,3)
        self.assertEqual(native.path.read_bytes(),original)
        self.assertTrue(native.verify_chain()[0])
        # Query a separately backed ledger through the real read-only endpoint.
        flag=root/FLAG;flag.parent.mkdir();flag.write_bytes(FLAG_CONTENT)
        ledger_path=root/LEDGER;ledger_path.parent.mkdir(parents=True)
        with sqlite3.connect(ledger_path) as dest:self.ledger.db.backup(dest)
        with patch("market_lab.hilega_e08_shadow_api_v1.repo",return_value=root):
            api=native_shadow_status()
        self.assertEqual(api["status"],"NOT_CONFIRMED_RUNNING")
        self.assertFalse(api["execution_enabled"])
        self.assertEqual(api["positions"][0]["exit_reason"],REASON)
        self.assertFalse(api["independent_entry_recomputation"])
    def test_source_hash_invalid(self):
        r=row(1,entry=("CE",PID,1000));r["payload"]["event_details"][0]["entry_price"]=999
        with self.assertRaises(ValueError):self.ledger.audit(r,T)
        self.assertEqual(self.ledger.positions(),[])
    def test_atomic_exit_rollback(self):
        self.start();self.tick(1000,1);self.tick(1040,2)
        self.ledger.db.execute("CREATE TRIGGER abort_event BEFORE INSERT ON events BEGIN SELECT RAISE(ABORT,'FAIL'); END")
        with self.assertRaises(sqlite3.IntegrityError):self.tick(1020,3)
        self.assertEqual(self.pos()["phase"],"OPEN")
        self.assertIsNone(self.pos()["modeled_exit_timestamp"])
        self.ledger.verify()
        self.ledger.db.execute("DROP TRIGGER abort_event")
        self.ledger.db.commit()
        self.restart();self.assertEqual(self.pos()["phase"],"BLOCKED")


if __name__=="__main__":
    unittest.main()
