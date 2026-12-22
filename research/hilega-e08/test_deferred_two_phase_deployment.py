"""Offline tests for two-phase orchestration. No VM or service commands."""
import datetime as dt
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
P=ROOT.parent/"deliverables"/"deploy_hilega_e08_deferred_live_two_phase_v3.py"
spec=importlib.util.spec_from_file_location("two_phase",P)
D=importlib.util.module_from_spec(spec);spec.loader.exec_module(D)
B=D.module("test_deployment_helpers",D.SOURCES["helpers"])

class TestTwoPhase(unittest.TestCase):
    def stamp(self,day,hour,minute):
        return dt.datetime.fromisoformat(day).replace(hour=hour,minute=minute,tzinfo=D.IST)
    def test_night_window_and_morning_separate(self):
        D.window(True,self.stamp(D.NIGHT,23,30))
        D.window(False,self.stamp(D.DAY,5,30))
        for night,day,h,m in [(True,D.NIGHT,9,0),(True,D.DAY,0,0),(False,D.NIGHT,23,30),(False,D.DAY,8,0),(False,"2026-12-22",5,30)]:
            with self.subTest(night=night,day=day,h=h,m=m),self.assertRaises(RuntimeError):D.window(night,self.stamp(day,h,m))
    def test_night_helper_does_not_authorize_or_restart(self):
        raw=D.recovery_payload(True,False).decode();compile(raw,"night","exec")
        self.assertIn('DAY="2026-12-20"',raw)
        self.assertIn('need(not a.apply,"NIGHT_SOURCE_RESTART_FORBIDDEN")',raw)
        self.assertNotIn('authorize(repo,obs["pid"]);protect()',raw)
        self.assertIn(D.INSTALL["hilega_policy_live/publisher.py"]["before"],raw)
    def test_morning_helper_pins_new_publisher_and_keeps_auth(self):
        raw=D.recovery_payload(False,True).decode();compile(raw,"morning","exec")
        self.assertIn(D.INSTALL["hilega_policy_live/publisher.py"]["after"],raw)
        self.assertNotIn(D.INSTALL["hilega_policy_live/publisher.py"]["before"],raw)
        self.assertIn('authorize(repo,obs["pid"]);protect()',raw)
        self.assertIn('now.time()<clock(8,0)',raw)
    def evidence(self):
        return dict(process_identities_match=True,controller_mode="PAUSED",execution_route="PREPARATION_ONLY",
            activity_counts={n:0 for n in B.REQUIRED_ACTIVITY_COUNTS},local_cash_reservation_count=0,
            bridge_health=dict(pid=45,phase="RUNNING",production_execution_enabled=False,status="SESSION_MISMATCH",
                heartbeat_limit_seconds=15,heartbeat_age_seconds=2.3),broker_reads_performed_by_this_check=False,
            within_configured_entry_clock_window=False,journal_prefix_matches=True,journal_tail_remaining_records=0,
            status="WORKER_HEALTH_REQUIRES_REVIEW",production_ready=False,fresh_signal_admission_verified=False)
    def test_night_lease_mismatch_is_code_only(self):
        R=types.SimpleNamespace(database_safety=lambda p:dict(pid=45,phase="RUNNING",session_date=D.PREVIOUS))
        e=self.evidence()
        self.assertEqual(D.closed_night_sample(B,R,e,1,45,Path("/repo"),D.NIGHT),"PASS")
        self.assertEqual(e["status"],"WORKER_HEALTH_REQUIRES_REVIEW")
        e["journal_tail_remaining_records"]=2
        self.assertEqual(D.closed_night_sample(B,R,e,1,45,Path("/repo"),D.NIGHT),"VERIFIED_JOURNAL_BACKLOG")
        for key,value in [("controller_mode","ARMED"),("production_ready",True),("fresh_signal_admission_verified",True),
                          ("journal_prefix_matches",False),("local_cash_reservation_count",1)]:
            e=self.evidence();e[key]=value
            with self.subTest(key=key),self.assertRaises(RuntimeError):D.closed_night_sample(B,R,e,1,45,Path("/repo"),D.NIGHT)
        for key,value in [("status","HEARTBEAT_STALE"),("heartbeat_age_seconds",16),("production_execution_enabled",True),("pid",46)]:
            e=self.evidence();e["bridge_health"][key]=value
            with self.subTest(key=key),self.assertRaises(RuntimeError):D.closed_night_sample(B,R,e,1,45,Path("/repo"),D.NIGHT)
        e=self.evidence();e["activity_counts"]["sim_orders"]=1
        with self.assertRaises(RuntimeError):D.closed_night_sample(B,R,e,1,45,Path("/repo"),D.NIGHT)
    def test_receipt_rejects_tampered_installed_file(self):
        with tempfile.TemporaryDirectory() as d:
            home=Path(d);repo=home/"repo";repo.mkdir()
            state=home/D.STATE_NAME;state.mkdir(mode=0o700)
            report=home/"e08-deferred-live-cutover.test";report.mkdir(mode=0o700)
            successor=home/"hilega-lifecycle-e08-successor.test";successor.mkdir(mode=0o700)
            ref=dict(successor_launcher=str(successor/"lifecycle_reference_service.py"))
            for path,key in ((successor/"lifecycle_reference_service.py","launcher_sha256"),(successor/"package/cli.py","cli_sha256"),(successor/"package/manifest.json","manifest_sha256")):
                B.atomic(path,key.encode());ref[key]=D.sha(key.encode())
            B.save(report/"REFERENCE-SUCCESSOR.json",ref)
            B.atomic(state/"launcher.py",P.read_bytes())
            installed={}
            for rel,record in D.INSTALL.items():
                p=repo/rel;B.atomic(p,record["bytes"]);installed[str(p)]=record["after"]
            B.atomic(repo/D.POLICY_MARKER,D.POLICY_BODY)
            r=dict(phase="E08_CODE_DEPLOYMENT_PASS",session=D.DAY,policy=D.POLICY,broker_execution_enabled=False,
                controller_mode="PAUSED",capture_initialized=False,qualification_sha256=D.QUAL_SHA,
                launcher_sha256=D.sha(P.read_bytes()),report_directory=str(report),
                reference_receipt_sha256=D.sha(B.read(report/"REFERENCE-SUCCESSOR.json")),installed_files=installed)
            B.save(report/"TRANSACTION.json",r);B.save(state/"INSTALL.json",r)
            self.assertEqual(D.read_receipt(B,home,repo),(r,successor.name))
            target=repo/next(iter(D.INSTALL))
            target.write_bytes(b"unexpected")
            with self.assertRaisesRegex(RuntimeError,"STAGED_FILE_CHANGED"):D.read_receipt(B,home,repo)
    def test_private_receipt_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);real=root/"real";real.mkdir(mode=0o700);p=root/D.STATE_NAME;p.symlink_to(real)
            with self.assertRaises(RuntimeError):D.private_directory(B,p,root,D.STATE_NAME)
if __name__=="__main__":unittest.main()
