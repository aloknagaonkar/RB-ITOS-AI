import sys
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from research_nifty_oi_wall_qualification_v1 import Wall,summarize

T=datetime(2026,12,30,4,0,tzinfo=timezone.utc)
OI={"call_oi":3_000_000,"put_oi":2_000_000}
def feed(w,i,o=130,h=140,l=125,c=130,oi=OI):
    return w.update(T+timedelta(minutes=i*3),c,dict(open=o,high=h,low=l,close=c),oi)
def setup(w):
    for i in range(3): feed(w,i)
class Tests(unittest.TestCase):
    def test_establish_after_six_minutes(self):
        w=Wall(100,1_000_000,6)
        self.assertEqual(feed(w,0),[]); self.assertEqual(feed(w,1),[])
        self.assertEqual(feed(w,2)[0]["outcome"],"ESTABLISHED")
    def test_threshold(self):
        w=Wall(100,3_000_000,6); setup(w)
        self.assertIsNone(w.side)
    def test_first_touch_defended_once(self):
        w=Wall(100,1_000_000,6); setup(w)
        e=feed(w,3,l=105,c=125)
        self.assertEqual(e[0]["outcome"],"DEFENDED"); self.assertEqual(feed(w,4,l=105,c=125),[])
    def test_break(self):
        w=Wall(100,1_000_000,6); setup(w)
        e=feed(w,3,l=90,c=95)
        self.assertEqual(e[0]["outcome"],"BROKEN")
    def test_unresolved_on_gap(self):
        w=Wall(100,1_000_000,6); setup(w)
        self.assertEqual(feed(w,3,l=105,c=110),[])
        self.assertEqual(feed(w,5)[0]["outcome"],"GAP_UNRESOLVED")
    def test_horizon(self):
        w=Wall(100,1_000_000,6); setup(w); feed(w,3,l=105,c=110)
        for i in range(4,8): self.assertEqual(feed(w,i,o=110,l=105,c=110),[])
        self.assertEqual(feed(w,8,o=110,l=105,c=110)[0]["outcome"],"NO_DECISIVE_CLOSE")
    def test_chhat_mirror(self):
        w=Wall(100,3_000_000,6)
        for i in range(3): feed(w,i,o=70,h=75,l=60,c=70)
        self.assertEqual(feed(w,3,o=70,h=95,l=60,c=75)[0]["outcome"],"DEFENDED")
    def test_not_same_candle_touch(self):
        w=Wall(100,1_000_000,6)
        for i in range(2): feed(w,i)
        self.assertEqual([e["outcome"] for e in feed(w,2,l=105,c=125)],["ESTABLISHED"])
    def test_no_touch_no_denominator(self):
        w=Wall(100,1_000_000,6); es=[]
        for i in range(3): es+=feed(w,i)
        s=summarize(es)["10L|6m|FARSH"]
        self.assertEqual(s["contacts"],0); self.assertIsNone(s["defense_pct_complete"])
    def test_end(self):
        w=Wall(100,1_000_000,6); setup(w); feed(w,3,l=105,c=110)
        self.assertEqual(w.end(T+timedelta(minutes=12))[0]["outcome"],"SESSION_END_UNRESOLVED")
if __name__=="__main__": unittest.main()
