import json
import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
from market_lab.hilega_e08_shadow_api_v1 import combined_live_status

class View(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup)
        self.home=Path(self.t.name);self.root=self.home/"repo";(self.root/"config").mkdir(parents=True)
        self.report=self.home/"e08-20-20-live-validation.test";self.report.mkdir(mode=0o700)
        self.day=datetime.now(timezone.utc).astimezone(__import__("zoneinfo").ZoneInfo("Asia/Kolkata")).date().isoformat()
        self.pointer=self.root/"config/hilega-e08-combined-live-view.json"
        self.pointer.write_text(json.dumps(dict(model="HILEGA_E08_COMBINED_LIVE_VIEW_V1",profile="20/20",session=self.day,report_directory=str(self.report))))
        self.model=dict(execution_enabled=False,broker_orders_sent=False,e08_exits=0)
        def m(enabled,a):return dict(self.model,trailing_enabled=enabled,e08_configuration=dict(activation_points=a,trailing_distance_points=20))
        self.status=dict(session=self.day,observation_only=True,validation_only=True,broker_execution_enabled=False,native_owner_mutation=False,
                         status="WAITING_FOR_SESSION",timestamp=datetime.now(timezone.utc).isoformat(),
                         models={"legacy":m(False,40),"combined-40-20":m(True,40),"combined-20-20":m(True,20)})
        self.file=self.report/"STATUS.json"
    def view(self):
        self.file.write_text(json.dumps(self.status))
        with patch("market_lab.hilega_e08_shadow_api_v1.repo",return_value=self.root),patch("pathlib.Path.home",return_value=self.home):
            return combined_live_status()
    def test_active_selected_owner_and_comparators(self):
        v=self.view();self.assertTrue(v["enabled"]);self.assertFalse(v["execution_enabled"])
        self.assertEqual(v["selected"]["e08_configuration"]["activation_points"],20)
        self.assertEqual(set(v["comparators"]),{"legacy","combined-40-20"})
    def test_bad_profile_rejected(self):
        self.status["models"]["combined-20-20"]["e08_configuration"]["activation_points"]=40
        self.assertFalse(self.view()["enabled"])
    def test_fail_closed_invalid_status(self):
        self.status["broker_execution_enabled"]=True
        self.assertFalse(self.view()["enabled"])
    def test_stale_rejected(self):
        self.status["timestamp"]="2026-01-01T00:00:00+00:00"
        self.assertEqual(self.view()["status"],"VALIDATOR_STALE_OR_WRONG_SESSION")
