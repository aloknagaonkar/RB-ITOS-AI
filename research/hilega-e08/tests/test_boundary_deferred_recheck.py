"""Deferred E08 claims never preempt a due candle or invent an old fill."""
from datetime import timedelta
from pathlib import Path
import tempfile
import unittest
from market_lab.hilega_e08_native_exit_candidate_v1 import BOUNDARY_DEFER_V2
from market_lab.hilega_e08_independent_combined_v1 import CombinedModel, ReviewLedger, LEDGER_NAME
from market_lab.hilega_e08_native_shadow_ledger_v1 import NativeShadowLedger
from market_lab.hilega_e08_trade_audit_v1 import combined_audit, matched_audit
from test_independent_combined_review import DAY, warm, minutes, boundary, tick
from test_native_shadow_ledger import T, PID, row

class DeferredTests(unittest.TestCase):
    def model(self,side="CE"):
        m=CombinedModel(DAY,warm(side),profile="20/20",boundary_policy=BOUNDARY_DEFER_V2)
        self.addCleanup(m.close)
        return m
    def pending(self,m,side="CE",rows=None):
        sign=1 if side=="CE" else -1
        ref=25000+sign*30;rows=rows or minutes(side)
        m.apply(boundary(rows,delay=175))
        m.apply(tick(ref,176));m.apply(tick(ref+sign*35,177))
        o=m.apply(tick(ref+sign*15,180))
        self.assertEqual(o["decision"],"E08_BOUNDARY_DEFERRED")
        self.assertIsNone(m.tracker.block_reason)
        self.assertEqual(m.tracker.store.get(m.engine.active["trade_id"])["phase"],"OPEN")
        self.assertIsNotNone(m.tracker.boundary_deferred)
        self.assertEqual(len(m.engine.trades),0)
        return rows,ref,sign
    def test_ce_and_pe_wait_then_close_only_on_fresh_crossing(self):
        for side in ("CE","PE"):
            with self.subTest(side=side):
                m=self.model(side);rows,ref,sign=self.pending(m,side)
                m.apply(tick(ref+sign*12,181))
                m.apply(boundary(rows,2,delay=2))
                self.assertEqual(len(m.engine.trades),0)
                # Exchange timestamp precedes the newly confirmed boundary.
                o=m.apply(tick(ref+sign*10,2,n=2,age=3))
                self.assertNotEqual(o["decision"],"E08_MODELED_EXIT")
                o=m.apply(tick(ref+sign*11,3,n=2))
                self.assertEqual(o["decision"],"E08_MODELED_EXIT")
                self.assertEqual(o["boundary_event"],"E08_BOUNDARY_RECHECK_EXIT")
                self.assertEqual(o["trade"]["exit_price"],ref+sign*11)
                self.assertEqual(o["trade"]["exit_time"],tick(ref+sign*11,3,n=2)["processed_at"])
                self.assertEqual(len(m.engine.trades),1)
    def test_recovered_price_clears_defer_and_keeps_ratchet(self):
        m=self.model();rows,ref,sign=self.pending(m)
        m.apply(tick(ref+45,181));m.apply(boundary(rows,2,delay=2))
        o=m.apply(tick(ref+40,3,n=2))
        self.assertEqual(o["decision"],"E08_BOUNDARY_RECHECK_CLEARED")
        self.assertIsNone(m.tracker.boundary_deferred)
        self.assertEqual(m.tracker.store.get(m.engine.active["trade_id"])["trail"],str(ref+25))
        self.assertEqual(m.apply(tick(ref+25,4,n=2))["decision"],"E08_MODELED_EXIT")
    def test_native_exit_has_priority_after_pending(self):
        m=self.model();rows,ref,sign=self.pending(m,rows=minutes(reverse_from=3))
        m.apply(tick(ref+10,181))
        o=m.apply(boundary(rows,2,delay=2))
        self.assertTrue(any(e["event"]=="EXIT" for e in o["decision"]["events"]))
        self.assertNotIn("E08_SPOT_TRAILING",m.engine.trades[0]["exit_reasons"])
        self.assertIsNone(m.tracker.boundary_deferred)
    def test_genuine_gap_prevents_future_recheck(self):
        m=self.model();rows,ref,sign=self.pending(m)
        m.apply(tick(ref+10,186))
        self.assertEqual(m.tracker.block_reason,"SPOT_OBSERVATION_GAP")
        m.apply(boundary(rows,2,delay=7))
        self.assertNotEqual(m.apply(tick(ref,8,n=2))["decision"],"E08_MODELED_EXIT")
    def test_unprocessed_second_boundary_fails_closed(self):
        m=self.model();rows,ref,sign=self.pending(m)
        for sec in range(181,361):
            m.apply(tick(ref+10,sec))
        self.assertIn(m.tracker.block_reason,("NATIVE_BOUNDARY_DEFER_UNAVAILABLE","NATIVE_BOUNDARY_DEFER_TIMEOUT_OR_SKIPPED"))
        self.assertEqual(len(m.engine.trades),0)
    def test_v2_ledger_audit_and_replay_with_v1_meta_protection(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/LEDGER_NAME;l=ReviewLedger(p,DAY,warm(),profile="20/20",boundary_policy=BOUNDARY_DEFER_V2)
            rows=minutes()
            try:
                for event in (boundary(rows,delay=175),tick(25030,176),tick(25065,177),tick(25045,180),
                              tick(25040,181),boundary(rows,2,delay=2),tick(25039,3,n=2)):l.append(event)
                tid=l.model.engine.trades[0]["trade_id"]
                a=combined_audit(p,DAY,tid)
                self.assertEqual(a["exit_reason"],"E08_SPOT_TRAILING")
                self.assertIn("E08_BOUNDARY_DEFERRED",[r["event"] for r in a["timeline"]])
                self.assertEqual(a["modeled_exit_price"],25039)
                self.assertIsNone(a["state"]["boundary_deferred"])
            finally:l.close()
            with self.assertRaisesRegex(ValueError,"REVIEW_SESSION_OR_WARMUP_CHANGED"):
                ReviewLedger(p,DAY,warm(),profile="20/20",restart_at=tick(25039,4,n=2)["processed_at"])
            l=ReviewLedger(p,DAY,warm(),profile="20/20",boundary_policy=BOUNDARY_DEFER_V2,restart_at=tick(25039,4,n=2)["processed_at"])
            try:self.assertEqual(len(l.model.engine.trades),1)
            finally:l.close()
    def native(self,side,kind):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"matched.sqlite3";l=NativeShadowLedger(p,profile="20/20",boundary_policy=BOUNDARY_DEFER_V2)
            sign=1 if side=="CE" else -1
            def spot(sec,price):
                at=T+timedelta(seconds=sec);l.tick(dict(ltpc=dict(ltp=price,ltt=int(at.timestamp()*1000))),at,at)
            try:
                pub=T+timedelta(seconds=175)
                l.audit(row(1,entry=(side,PID,1000),published=pub),pub)
                spot(176,1000);spot(177,1000+sign*35);spot(180,1000+sign*15);spot(181,1000+sign*11)
                pos=l.positions()[0]
                self.assertEqual(pos["phase"],"OPEN");self.assertIsNotNone(pos["boundary_deferred"])
                b=T+timedelta(minutes=3);pub=b+timedelta(seconds=2)
                if kind=="skip":
                    # Keep feed fresh but skip the exact due boundary decision.
                    for sec in range(182,361):spot(sec,1000+sign*10)
                    self.assertEqual(l.positions()[0]["phase"],"BLOCKED");return
                l.audit(row(2,b,published=pub,exit=(side,PID,1001) if kind=="legacy" else None),pub)
                spot(183,1000+sign*10)
                pos=l.positions()[0];self.assertEqual(pos["phase"],"CLOSED")
                self.assertEqual(pos["exit_reason"],"RSI" if kind=="legacy" else "E08_SPOT_TRAILING")
                l.verify();a=matched_audit(p,position_id=PID)
                self.assertIn("E08_BOUNDARY_DEFERRED",[r["event"] for r in a["timeline"]])
                self.assertEqual(a["exit_reason"],pos["exit_reason"])
                self.assertFalse(a["execution_enabled"])
                if kind!="legacy":self.assertEqual(pos["modeled_exit_price"],str(1000+sign*10))
            finally:l.close()
    def test_native_matched_ce_and_pe(self):
        for side in ("CE","PE"):
            for kind in ("legacy","recheck","skip"):
                with self.subTest(side=side,kind=kind):self.native(side,kind)

    def test_actual_replay_wrapper_persists_deferred_evidence_and_audit(self):
        import hashlib
        from unittest.mock import patch
        import e08_independent_feed_tap as tap
        import live_profile_validation as V
        import validate_dec18_live_session as prior
        import qualify_dec18_feed_audit_repair as repair
        from market_lab import hilega_e08_independent_combined_v1 as M
        from test_independent_spot_capture import frame
        from test_independent_combined_review import START
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);path=root/"spot-tape.jsonl";producer=tap.Continuity(DAY)
            previous="0"*64;records=[]
            for seq,(sec,price) in enumerate([(174,25030),(176,25030),(177,25065),(180,25045),(181,25040),(183,25039)],1):
                at=START+timedelta(minutes=3,seconds=sec)
                f=frame(seq,at,price=price)
                r=dict(model=tap.MODEL,sequence=seq,previous_hash=previous,receiver_received_at=at.isoformat(),
                       frame=f,continuity_flags=producer.observe(f,at))
                previous=hashlib.sha256(tap.canonical(r)).hexdigest()
                records.append(dict(r,record_hash=previous))
            path.write_bytes(b"".join(tap.canonical(r)+b"\n" for r in records))
            rows=minutes()
            with patch.object(prior,"DAY",DAY):
                samples,models,_=repair.replay(V,prior,M,tap,warm(),
                    [boundary(rows,delay=175),boundary(rows,2,delay=2)],path,previous,len(records),
                    output=root/"candidate",boundary_policy=BOUNDARY_DEFER_V2)
            m=models["combined-20-20"]
            self.assertEqual(m["e08_exits"],1)
            self.assertEqual([r["event"] for r in m["deferred_boundary_events"]],
                ["E08_BOUNDARY_DEFERRED","NATIVE_BOUNDARY_PROCESSED","E08_BOUNDARY_RECHECK_EXIT"])
            a=combined_audit(root/"candidate/combined-20-20"/LEDGER_NAME,DAY,m["trades"][0]["trade_id"])
            self.assertTrue(a["chain_verified"]);self.assertEqual(a["modeled_exit_price"],25039)

    def test_exact_native_policy_marker_only(self):
        from market_lab.hilega_e08_native_exit_candidate_v1 import configured_boundary_policy,BOUNDARY_BLOCK_V1,BOUNDARY_POLICY_MARKER,BOUNDARY_POLICY_CONTENT
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/BOUNDARY_POLICY_MARKER
            self.assertEqual(configured_boundary_policy(root),BOUNDARY_BLOCK_V1)
            p.parent.mkdir()
            p.write_bytes(b"true")
            with self.assertRaisesRegex(ValueError,"INVALID_E08_NATIVE_BOUNDARY_POLICY_MARKER"):
                configured_boundary_policy(root)
            p.write_bytes(BOUNDARY_POLICY_CONTENT)
            self.assertEqual(configured_boundary_policy(root),BOUNDARY_DEFER_V2)
            target=p.with_name("other")
            p.rename(target);p.symlink_to(target)
            with self.assertRaisesRegex(ValueError,"INVALID_E08_NATIVE_BOUNDARY_POLICY_MARKER"):
                configured_boundary_policy(root)
