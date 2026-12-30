import sys
from datetime import datetime,timedelta
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from nifty_oi_wall_role_classifier_v1 import classify,admit

DAY="2026-12-30"; EXP="2027-01-05"; W=25450
def ts(t):return datetime.fromisoformat(DAY+"T"+t+":00+05:30")
def anchor(t,same,side="CE",expiry=EXP,delay=5):
    k=ts(t);s={"strike":W};other={"strike":W+50 if side=="CE" else W-50}
    return dict(time=k.isoformat(),observed_at=(k+timedelta(seconds=delay)).isoformat(),expiry=expiry,
                support=[s if same else {"strike":W-50}] if side=="CE" else [other if same else s],
                resistance=[other if same else s] if side=="CE" else [s if same else {"strike":W+50}])
def bar(t,o,h,l,c,delay=35):
    k=ts(t);return dict(open=o,high=h,low=l,close=c,candle_end=k.isoformat(),acquired_at=(k+timedelta(seconds=delay)).isoformat())
def today():
    hist=[anchor("09:33",False),anchor("09:36",True),anchor("09:39",True),anchor("09:42",True),anchor("09:45",True)]
    bars={ts(t):bar(t,o,h,l,c) for t,o,h,l,c in [
        ("09:39",25476.1,25484.3,25462.65,25474.9),
        ("09:42",25474.3,25477.75,25459.5,25469.75),
        ("09:45",25469.45,25481.2,25468.75,25474.45),
        ("09:48",25474.35,25496.3,25472.85,25480)]}
    return hist,bars
def run(hist,bars,side="CE"):
    return classify(side,W,EXP,ts("09:48"),ts("09:48")+timedelta(seconds=44),hist,bars)

class Test(unittest.TestCase):
    def test_today_reclaim_shallow_only(self):
        h,b=today();r=run(h,b)
        self.assertEqual(r["formation"],"RECLAIM")
        self.assertEqual(r["wall_age_minutes_lower_bound"],12)
        self.assertEqual(r["tolerances"]["5"]["status"],"NO_RETEST")
        self.assertEqual(r["tolerances"]["10"]["retest"]["age_minutes"],6)
        self.assertEqual(r["tolerances"]["10"]["retest"]["distance_points"],9.5)
        self.assertTrue(admit(r,10,9));self.assertFalse(admit(r,10,15));self.assertFalse(admit(r,5,3))
    def test_mirror_chhat(self):
        h,b=today();h=[anchor(x["time"][11:16],x["support"][0]["strike"]==W,"PE") for x in h]
        b={k:dict(v,open=2*W-v["open"],close=2*W-v["close"],high=2*W-v["low"],low=2*W-v["high"]) for k,v in b.items()}
        r=run(h,b,"PE")
        self.assertTrue(admit(r,10,9));self.assertEqual(r["formation"],"RECLAIM")
    def test_first_cross_not_a_retest(self):
        h,b=today();h[-1]=anchor("09:45",False)
        r=run(h,b);self.assertEqual(r["wall_age_minutes_lower_bound"],0)
        self.assertFalse(admit(r,15,3))
    def test_wrong_expiry_and_missing_slot(self):
        h,b=today();h[-1]=anchor("09:45",True,expiry="2027-01-12")
        self.assertFalse(admit(run(h,b),15,3))
        h,b=today();del h[-2]
        self.assertFalse(admit(run(h,b),10,3))
    def test_later_candle_evidence_not_used(self):
        h,b=today();b[ts("09:48")]["acquired_at"]=(ts("09:48")+timedelta(seconds=45)).isoformat()
        self.assertEqual(run(h,b)["tolerances"]["10"]["status"],"MISSING_EVIDENCE")
    def test_breach_invalidates_earlier_retest(self):
        h,b=today();b[ts("09:45")]["low"]=25449
        self.assertEqual(run(h,b)["tolerances"]["10"]["status"],"PENETRATED_OR_FAILED_HOLD")
    def test_nonflip(self):
        h,b=today();h[0]=anchor("09:33",True)
        self.assertEqual(run(h,b)["formation"],"NO_FLIP_OBSERVED")
    def test_future_and_duplicate_anchor(self):
        h,b=today();h.append(anchor("09:51",False))
        self.assertEqual(run(h,b)["formation"],"RECLAIM")
        h.append(anchor("09:45",True))
        self.assertFalse(admit(run(h,b),10,3))
    def test_exact_touch(self):
        h,b=today();b[ts("09:48")]["low"]=W
        self.assertEqual(run(h,b)["tolerances"]["5"]["retest"]["age_minutes"],0)
    def test_missing_candle(self):
        h,b=today();del b[ts("09:45")]
        self.assertFalse(admit(run(h,b),15,3))
if __name__=="__main__":unittest.main()
