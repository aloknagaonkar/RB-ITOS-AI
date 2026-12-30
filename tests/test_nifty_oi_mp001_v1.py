import sys,unittest
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from nifty_oi_mp001_v1 import MP001
from research_nifty_oi_mp001_v1 import stage_at, compare_patterns, compare_trades, summary
T=datetime(2026,12,30,9,18,tzinfo=ZoneInfo("Asia/Kolkata"))
def feed(m,i,c,signal=None,net=100,breaks=(),expiry="x",levels=(150,200,250)):
    cut=T+timedelta(minutes=3*i)
    return m.update(cut,cut+timedelta(seconds=40),expiry,dict(open=c,high=c+5,low=c-5,close=c),c,
        dict(direction=signal) if signal else None,net,levels,
        [dict(kind="FARSH_TOOTA",wall=w,prior_age=6) for w in breaks])
def initial(m):
    feed(m,0,110);feed(m,1,160,"BULLISH",120);feed(m,2,220,"BULLISH",130)
    feed(m,3,240,"BULLISH",140);feed(m,4,190,None,130,breaks=(200,))
class Tests(unittest.TestCase):
    def test_complete(self):
        m=MP001(100,T.date().isoformat());initial(m)
        self.assertEqual(m.stage,"BULL_TRAP")
        feed(m,5,140,"BEARISH",110,breaks=(150,))
        self.assertEqual(m.stage,"CASCADE_FORMING")
        feed(m,6,90,"BEARISH",90,breaks=(100,))
        self.assertEqual(m.stage,"CASCADE_CONFIRMED")
        self.assertEqual([b["wall"] for b in m.breaks],[200,150,100])
    def test_no_bull_no_trap(self):
        m=MP001(100,T.date().isoformat())
        for i,c in enumerate([110,160,220,240,190]): feed(m,i,c,None,100,breaks=(200,) if i==4 else ())
        self.assertEqual(m.stage,"SCANNING")
    def test_no_cross_no_trap(self):
        m=MP001(100,T.date().isoformat())
        feed(m,0,220,"BULLISH");feed(m,1,240,"BULLISH");feed(m,2,190,None,80,breaks=(200,))
        self.assertEqual(m.stage,"BULLISH_EXPANSION")
    def test_same_candle_not_two_breaks(self):
        m=MP001(100,T.date().isoformat());initial(m)
        feed(m,5,90,"BEARISH",100,breaks=(150,100))
        self.assertEqual(len(m.breaks),2)
    def test_gap_resets(self):
        m=MP001(100,T.date().isoformat());initial(m)
        feed(m,6,140,"BEARISH",110,breaks=(150,))
        self.assertEqual(m.stage,"SCANNING");self.assertEqual(m.breaks,[])
    def test_exhaustion(self):
        m=MP001(100,T.date().isoformat());initial(m)
        feed(m,5,140,"BEARISH",110,breaks=(150,));feed(m,6,155,"BEARISH",100)
        feed(m,7,160,"BEARISH",90)
        self.assertEqual(m.stage,"CASCADE_EXHAUSTED")
    def test_no_net_decline(self):
        m=MP001(100,T.date().isoformat());initial(m)
        feed(m,5,140,"BEARISH",150,breaks=(150,))
        self.assertEqual(m.stage,"BULL_TRAP")
    def test_prefix_causal(self):
        a=MP001(100,T.date().isoformat());initial(a)
        prefix=list(a.transitions)
        feed(a,5,140,"BEARISH",110,breaks=(150,))
        self.assertEqual(a.transitions[:len(prefix)],prefix)
        self.assertEqual(prefix[-1]["stage"],"BULL_TRAP")
    def test_asof(self):
        a=[dict(time=T.isoformat(),available_at=(T+timedelta(seconds=40)).isoformat(),stage="BEARISH_TRANSITION")]
        self.assertEqual(stage_at(a,T+timedelta(seconds=39)),"UNAVAILABLE")
        self.assertEqual(stage_at(a,T+timedelta(seconds=40)),"BEARISH_TRANSITION")
        self.assertEqual(stage_at(a,T+timedelta(minutes=5)),"UNAVAILABLE")
    def test_compare_pattern_identity(self):
        r={"audit":[dict(observation_id=5,time=T.isoformat(),stage="CASCADE_FORMING")]}
        e=dict(observation_id=5,time=T.isoformat(),persistence=6,kind="FARSH_TOOTA",outcome="FAVORABLE20",points=22,
               contexts={"LOCKED":{"gates":{"OI_CONFIRM":True}}})
        self.assertEqual(compare_patterns(r,{"patterns":[e]})[0]["stage"],"CASCADE_FORMING")
    def test_trade_strict_availability(self):
        r={"audit":[dict(time=T.isoformat(),available_at=(T+timedelta(seconds=40)).isoformat(),stage="CASCADE_FORMING")]}
        t=dict(entry_at=(T+timedelta(seconds=39)).isoformat(),side="CE",itm_pnl=100,observation_id=1)
        self.assertEqual(compare_trades(r,{"trades":{"FCW_L":{"E":[t]}}})[0]["stage"],"UNAVAILABLE")
    def test_no_duplicate(self):
        m=MP001(100,T.date().isoformat());feed(m,0,110)
        with self.assertRaises(ValueError):feed(m,0,120)
if __name__=="__main__":unittest.main()
