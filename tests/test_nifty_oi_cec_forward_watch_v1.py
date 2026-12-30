import sys,unittest,tempfile,json
from pathlib import Path
from datetime import datetime,timedelta
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/"scripts"),str(Path(__file__).resolve().parents[1]/"backend")]
import nifty_oi_cec_forward_watch_v1 as c
from market_lab import nifty_three_strike_oi_service_v1 as svc
from market_lab import nifty_oi_quadrant_v1 as q
try:
    from market_lab.nifty_oi_cec_forward_ui_v1 import view
except ImportError:
    view=None
DAY="2026-12-18";CUT=datetime.fromisoformat(DAY+"T10:30:00+05:30");T=CUT+timedelta(seconds=35)
def result(cut=CUT,ident=1):
    at=cut+timedelta(seconds=30)
    p=dict(wall=25350,expiry=DAY,entry_observation_id=ident,entry_spot=25340,entry_ltp=100,
           signal_time=cut.isoformat(),last_at=at.isoformat(),last_quote_at=at.isoformat(),strike=25300,key="CE",
           side="CE",mfe=0.,mae=0.,intratrade_dd=0.,session=DAY)
    return dict(time=cut.isoformat(),quote_recorded_at=at.isoformat(),observation_id=ident,admission={}),{v:dict(p,model="CEC_PERSISTENT|"+m,variant=v) for v,m in c.VARIANTS.items()}
def pair(i,sec,spot):
    at=T+timedelta(seconds=sec);snap=dict(expiry=DAY,received_at=at.isoformat(),spot=spot,catalog=[dict(key="CE",strike=25300,side="CE")],quotes=[dict(key="CE",ltp=100+(spot-25340)/2,oi=100,prev_oi=100,volume=100)])
    return dict(id=i,received=at,recorded=at,snapshot=snap)
class Tests(unittest.TestCase):
    def state(self):return c.new_state(DAY,CUT-timedelta(seconds=1),c.identity())
    def test_entry_gates(self):
        row={"spot":25340,"pcr":1.0};prev={"spot":25330};body={"open":25325,"close":25338};prior={"high":25335,"close":25330}
        a=c.gates(row,prev,body,prior,25350,{"direction":"BULLISH"},[100],{"oi_fall_2of3":True},svc)
        self.assertTrue(all(a.values()))
        self.assertFalse(c.gates(row,prev,body,prior,25350,{"direction":"BEARISH"},[100],{"oi_fall_2of3":True},svc)["bullish_cricket"])
        self.assertFalse(c.gates(row,prev,body,prior,25338,{"direction":"BULLISH"},[100],{"oi_fall_2of3":True},svc)["prewall"])
        self.assertIsNone(c.gates(row,prev,body,prior,25350,{"direction":"BULLISH"},[100],{"oi_fall_2of3":None},svc)["fixed_wall_oi_fall_2of3"])
    def test_two_independent_entries_and_exit(self):
        s=self.state();self.assertTrue(c.admit(s,CUT,result(),T,CUT))
        self.assertEqual(set(s["positions"]),set(c.VARIANTS))
        # +65 closes fixed target, trail remains armed.
        p=pair(2,5,25405);c.consume(s,p,p["recorded"],svc,None,q)
        self.assertEqual(s["trades"]["CEC-T60"][0]["exit_reason"],"TARGET")
        self.assertIsNotNone(s["positions"]["CEC-TR40"])
        p=pair(3,10,25380);c.consume(s,p,p["recorded"],svc,None,q)
        self.assertEqual(s["trades"]["CEC-TR40"][0]["exit_reason"],"TRAIL")
        self.assertEqual(s["trades"]["CEC-TR40"][0]["spot_points"],40)
    def test_no_past_or_expired_entry(self):
        s=self.state();self.assertFalse(c.admit(s,CUT,result(),T,CUT+timedelta(seconds=1)))
        self.assertFalse(c.admit(s,CUT,result(),CUT+timedelta(seconds=60),CUT))
    def test_episode_and_unresolved(self):
        s=self.state();c.admit(s,CUT,result(),T,CUT)
        c.unresolved(s,"CEC-T60","GAP")
        cut=CUT+timedelta(minutes=3);a=cut+timedelta(seconds=35)
        c.admit(s,cut,result(cut,2),a,CUT)
        self.assertEqual(s["decisions"][cut.isoformat()]["admission"]["CEC-T60"],"SAME_EROSION_EPISODE")
        cut=CUT+timedelta(minutes=21);a=cut+timedelta(seconds=35)
        c.admit(s,cut,result(cut,3),a,CUT)
        self.assertEqual(s["decisions"][cut.isoformat()]["admission"]["CEC-T60"],"UNRESOLVED_POSITION_BLOCK")
        self.assertEqual(s["decisions"][cut.isoformat()]["admission"]["CEC-TR40"],"ACTIVE_POSITION")
    def test_gap_does_not_manufacture_exit(self):
        s=self.state();c.admit(s,CUT,result(),T,CUT)
        p=pair(2,50,25200);c.consume(s,p,p["recorded"],svc,None,q)
        self.assertFalse(s["trades"]["CEC-T60"]);self.assertEqual(len(s["unresolved"]["CEC-T60"]),1)
    def test_readonly_api(self):
        if view is None:self.skipTest("candidate API not on local module path")
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);p=root/"data/live-observation/nifty-oi-cec-forward-v1"/f"session_{DAY}.json";p.parent.mkdir(parents=True)
            s=self.state();s.update(updated_at=T.isoformat(),summary={v:{} for v in c.VARIANTS})
            p.write_text(json.dumps(s));self.assertTrue(view(root,DAY,T)["available"])
            s["broker_execution_enabled"]=True;p.write_text(json.dumps(s))
            self.assertFalse(view(root,DAY,T)["available"])
if __name__=="__main__":unittest.main()
