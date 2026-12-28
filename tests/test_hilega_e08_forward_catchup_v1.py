import importlib.util
from pathlib import Path
import unittest
spec=importlib.util.spec_from_file_location("catchup",Path(__file__).resolve().parents[1]/"scripts/qualify_hilega_e08_forward_catchup_v1.py")
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class Model:
    def __init__(self): self.event=None;self.owner="NONE"
    def apply(self,e):self.event=e
    def status(self):
        return dict(owner=self.owner,active_trade=None,trades=[],unpriced_exits=[],trailing_state=None,entry_block_reason="RECOVERY_WITHOUT_AUDITED_ENTRY")
class Test(unittest.TestCase):
    def test_force_recovery_and_no_feed(self):
        event=dict(kind="BOUNDARY",recovered=False,feed_ready=True,minutes=[1,2,3])
        model=Model();m.catchup(model,event)
        self.assertTrue(model.event["recovered"]);self.assertFalse(model.event["feed_ready"]);self.assertFalse(event["recovered"])
    def test_reject_owner(self):
        model=Model();model.owner="BULLISH"
        with self.assertRaisesRegex(RuntimeError,"RECOVERY_CREATED_OWNER"):m.catchup(model,dict(kind="BOUNDARY"))
    def test_gate(self):
        day="2026-12-28"
        n=dict(execution_enabled=False,current_session_ready=True,current_session_date=day,strategy_version="rsi-two-route-1.5.0-3m-entry-window-symmetric-old",current=dict(session_date=day,state_available=True,trade_owner="BULLISH"))
        self.assertEqual(m.activation_gate(n,day,True,[]),"NATIVE_POSITION_NOT_FLAT")
        n["current"]["trade_owner"]="NONE"
        self.assertEqual(m.activation_gate(n,day,False,[]),"CANDLE_PREFIX_NOT_CURRENT")
        self.assertEqual(m.activation_gate(n,day,True,[]),"FLAT_PREFIX_READY_INDEPENDENT_FRESH_SPOT_QUALIFICATION_PENDING")
        self.assertEqual(m.activation_gate(n,day,True,["unit"]),"E08_UNITS_REQUIRE_REVIEW")
        n["execution_enabled"]=True
        self.assertEqual(m.activation_gate(n,day,True,[]),"EXECUTION_SAFETY_UNPROVEN")
if __name__=="__main__":unittest.main()
