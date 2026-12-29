import sys
import unittest
from pathlib import Path
from datetime import datetime,timedelta
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from hilega_e08_forward_worker_v1 import ForwardGate, native_flat, VERSION, IST

def ts(m,s=0):return datetime(2026,12,29,11,m,s,tzinfo=IST)
DAY="2026-12-29"
def native(owner="NONE",bar=ts(0)):
    return dict(execution_enabled=False,current_session_ready=True,current_session_date=DAY,strategy_version=VERSION,current=dict(session_date=DAY,state_available=True,trade_owner=owner,last_completed_bar=bar.isoformat()))
def event(b,acq=None,recovered=False):
    return dict(boundary=b.isoformat(),acquired_at=(acq or b).isoformat(),recovered=recovered,feed_ready=True)

class Gate(unittest.TestCase):
    def test_prefix_and_unapproved_never_enter(self):
        g=ForwardGate(DAY,ts(1),lambda:None,lambda:native())
        for b in (ts(0),ts(3)):
            x=event(b)
            self.assertTrue(g.apply(x,True,ts(3,1))["recovered"])
            self.assertFalse(x["recovered"])
        self.assertIsNone(g.opened)
    def test_fresh_flat_opens_only_subsequent_boundary(self):
        g=ForwardGate(DAY,ts(1),lambda:ts(2),lambda:native(bar=ts(0)))
        self.assertTrue(g.apply(event(ts(3)),True,ts(3,1))["recovered"])
        self.assertEqual(g.opened,ts(3,1))
        self.assertFalse(g.apply(event(ts(6)),True,ts(6,1))["recovered"])
        self.assertTrue(g.apply(event(ts(0)),True,ts(6,1))["recovered"])
    def test_active_and_not_ready_block(self):
        g=ForwardGate(DAY,ts(1),lambda:ts(2),lambda:native("BEARISH"))
        self.assertTrue(g.apply(event(ts(3)),True,ts(3,1))["recovered"])
        self.assertIsNone(g.opened)
        g.read_native=lambda:native()
        self.assertTrue(g.apply(event(ts(3)),False,ts(3,1))["recovered"])
        self.assertIsNone(g.opened)
    def test_recovered_or_preapproval_never_arms(self):
        g=ForwardGate(DAY,ts(1),lambda:ts(4),lambda:native())
        for e in (event(ts(3)),event(ts(6),recovered=True),event(ts(6),ts(3))):
            self.assertTrue(g.apply(e,True,ts(6,1))["recovered"])
        self.assertIsNone(g.opened)
    def test_native_identity_and_freshness(self):
        self.assertTrue(native_flat(native(),DAY,ts(3)))
        for d in (dict(execution_enabled=True),dict(current_session_ready=False),dict(strategy_version="other")):
            self.assertFalse(native_flat(dict(native(),**d),DAY,ts(3)))
        self.assertFalse(native_flat(native(),DAY,ts(9)))
    def test_native_api_failure_closed(self):
        def bad():raise TimeoutError()
        g=ForwardGate(DAY,ts(1),lambda:ts(2),bad)
        self.assertTrue(g.apply(event(ts(3)),True,ts(3,1))["recovered"])
        self.assertIsNone(g.opened)
    def test_original_recovered_flag_unchanged_after_cutover(self):
        g=ForwardGate(DAY,ts(1),lambda:ts(2),lambda:native())
        g.apply(event(ts(3)),True,ts(3,1))
        self.assertTrue(g.apply(event(ts(6),recovered=True),True,ts(6,1))["recovered"])
        self.assertFalse(g.status()["full_session_verified"])

if __name__=="__main__":unittest.main()
