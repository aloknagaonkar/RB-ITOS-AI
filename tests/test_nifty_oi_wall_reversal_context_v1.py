import sys,unittest
from pathlib import Path
from datetime import datetime,timedelta,timezone
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from nifty_oi_wall_reversal_context_v1 import inspect
T=datetime(2026,12,30,6,57,tzinfo=timezone.utc)
def row(n,same=True):
    at=T-timedelta(minutes=n)
    return dict(time=at.isoformat(),observed_at=(at+timedelta(seconds=10)).isoformat(),expiry="x",spot=110,
                support=[dict(strike=100 if same else 50)],resistance=[dict(strike=150 if same else 100)])
def candle(at,o,h,l,c):
    return dict(open=o,high=h,low=l,close=c,candle_end=at.isoformat(),acquired_at=(at+timedelta(seconds=30)).isoformat())
def run(rows,body=None,prev=None,spot=110):
    return inspect("CE",100,"x",T,T+timedelta(seconds=45),rows,body or candle(T,106,112,102,110),prev or candle(T-timedelta(minutes=3),115,116,104,106),spot)
class Tests(unittest.TestCase):
    def test_established(self):
        r=run([row(n) for n in range(3,31,3)])
        self.assertTrue(r["genuine_reversal_candidate"])
    def test_flip(self):
        r=run([row(n,n!=12) for n in range(3,31,3)])
        self.assertEqual(r["role"],"OPPOSITE_ROLE_OBSERVED");self.assertFalse(r["genuine_reversal_candidate"])
    def test_incomplete(self):
        self.assertFalse(run([row(n) for n in (3,6,9)])["genuine_reversal_candidate"])
    def test_from_below(self):
        r=run([row(n) for n in range(3,31,3)],candle(T,98,112,95,110))
        self.assertEqual(r["price_path"],"CROSS_OR_RECLAIM_FROM_OPPOSITE")
    def test_wick(self):
        self.assertEqual(run([row(n) for n in range(3,31,3)],candle(T,105,112,99,110))["price_path"],"WICK_PENETRATION_AND_RECLAIM")
    def test_future(self):
        b=candle(T,106,112,102,110);b["acquired_at"]=(T+timedelta(minutes=2)).isoformat()
        self.assertEqual(run([row(n) for n in range(3,31,3)],b)["price_path"],"UNKNOWN")
    def test_wrong_side(self):
        self.assertFalse(run([row(n) for n in range(3,31,3)],spot=99)["genuine_reversal_candidate"])
    def test_bear(self):
        rows=[row(n,False) for n in range(3,31,3)]
        a=inspect("PE",100,"x",T,T+timedelta(seconds=45),rows,candle(T,96,98,88,90),candle(T-timedelta(minutes=3),89,97,88,96),90)
        self.assertTrue(a["genuine_reversal_candidate"])
if __name__=="__main__":unittest.main()
