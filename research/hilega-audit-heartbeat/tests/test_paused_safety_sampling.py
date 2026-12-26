"""Exercise the real checker with a synthetic read-only preparation DB."""
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import sqlite3
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from market_lab.hilega_production_bridge_health_v1 import MODEL

SCRIPT = Path(__file__).resolve().parents[3] / "check-preparation-paused.py"
IST = ZoneInfo("Asia/Kolkata")
COUNTS = ("intents", "sim_orders", "sim_fills", "sim_allocation_reservations",
          "preparation_plans", "preparation_shadow_holds", "preparation_outbox")


class PausedSafetySamplingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.journal = self.root / "data/live-observation/hilega-directional-v1/step-audit.jsonl"
        self.journal.parent.mkdir(parents=True)
        self.journal.touch()
        self.db = self.root / "data/research/hilega-production-workspace/sim.sqlite"
        self.db.parent.mkdir(parents=True)
        maintenance = self.root / "backups/hilega-preparation-activation-cvtlkibq/maintenance.json"
        maintenance.parent.mkdir(parents=True)
        maintenance.write_text(json.dumps({"children": {"api": 1, "worker": 2, "source": 3}}))
        with closing(sqlite3.connect(self.db)) as db, db:
            for table in ("control", "preparation_route", "sim_bridge_health", "preparation_source"):
                db.execute("CREATE TABLE " + table + "(id INTEGER PRIMARY KEY,data TEXT)")
            db.execute("INSERT INTO control VALUES(1,?)",(json.dumps({"mode":"PAUSED"}),))
            db.execute("INSERT INTO preparation_route VALUES(1,?)",(json.dumps({
                "route":"PREPARATION_ONLY","model":"APPLICATION_PREPARATION_ROUTE_V1"}),))
            db.execute("INSERT INTO preparation_source VALUES(1,?)",(json.dumps({
                "path":str(self.journal),"sequence":1,"hash":"verified-record"}),))
            db.execute("INSERT INTO sim_bridge_health VALUES(1,?)",(json.dumps(self.health(60)),))
            for table in COUNTS:db.execute("CREATE TABLE "+table+"(id INTEGER)")
            db.execute("CREATE TABLE preparation_events(seq INTEGER,data TEXT)")

    def health(self, age):
        now = datetime.now(IST)
        return dict(model=MODEL,required=True,pid=3,run_id="test-lease",phase="RUNNING",
                    session_date=now.date().isoformat(),heartbeat_at=(now-timedelta(seconds=age)).isoformat(),
                    source_at=(now-timedelta(hours=1)).isoformat())

    def check(self, refresh=True, unsafe=False):
        def verify(path):
            self.assertEqual(path,self.journal)
            # The full verification occurs here. Simulate a heartbeat arriving
            # during verification; checker must read the new DB row afterwards.
            if refresh:
                with closing(sqlite3.connect(self.db)) as db, db:
                    db.execute("UPDATE sim_bridge_health SET data=? WHERE id=1",
                               (json.dumps(self.health(0)),))
            if unsafe:
                with closing(sqlite3.connect(self.db)) as db, db:db.execute("INSERT INTO preparation_plans VALUES(1)")
            return [{"record_hash":"verified-record"}]
        domain = ModuleType("market_lab.domain");domain.IST=IST
        bridge = ModuleType("market_lab.hilega_production_simulator_bridge_v1");bridge.verified_records=verify
        inventory = ModuleType("managed_processes")
        inventory.inspect=lambda _root:{"active_processes":[{"role":"api","pid":1},
            {"role":"worker","pid":2},{"role":"production-source-worker","pid":3}]}
        modules={domain.__name__:domain,bridge.__name__:bridge,inventory.__name__:inventory}
        old_cwd=os.getcwd();old_path=list(sys.path);out=StringIO()
        try:
            os.chdir(self.root)
            with patch.dict(sys.modules,modules),redirect_stdout(out),self.assertRaises(SystemExit) as result:
                runpy.run_path(str(SCRIPT),run_name="__main__")
        finally:
            os.chdir(old_cwd);sys.path[:]=old_path
        return result.exception.code,json.loads(out.getvalue())

    def test_samples_heartbeat_after_journal_verification(self):
        code,report=self.check()
        self.assertEqual(code,0)
        self.assertEqual(report["status"],"PAUSED_SAFE_WAITING_FOR_FRESH_SOURCE")
        self.assertLess(report["bridge_health"]["heartbeat_age_seconds"],15)
        self.assertFalse(report["production_ready"])

    def test_real_stale_heartbeat_still_blocks(self):
        code,report=self.check(refresh=False)
        self.assertEqual(code,1)
        self.assertEqual(report["status"],"WORKER_HEALTH_REQUIRES_REVIEW")
        self.assertEqual(report["bridge_health"]["status"],"HEARTBEAT_STALE")

    def test_state_change_during_verification_still_blocks(self):
        code,report=self.check(unsafe=True)
        self.assertEqual(code,1)
        self.assertEqual(report["status"],"PAUSED_SAFETY_CHECK_FAILED")
        self.assertEqual(report["activity_counts"]["preparation_plans"],1)


if __name__=="__main__":unittest.main()
