"""Narrow closed-session startup qualification; no live files or service changes."""
import json,tempfile,unittest
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
from run_primary_live_shadow import preopen_start_allowed
from market_lab.hilega_e08_shadow_api_v1 import combined_live_status
from live_profile_validation import PRIMARY_MODE,POLICY_ID,VERSION,BOUNDARY_DEFER_V2

class OvernightCutover(unittest.TestCase):
    def test_worker_clock_only_authorized_previous_close_or_same_day_preopen(self):
        day="2026-12-22"
        def at(s,allowed=True):return preopen_start_allowed(datetime.fromisoformat(s+"+05:30"),day,allowed)
        self.assertTrue(at("2026-12-21T15:40:00"))
        self.assertTrue(at("2026-12-21T23:59:59"))
        self.assertFalse(at("2026-12-21T15:39:59"))
        self.assertFalse(at("2026-12-21T22:00:00",False))
        self.assertFalse(at("2026-12-20T22:00:00"))
        self.assertTrue(at("2026-12-22T09:14:29",False))
        self.assertFalse(at("2026-12-22T09:14:30"))
        self.assertFalse(at("2026-12-23T05:30:00"))

    def view(self,*,at="2026-12-21T22:00:00+05:30",config=None,status=None,model=None,stale=False):
        real=datetime;now=real.fromisoformat(at)
        class Clock(real):
            @classmethod
            def now(cls,tz=None):
                return now.astimezone(tz) if tz else now.replace(tzinfo=None)
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp);root=home/"repo";(root/"config").mkdir(parents=True)
            report=home/"e08-20-20-live-validation.overnight";report.mkdir(mode=0o700)
            cfg=dict(model="HILEGA_E08_COMBINED_LIVE_VIEW_V1",profile="20/20",session="2026-12-22",report_directory=str(report),
                     strategy_mode=PRIMARY_MODE,preopen_cutover="PREVIOUS_CLOSED_SESSION_V1")
            cfg.update(config or {})
            m=dict(execution_enabled=False,broker_orders_sent=False,e08_exits=0,trailing_enabled=True,
                   e08_configuration=dict(activation_points=20,trailing_distance_points=20),
                   boundary_policy=BOUNDARY_DEFER_V2,decision_candles=[],owner="NONE",active_trade=None,trades=[],unpriced_exits=[],ledger_sequence=0)
            m.update(model or {})
            s=dict(session="2026-12-22",observation_only=True,validation_only=True,broker_execution_enabled=False,native_owner_mutation=False,
                   status="WAITING_FOR_SESSION",timestamp="2026-12-21T00:00:00+00:00" if stale else now.astimezone(timezone.utc).isoformat(),
                   strategy_mode=PRIMARY_MODE,strategy_id=POLICY_ID,strategy_version=VERSION,primary_profile="20/20",
                   entry_policy_unchanged=True,legacy_exits_retained=True,models={"combined-20-20":m},
                   spot_records=0,market_records=0,spot_ready=False)
            s.update(status or {})
            (root/"config/hilega-e08-combined-live-view.json").write_text(json.dumps(cfg))
            (report/"STATUS.json").write_text(json.dumps(s))
            with patch("market_lab.hilega_e08_shadow_api_v1.repo",return_value=root),patch("pathlib.Path.home",return_value=home),patch("datetime.datetime",Clock):
                return combined_live_status()
    def test_overnight_flat_waiting_state_enabled(self):
        v=self.view()
        self.assertTrue(v["enabled"]);self.assertTrue(v["overnight_preopen_ready"])
        self.assertEqual(v["comparators"],{});self.assertFalse(v["execution_enabled"])
    def test_unapproved_or_early_clock_blocks(self):
        for kw in (dict(config={"preopen_cutover":None}),dict(at="2026-12-21T15:39:59+05:30"),
                   dict(at="2026-12-20T22:00:00+05:30"),dict(stale=True)):
            with self.subTest(kw=kw):self.assertFalse(self.view(**kw)["enabled"])
    def test_active_or_unpriced_overnight_state_blocks(self):
        for m in (dict(owner="BULLISH"),dict(active_trade={"id":"x"}),dict(trades=[{}]),
                  dict(decision_candles=[{}]),dict(ledger_sequence=1),dict(e08_exits=1),dict(unpriced_exits=[{}])):
            with self.subTest(m=m):self.assertFalse(self.view(model=m)["enabled"])
    def test_overnight_live_records_or_unpaused_status_blocks(self):
        for s in (dict(status="VALIDATING_ACTIVE_MODEL_EXITS"),dict(spot_records=1),dict(market_records=1),
                  dict(spot_ready=True),dict(broker_execution_enabled=True)):
            with self.subTest(s=s):self.assertFalse(self.view(status=s)["enabled"])
    def test_next_day_original_view_remains_enabled(self):
        v=self.view(at="2026-12-22T05:30:00+05:30")
        self.assertTrue(v["enabled"]);self.assertNotIn("overnight_preopen_ready",v)
