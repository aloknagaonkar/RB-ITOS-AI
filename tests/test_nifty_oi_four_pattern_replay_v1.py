import sys,unittest
from pathlib import Path
from datetime import datetime,timedelta,timezone
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from nifty_oi_four_pattern_replay_core_v1 import gating,choice,update
T=datetime(2026,12,30,4,tzinfo=timezone.utc)
def pos(side="CE",policy="SL20_T40"):
    return dict(expiry="x",last_id=1,last_at=T,last_recv=T,side=side,entry_spot=100,entry_ltp=50,contract_key="a",policy=policy,mfe=0,mae=0)
def tick(p,n,spot,price=60,key="a",secs=None):
    at=T+timedelta(seconds=secs or 15*n)
    return update(p,at,at,"x",spot,price,key,n+1,timezone.utc)
class Tests(unittest.TestCase):
    def test_gates(self):
        g=gating("PE",{"direction":"BEARISH"},1.0,-600000,"LONG_BUILDUP")
        self.assertTrue(g["OI_MOMENTUM_QUADRANT"]);self.assertFalse(g["OI_ROW_F_QUADRANT"])
    def test_missing(self):
        self.assertFalse(gating("CE",{},None,None,"SHORT_COVERING")["OI_CONFIRM"])
    def test_target(self):
        s,r=tick(pos(),1,142)
        self.assertEqual(s,"CLOSED");self.assertEqual(r["modeled_pnl"],650)
    def test_stop(self):
        self.assertEqual(tick(pos("PE"),1,121)[1]["exit_reason"],"STOP_LOSS")
    def test_trail(self):
        p=pos(policy="TR40_20")
        self.assertEqual(tick(p,1,145)[0],"ACTIVE")
        self.assertEqual(tick(p,2,124)[1]["exit_reason"],"TRAIL")
    def test_gap(self):
        self.assertEqual(tick(pos(),1,142,secs=46)[0],"UNRESOLVED")
    def test_key(self):
        self.assertIsNone(tick(pos(),1,142,key="other")[1]["modeled_pnl"])
    def test_choice(self):
        a=dict(gates={"STRUCTURE":True},entry_ltp=50,contract_key="a",spot=103,wall=100,observation_id=1)
        b=dict(a,wall=105)
        self.assertIs(choice([a,b],"STRUCTURE"),b)
if __name__=="__main__":unittest.main()
