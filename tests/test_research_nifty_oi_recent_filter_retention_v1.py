import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import research_nifty_oi_recent_filter_retention_v1 as r
class Tests(unittest.TestCase):
    def test_dec30(self):
        g,a=r.gates("CE",25450,25400,25468.7,dict(open=25474.35,close=25480),dict(low=25472.85,high=25496.3),
            dict(traded=dict(strike=25400,side="CE",quadrant="LONG_UNWINDING"),opposing_wall=dict(strike=25450,side="PE",quadrant="LONG_BUILDUP")))
        self.assertTrue(g["BASE_E"]);self.assertTrue(g["BASE_F"]);self.assertTrue(g["E_LAG15"])
        for k in ("A_RETEST","B_QUADRANT","C_OPPOSING","D_COMBINED","E_LAG5","E_LAG10"):self.assertFalse(g[k])
        self.assertEqual(a["lag"],11.3)
    def test_symmetric_retest(self):
        ev=dict(traded=dict(strike=25550,side="PE",quadrant="SHORT_COVERING"),opposing_wall=dict(strike=25500,side="CE",quadrant="SHORT_BUILDUP"))
        g,_=r.gates("PE",25500,25550,25489,dict(open=25490,close=25488),dict(low=25480,high=25502),ev)
        self.assertTrue(g["D_COMBINED"]);self.assertTrue(g["F_A_RETEST"])
        g,a=r.gates("PE",25500,25550,25489,dict(open=25490,close=25488),None,ev)
        self.assertIsNone(a["retest"]);self.assertFalse(g["D_COMBINED"])
    def test_retention(self):
        def t(i,p):
            return dict(observation_id=i,side="CE",strike=25000,expiry="2026-12-30",entry_at=str(i),entry_spot=25010,entry_ltp=100,stop=24980,target=25050,exit_at=str(i+1),exit_spot=25050,exit_ltp=100+p/65,exit_reason="TARGET",itm_pnl=p)
        a,b,c,d=t(1,650),t(2,1300),t(3,-650),t(4,195)
        x=r.retention([a,b,c],[a,d],None)
        self.assertEqual((x["wins_unchanged"],x["wins_not_reentered"],x["original_profit_unchanged"],x["original_profit_not_reentered"],x["original_loss_not_reentered"],x["new_priced_net"]),(1,1,650,1300,650,195))
        x=r.retention([a],[dict(a,exit_at="later")],None)
        self.assertEqual(x["wins_unchanged"],0);self.assertEqual(x["original_wins_changed_or_open"],1)
if __name__=="__main__":unittest.main()
