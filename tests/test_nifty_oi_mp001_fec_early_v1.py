import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from nifty_oi_mp001_fec_early_core_v1 import *

class Tests(unittest.TestCase):
    def setUp(self):
        self.c=dict(state="ACTIVE",stage=5,ce_rise=True,acks={str(i):dict(lead_seconds=60,wall=100) for i in range(1,6)})
        self.body=dict(open=99,close=95)
        self.prev=dict(low=100)
        self.signal=dict(direction="BEARISH")
    def gate(self,k,c=None,spot=95,body=None,flow=None,pcr=True,signal="default",cross=None):
        return early_gate(k,c or self.c,spot,body or self.body,self.prev,[-1] if flow is None else flow,100,pcr,
             self.signal if signal=="default" else signal,cross)
    def test_prior_ack(self):
        self.c["acks"]["3"]["lead_seconds"]=0
        self.assertEqual(self.gate("A")[1],"MP_STAGE_NOT_PRIOR")
        self.c["state"]="FLAT";self.assertEqual(self.gate("B")[1],"MP_NOT_ACTIVE")
    def test_pre_wall_a_b(self):
        self.assertEqual(self.gate("A")[0],("CANDLE_BREAK",100))
        self.assertEqual(self.gate("B",cross=100)[1],"WALL_ALREADY_CROSSED")
    def test_cricket_comparison(self):
        self.assertEqual(self.gate("A",signal=None)[1],"CRICKET")
        self.assertEqual(self.gate("B",signal=None)[1],"eligible")
        self.assertEqual(self.gate("D",signal=None)[1],"CRICKET")
    def test_pcr_and_flow(self):
        for k in VARIANTS:
            self.assertEqual(self.gate(k,pcr=False)[1],"PCR")
            self.assertEqual(self.gate(k,flow=[0])[1],"FLOW")
            self.assertEqual(self.gate(k,flow=[None])[1],"FLOW")
    def test_ce_context(self):
        self.assertEqual(self.gate("C",cross=100)[0],("FARSH_TOOTA",100))
        self.c["ce_rise"]=False;self.assertEqual(self.gate("C")[1],"ACK4_CE_RISE_REQUIRED")
    def test_d_wall(self):
        self.assertEqual(self.gate("D")[0],("ACK5_RETEST_WALL",100))
        self.assertEqual(self.gate("D",spot=79)[1],"TRIGGER_DISTANCE")
        self.assertEqual(self.gate("D",spot=101)[1],"TRIGGER_NOT_MET")
    def test_body_and_distance(self):
        self.assertEqual(self.gate("A",body={"open":90,"close":95})[1],"BODY_DIRECTION")
        self.assertEqual(self.gate("A",spot=80)[1],"eligible")
        self.assertEqual(self.gate("A",spot=79)[1],"TRIGGER_DISTANCE")
    def test_quad(self):
        self.assertTrue(quadrant_ok("A",{"quadrant":"SHORT_COVERING"}))
        self.assertFalse(quadrant_ok("B",{"quadrant":"LONG_BUILDUP"}))
        self.assertTrue(quadrant_ok("C",{"quadrant":"LONG_BUILDUP"}))
        self.assertFalse(quadrant_ok("C",{"quadrant":"UNAVAILABLE"}))
    def test_pair(self):
        b=dict(entry_time="2026-12-30T10:30:00+05:30",entry_spot=100,entry_ltp=50,contract_key="PE1",expiry="2027-01-05")
        a=dict(b,entry_time="2026-12-30T10:20:00+05:30",entry_spot=120,entry_ltp=40)
        self.assertEqual(first_pair([b],[a])["lead_seconds"],600)
        self.assertEqual(first_pair([b],[a])["option_price_difference"],10)
        self.assertIsNone(first_pair([b],[dict(a,contract_key="PE2")])["option_price_difference"])
    def test_trade_outcomes(self):
        ts=[dict(spot_points=10,option_points=5,exit_reason="TRAIL",mfe=40,mae=1),
            dict(spot_points=-8,option_points=None,exit_reason="STOP_LOSS",mfe=2,mae=8)]
        o=outcome(ts);self.assertEqual(o["spot_dd"],8);self.assertEqual(o["option_priced"],1)
        self.assertIsNone(o["option_net_sensitivity"]["2"])
        self.assertEqual(o["stop_losses"],1)
    def test_names(self):
        names=model_names();self.assertEqual(len(names),17);self.assertEqual(len(set(names)),17)
if __name__=="__main__":unittest.main()
