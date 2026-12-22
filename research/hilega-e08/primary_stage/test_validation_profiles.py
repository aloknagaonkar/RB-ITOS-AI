"""20/20 uses the same owner guard, tracker and legacy priority as 40/20."""
import tempfile
import unittest
from pathlib import Path
from test_independent_combined_review import DAY, warm, minutes, boundary, tick
from market_lab.hilega_e08_independent_combined_v1 import CombinedModel, ReviewLedger, LEDGER_NAME
from market_lab.hilega_e08_spot_trailing_v1 import configured_profile, PROFILE_CONTENT, PROFILE_MARKER, profile_config

class Profiles(unittest.TestCase):
    def test_both_directions_and_exact_activation(self):
        for side, sign in [('CE',1),('PE',-1)]:
            for profile in ('20/20','40/20'):
                with self.subTest(side=side,profile=profile):
                    m=CombinedModel(DAY,warm(side),profile=profile)
                    try:
                        rows=minutes(side)
                        m.apply(boundary(rows))
                        ref=25000+sign*30
                        m.apply(tick(ref,2))
                        m.apply(tick(ref+sign*19.99,3))
                        self.assertFalse(m.status()['trailing_state']['active'])
                        m.apply(tick(ref+sign*20,4))
                        self.assertEqual(m.status()['trailing_state']['active'],profile=='20/20')
                        m.apply(tick(ref+sign*35,5))
                        result=m.apply(tick(ref+sign*15,6))
                        if profile=='20/20':
                            self.assertEqual(result['decision'],'E08_MODELED_EXIT')
                            self.assertEqual(m.engine.trades[-1]['points'],15.)
                            self.assertEqual(m.engine.trades[-1]['e08_profile'],profile)
                            self.assertIsNone(m.engine.active)
                            self.assertEqual(m.apply(boundary(rows,2))['decision']['events'][0]['event'],'ENTRY')
                        else:
                            self.assertIsNotNone(m.engine.active)
                    finally:m.close()
    def test_legacy_exit_priority_and_gap(self):
        for gap in (False,True):
            m=CombinedModel(DAY,warm(),profile='20/20')
            try:
                rows=minutes(reverse_from=3)
                m.apply(boundary(rows));m.apply(tick(25030,2));m.apply(tick(25065,3))
                if gap:
                    self.assertEqual(m.apply(tick(25045,10))['decision'],'BLOCKED')
                m.apply(boundary(rows,2))
                self.assertNotIn('E08_SPOT_TRAILING',m.engine.trades[0]['exit_reasons'])
            finally:m.close()
    def test_profile_is_persisted_and_no_cross_profile_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/LEDGER_NAME
            x=ReviewLedger(p,DAY,warm(),profile='20/20')
            x.append(boundary(minutes()));x.close()
            with self.assertRaisesRegex(ValueError,'REVIEW_SESSION_OR_WARMUP_CHANGED'):
                ReviewLedger(p,DAY,warm(),restart_at=tick(25030,2)['processed_at'])
    def test_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/PROFILE_MARKER
            self.assertEqual(configured_profile(tmp),'40/20')
            p.parent.mkdir()
            p.write_bytes(PROFILE_CONTENT)
            self.assertEqual(configured_profile(tmp),'20/20')
            p.write_text('20')
            with self.assertRaises(ValueError):configured_profile(tmp)
        with self.assertRaises(ValueError):profile_config('20/10')

    def test_advisory_and_matched_20_20(self):
        from datetime import timedelta
        from market_lab.hilega_e08_publisher_adapter_v1 import PublisherE08
        from market_lab.hilega_e08_native_shadow_ledger_v1 import NativeShadowLedger
        from test_native_shadow_ledger import T, PID, row
        with tempfile.TemporaryDirectory() as tmp:
            p=PublisherE08(Path(tmp)/"advisory",profile_config("20/20"))
            q=NativeShadowLedger(Path(tmp)/"matched.sqlite3",profile="20/20")
            try:
                pid=p.observer.position("CE",T,1000,T)
                q.audit(row(1,entry=("CE",PID,1000),published=T),T)
                for sec,price in [(1,1000),(2,1020),(3,1035),(4,1015)]:
                    at=T+timedelta(seconds=sec)
                    f=dict(ltpc=dict(ltp=price,ltt=int(at.timestamp()*1000)))
                    p.tick(f,at);q.tick(f,at,at)
                self.assertEqual(p.store.get(pid)["intent"]["reason"],"E08_SPOT_TRAILING")
                self.assertEqual(q.positions()[0]["modeled_points"],"15")
                self.assertTrue(q.positions()[0]["baseline_open"])
                self.assertFalse(q.positions()[0]["broker_orders_sent"])
                q.verify()
            finally:p.close();q.close()
