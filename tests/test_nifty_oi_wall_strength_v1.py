import sys
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from research_nifty_oi_wall_strength_v1 import StrengthWall,flow,features,context,pattern_outcome,metrics,summaries
from research_nifty_oi_wall_qualification_v1 import Wall
T=datetime(2026,12,30,4,0,tzinfo=timezone.utc)
def leg(n,price=100):
    return dict(call_oi=n,put_oi=n,call_ltp=price,put_ltp=price)
def hist(ns,ps=None):
    return [(T+timedelta(minutes=3*i),leg(n,ps[i] if ps else 100)) for i,n in enumerate(ns)]
def body(o=130,h=140,l=125,c=130):
    return dict(open=o,high=h,low=l,close=c)
def tick(w,i,n=2_000_000,b=None):
    b=b or body()
    return w.update(T+timedelta(minutes=3*i),b["close"],b,leg(n))
class Tests(unittest.TestCase):
    def test_rising(self):
        f=flow(hist([100,110,105,120],[100,99,98,95]),"FARSH",9)
        self.assertEqual((f["state"],f["quadrant"],f["delta"]),("RISING","SHORT_BUILDUP",20))
    def test_falling(self):
        f=flow(hist([100,95,97,90],[100,101,102,110]),"CHHAT",9)
        self.assertEqual((f["state"],f["quadrant"]),("FALLING","SHORT_COVERING"))
    def test_majority_not_enough(self):
        self.assertEqual(flow(hist([100,101,102,90]),"FARSH",9)["state"],"MIXED")
    def test_gap(self):
        h=hist([100,110,120]); h[-1]=(T+timedelta(minutes=9),h[-1][1])
        self.assertEqual(flow(h,"FARSH",6)["state"],"UNAVAILABLE")
    def test_missing_history(self):
        self.assertEqual(flow(hist([100,110]),"CHHAT",15)["state"],"UNAVAILABLE")
    def test_premium_missing_does_not_erase_oi(self):
        h=hist([100,120]); h[-1][1]["put_ltp"]=None
        self.assertEqual(flow(h,"FARSH",3)["state"],"RISING")
        self.assertEqual(flow(h,"FARSH",3)["quadrant"],"UNAVAILABLE")
    def test_contact_no_future_leak(self):
        w=StrengthWall(100,1_000_000,6)
        for i,n in enumerate([2_000_000,2_100_000,2_200_000]): tick(w,i,n)
        e=tick(w,3,1_100_000,body(l=105,c=125))[0]
        self.assertEqual(e["outcome"],"DEFENDED")
        self.assertEqual(e["precontact_flow"]["6"]["state"],"RISING")
        self.assertEqual(e["precontact_flow"]["6"]["delta"],200000)
        self.assertEqual(e["precontact_flow"]["6"]["asof"],(T+timedelta(minutes=6)).isoformat())
    def test_pending_preserves_original(self):
        w=StrengthWall(100,1_000_000,6)
        for i,n in enumerate([2_000_000,2_100_000,2_200_000]): tick(w,i,n)
        self.assertEqual(tick(w,3,1_100_000,body(l=105,c=110)),[])
        e=tick(w,4,1_000_000,body(o=110,l=90,c=95))[0]
        self.assertEqual(e["outcome"],"BROKEN")
        self.assertEqual(e["precontact_flow"]["6"]["state"],"RISING")
    def test_baseline_identity(self):
        a=Wall(100,1_000_000,6); b=StrengthWall(100,1_000_000,6)
        candles=[body(),body(),body(),body(l=105,c=110),body(o=110,l=90,c=95),body(o=95,h=99,l=90,c=95)]
        for i,c in enumerate(candles):
            x=tick(a,i,b=c); y=tick(b,i,b=c)
            self.assertEqual(x,[{k:v for k,v in e.items() if k!="precontact_flow"} for e in y])
    def test_cricket_net_slope_not_absolute(self):
        r={"signal":{"direction":"BEARISH"},"difference":10_000_000,"pcr":1.0}
        g=context(r,{"difference":20_000_000,"pcr":1.1},"PE","SHORT_COVERING")["gates"]
        self.assertFalse(g["OI_CONFIRM"]); self.assertTrue(g["CRICKET_PCR_NET_SLOPE"])
    def test_future_only(self):
        e=dict(time=T.isoformat(),spot=100,trade_side="CE",expiry="x")
        b={T:dict(close=130,expiry="x"),T+timedelta(minutes=3):dict(close=80,expiry="x")}
        self.assertEqual(pattern_outcome(e,b)["outcome"],"ADVERSE20")
    def test_future_gap(self):
        e=dict(time=T.isoformat(),spot=100,trade_side="CE",expiry="x")
        self.assertEqual(pattern_outcome(e,{T+timedelta(minutes=6):dict(close=150,expiry="x")})["outcome"],"UNRESOLVED")
    def test_empty(self):
        self.assertIsNone(metrics([],"DEFENDED","BROKEN")["success_pct"])
        self.assertEqual(summaries([],[])["contacts"]["FARSH|6m"]["ALL"]["n"],0)
if __name__=="__main__": unittest.main()
