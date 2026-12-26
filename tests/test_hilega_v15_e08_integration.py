"""Exercise V1.5 with the actual E08 ledger and staged profile-aware gate.

The old 09:18 fixtures stay unchanged. No synthetic owner injection, live
files, broker calls, or rewriting historical tests.
"""
from datetime import timedelta
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'backend'), str(ROOT/'research/hilega-e08/tests')]
from market_lab import hilega_e08_independent_combined_v1 as model
from market_lab.hilega_rsi_two_route_v1 import VERSION
from market_lab.hilega_e08_native_exit_candidate_v1 import BOUNDARY_DEFER_V2
from test_independent_combined_review import DAY, START, warm, minutes, boundary, tick

spec = importlib.util.spec_from_file_location(
    'market_lab.hilega_three_minute_v1._v15_qualification_gate',
    ROOT/'research/hilega-e08/upgrade_v15_stage/hilega_combined_policy_v1.py')
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

def trend(side, start=12, reverse=None):
    sign = 1 if side == 'CE' else -1
    rows = minutes(side)
    p = 25000.
    for i, row in enumerate(rows):
        delta = 0 if i < start else sign * (-100 if reverse is not None and i >= reverse else 10)
        c = p + delta
        row.update(open=p, close=c, high=max(p,c)+.1, low=min(p,c)-.1)
        p = c
    return rows

class V15E08(unittest.TestCase):
    def setUp(self):
        self.assertEqual(gate.VERSION, VERSION)
        self.assertEqual(model.VERSION, VERSION)
        self.patch = patch.object(model, 'NativeGate', gate.NativeGate)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def make(self, side):
        m = model.CombinedModel(DAY, warm(side), profile='20/20', boundary_policy=BOUNDARY_DEFER_V2)
        self.addCleanup(m.close)
        return m

    def opening(self, m, rows, delay=1):
        for n in range(1,5):
            a=m.apply(boundary(rows,n))['decision']
            self.assertFalse(a['events'])
            self.assertIsNone(m.engine.active)
        a=m.apply(boundary(rows,5,delay=delay))['decision']
        self.assertEqual([e['event'] for e in a['events']], ['ENTRY'])
        self.assertEqual(m.engine.active['entry_time'], (START+timedelta(minutes=15)).isoformat())
        return m.engine.active['entry_price']

    def test_both_sides_actual_0930_entry_and_exact_20_20_exit(self):
        for side,sign in (('CE',1),('PE',-1)):
            with self.subTest(side=side):
                m=self.make(side);rows=trend(side)
                ref=self.opening(m,rows)
                self.assertEqual(m.engine.active['side'],side)
                m.apply(tick(ref,2,n=5))
                m.apply(tick(ref+sign*19.99,3,n=5))
                self.assertFalse(m.status()['trailing_state']['active'])
                m.apply(tick(ref+sign*20,4,n=5))
                self.assertTrue(m.status()['trailing_state']['active'])
                m.apply(tick(ref+sign*35,5,n=5))
                self.assertNotEqual(m.apply(tick(ref+sign*15.01,6,n=5))['decision'],'E08_MODELED_EXIT')
                self.assertEqual(m.apply(tick(ref+sign*15,7,n=5))['decision'],'E08_MODELED_EXIT')
                self.assertEqual(m.engine.trades[-1]['points'],15.)
                self.assertIsNone(m.engine.active)
                self.assertEqual(m.apply(tick(ref+sign*15,8,n=5))['decision'],'NO_ARMED_OWNER')
                self.assertFalse(m.status()['broker_orders_sent'])

    def test_pre0930_even_with_qualified_directional_candles(self):
        for side in ('CE','PE'):
            m=self.make(side);rows=minutes(side)
            for n in range(1,5):
                a=m.apply(boundary(rows,n))['decision']
                self.assertFalse(a['events'])
                self.assertFalse(a['entry_evaluation'][side]['entry_window_open'])
            self.assertIsNone(m.engine.active)

    def test_disconnect_never_rearms_active_owner(self):
        for side,sign in (('CE',1),('PE',-1)):
            m=self.make(side);ref=self.opening(m,trend(side))
            m.apply(tick(ref,2,n=5));m.apply(tick(ref+sign*35,3,n=5))
            m.apply(dict(kind='DISCONNECT',processed_at=(START+timedelta(minutes=15,seconds=4)).isoformat()))
            self.assertNotEqual(m.apply(tick(ref+sign*15,5,n=5))['decision'],'E08_MODELED_EXIT')
            self.assertIsNotNone(m.engine.active)
            self.assertIsNotNone(m.status()['trailing_block_reason'])

    def pending(self, side, reverse=None):
        m=self.make(side);rows=trend(side,reverse=reverse)
        sign=1 if side=='CE' else -1
        ref=self.opening(m,rows,delay=175)
        m.apply(tick(ref,176,n=5))
        m.apply(tick(ref+sign*35,177,n=5))
        self.assertEqual(m.apply(tick(ref+sign*15,180,n=5))['decision'],'E08_BOUNDARY_DEFERRED')
        self.assertIsNotNone(m.tracker.boundary_deferred)
        self.assertEqual(len(m.engine.trades),0)
        return m,rows,ref,sign

    def test_deferred_boundary_requires_fresh_recheck_both_sides(self):
        for side in ('CE','PE'):
            m,rows,ref,sign=self.pending(side)
            m.apply(tick(ref+sign*12,181,n=5))
            m.apply(boundary(rows,6,delay=2))
            self.assertEqual(len(m.engine.trades),0)
            self.assertNotEqual(m.apply(tick(ref+sign*10,2,n=6,age=3))['decision'],'E08_MODELED_EXIT')
            o=m.apply(tick(ref+sign*11,3,n=6))
            self.assertEqual(o['decision'],'E08_MODELED_EXIT')
            self.assertEqual(o['boundary_event'],'E08_BOUNDARY_RECHECK_EXIT')
            self.assertEqual(o['trade']['exit_price'],ref+sign*11)

    def test_native_exit_has_priority_after_defer(self):
        for side in ('CE','PE'):
            m,rows,ref,sign=self.pending(side,reverse=15)
            m.apply(tick(ref+sign*10,181,n=5))
            a=m.apply(boundary(rows,6,delay=2))['decision']
            self.assertTrue(any(e['event']=='EXIT' for e in a['events']))
            self.assertNotIn('E08_SPOT_TRAILING',m.engine.trades[0]['exit_reasons'])
            self.assertIsNone(m.tracker.boundary_deferred)

    def test_gap_blocks_deferred_exit(self):
        m,rows,ref,sign=self.pending('CE')
        m.apply(tick(ref+10,186,n=5))
        self.assertEqual(m.tracker.block_reason,'SPOT_OBSERVATION_GAP')
        m.apply(boundary(rows,6,delay=7))
        self.assertNotEqual(m.apply(tick(ref,8,n=6))['decision'],'E08_MODELED_EXIT')

    def test_no_new_entries_after_1400(self):
        for side in ('CE','PE'):
            m=self.make(side);rows=trend(side,start=282) # 13:57 candle, 14:00 boundary
            for n in range(1,126):
                a=m.apply(boundary(rows,n))['decision']
                self.assertFalse(any(e['event']=='ENTRY' for e in a['events']))
            self.assertIsNone(m.engine.active)
            self.assertTrue(m.gate.locked)

    def test_ledger_restart_preserves_closed_owner_and_version(self):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/model.LEDGER_NAME
            rows=trend('CE')
            kw=dict(profile='20/20',boundary_policy=BOUNDARY_DEFER_V2)
            r=model.ReviewLedger(p,DAY,warm(),**kw)
            try:
                for n in range(1,6):r.append(boundary(rows,n))
                ref=r.model.engine.active['entry_price']
                for price,sec in ((ref,2),(ref+35,3),(ref+15,4)):
                    r.append(tick(price,sec,n=5))
                self.assertEqual(len(r.model.engine.trades),1)
            finally:r.close()
            restart=(START+timedelta(minutes=15,seconds=5)).isoformat()
            r=model.ReviewLedger(p,DAY,warm(),restart_at=restart,**kw)
            try:
                self.assertEqual(r.status()['owner'],'NONE')
                self.assertEqual(len(r.model.engine.trades),1)
            finally:r.close()
            with patch.object(model,'VERSION','rsi-two-route-1.4.0-3m-body60-zone-followup-old-directional'):
                with self.assertRaisesRegex(ValueError,'REVIEW_SESSION_OR_WARMUP_CHANGED'):
                    model.ReviewLedger(p,DAY,warm(),restart_at=restart,**kw)

if __name__=='__main__':unittest.main()
