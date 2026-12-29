import unittest
from types import SimpleNamespace
from datetime import timedelta
from unittest.mock import patch
from market_lab import nifty_three_strike_oi_worker_v1 as worker
from market_lab import nifty_oi_row_f_shadow_v1 as sh
from test_nifty_row_f_v1 import T

class Polling(unittest.TestCase):
    def test_pending_only_polling(self):
        shadow=SimpleNamespace(pending=None)
        self.assertEqual(worker.poll_delay(shadow,T),10)
        shadow.pending=(object(),[])
        self.assertEqual(worker.poll_delay(shadow,T),2)
        self.assertEqual(worker.poll_delay(shadow,T.replace(hour=16)),10)
        shadow.pending=None
        self.assertEqual(worker.poll_delay(shadow,T),10)

    def test_scheduler_does_not_recapture_same_available_slot(self):
        from unittest.mock import Mock
        history=Mock()
        history.capture.return_value={"status":"AVAILABLE"}
        shadow=Mock()
        shadow.pending=None
        waits=[]
        def tick(*args):
            shadow.pending=(object(),[]) if not waits else None
        shadow.tick.side_effect=tick
        def sleep(n):
            waits.append(n)
            if len(waits)==2:raise StopIteration
        with patch.object(worker,"clock",return_value=T),patch.object(sh,"Shadow",return_value=shadow) as cls:
            with self.assertRaises(StopIteration):
                worker.run(object(),history,sleep)
        self.assertEqual(waits,[2,10])
        self.assertEqual(history.capture.call_count,1)
        self.assertEqual(shadow.tick.call_count,2)
