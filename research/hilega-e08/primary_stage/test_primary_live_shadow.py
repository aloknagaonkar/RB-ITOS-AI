"""One authoritative observation engine, existing entries and both exits."""
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from test_independent_combined_review import DAY, START, warm, minutes, boundary
from live_profile_validation import Compare, PRIMARY_MODE
from market_lab.hilega_e08_native_exit_candidate_v1 import BOUNDARY_DEFER_V2
from market_lab.hilega_three_minute_v1.hilega_combined_policy_v1 import POLICY_ID, VERSION
from test_independent_spot_capture import frame
import e08_independent_feed_tap as tap
from test_combined_live_view import View


class PrimaryLifecycle(unittest.TestCase):
    def test_both_sides_close_actual_owner_once_before_next_boundary(self):
        for side,sign in (("CE",1),("PE",-1)):
            with self.subTest(side=side),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                protected=root/"protected-native-journal"
                protected.write_bytes(b"protected-source-not-for-shadow-writes")
                c=Compare(DAY,root/"shadow",warm(side),primary=True,boundary_policy=BOUNDARY_DEFER_V2)
                producer=tap.Continuity(DAY)
                ref=25000+sign*30
                def feed(seq,sec,spot):
                    at=START+timedelta(minutes=3,seconds=sec)
                    f=frame(seq,at,price=spot)
                    c.frame(dict(frame=f,receiver_received_at=at.isoformat(),
                                 continuity_flags=producer.observe(f,at),record_hash="a"*64),at)
                try:
                    feed(1,0,ref)
                    c.emit(boundary(minutes(side)))
                    feed(2,2,ref)
                    feed(3,3,ref+sign*19)
                    self.assertFalse(c.status()["combined-20-20"]["trailing_state"]["active"])
                    feed(4,4,ref+sign*35)
                    self.assertTrue(c.status()["combined-20-20"]["trailing_state"]["active"])
                    feed(5,5,ref+sign*15)
                    feed(6,6,ref+sign*14)
                    models=c.status()
                    self.assertEqual(set(models),{"combined-20-20"})
                    m=models["combined-20-20"]
                    self.assertEqual(m["owner"],"NONE")
                    self.assertIsNone(m["active_trade"])
                    self.assertEqual(m["e08_exits"],1)
                    self.assertEqual(m["trades"][0]["exit_reasons"],["E08_SPOT_TRAILING"])
                    self.assertEqual(m["trades"][0]["exit_price"],ref+sign*15)
                    self.assertEqual(len(m["decision_candles"]),1)
                    self.assertEqual(m["decision_candles"][0]["owner_after"],side)
                    self.assertFalse(m["execution_enabled"])
                    self.assertEqual(protected.read_bytes(),b"protected-source-not-for-shadow-writes")
                finally:c.close()

    def test_primary_cannot_use_unreviewed_boundary_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError,"PRIMARY_REQUIRES_DEFER_AND_RECHECK"):
                Compare(DAY,Path(tmp),warm(),primary=True)


class PrimaryStatus(View):
    def primary(self):
        cfg=json.loads(self.pointer.read_text())
        cfg["strategy_mode"]=PRIMARY_MODE
        self.pointer.write_text(json.dumps(cfg))
        self.status.update(strategy_mode=PRIMARY_MODE,strategy_id=POLICY_ID,strategy_version=VERSION,
                           primary_profile="20/20",entry_policy_unchanged=True,legacy_exits_retained=True)
        m=self.status["models"]["combined-20-20"]
        m.update(boundary_policy=BOUNDARY_DEFER_V2,decision_candles=[])
        self.status["models"]={"combined-20-20":m}

    def test_single_primary_model_no_alternative(self):
        self.primary()
        v=self.view()
        self.assertTrue(v["enabled"])
        self.assertEqual(v["strategy_mode"],PRIMARY_MODE)
        self.assertEqual(v["strategy_id"],POLICY_ID)
        self.assertEqual(v["comparators"],{})

    def test_primary_mode_cannot_silently_fall_back(self):
        self.primary()
        self.status.pop("strategy_mode")
        self.assertFalse(self.view()["enabled"])

    def test_primary_legacy_exit_contract_required(self):
        self.primary()
        self.status["legacy_exits_retained"]=False
        self.assertFalse(self.view()["enabled"])
