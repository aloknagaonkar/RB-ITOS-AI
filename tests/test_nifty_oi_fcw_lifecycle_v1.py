import sys,unittest
from pathlib import Path
from datetime import datetime,timedelta,timezone
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from nifty_oi_fcw_lifecycle_v1 import Basket,Wall
T=datetime(2026,12,30,4,tzinfo=timezone.utc)
def at(n):return T+timedelta(minutes=3*n)
def body(o,h,l,c):return dict(open=o,high=h,low=l,close=c)
LEG=dict(put_oi=2000000,call_oi=2000000,put_ltp=100,call_ltp=100)
class Tests(unittest.TestCase):
    def test_locked(self):
        b=Basket(25300,None);self.assertFalse(b.update(T,"x",25000));self.assertEqual(b.base,25300)
    def test_hysteresis(self):
        b=Basket(25300,20);self.assertFalse(b.update(T,"x",25281));self.assertTrue(b.update(at(1),"x",25279));self.assertEqual(b.base,25200)
    def test_confirm(self):
        b=Basket(25300,15,2);self.assertFalse(b.update(T,"x",25280));self.assertTrue(b.update(at(1),"x",25275))
    def test_gap(self):
        b=Basket(25300,15,2);b.update(T,"x",25280);self.assertFalse(b.update(at(2),"x",25280))
    def test_new_expiry(self):
        b=Basket(25300,15,2);b.update(T,"x",25280);self.assertFalse(b.update(at(1),"y",25280))
    def test_immediate(self):
        b=Basket(25300,0);self.assertTrue(b.update(T,"x",25400));self.assertEqual(b.base,25400)
    def test_break_retest(self):
        w=Wall(100,1000000,3)
        for n in (0,1):w.update(at(n),"x",105,body(110,115,102,105),LEG)
        r=w.update(at(2),"x",96,body(104,105,94,96),LEG)
        self.assertEqual(r[0]["kind"],"FARSH_TOOTA")
        r=w.update(at(3),"x",94,body(98,99,91,94),LEG)
        self.assertEqual(r[0]["kind"],"FARSH_TOOTA_RETEST")
    def test_failed_retest(self):
        w=Wall(100,1000000,3)
        for n in (0,1):w.update(at(n),"x",105,body(110,115,102,105),LEG)
        w.update(at(2),"x",96,body(104,105,94,96),LEG)
        r=w.update(at(3),"x",104,body(96,106,95,104),LEG)
        self.assertEqual(r[0]["kind"],"FAILED_ROLE_REVERSAL")
    def test_wall_gap(self):
        w=Wall(100,1000000,3)
        w.update(at(0),"x",105,body(105,110,104,105),LEG);w.update(at(1),"x",105,body(105,110,104,105),LEG)
        self.assertFalse(w.update(at(3),"x",94,body(103,105,91,94),LEG))
    def test_bounce(self):
        w=Wall(100,1000000,3)
        for n in (0,1):w.update(at(n),"x",105,body(110,115,102,105),LEG)
        self.assertEqual(w.update(at(2),"x",110,body(105,111,102,110),LEG)[0]["kind"],"FARSH_BOUNCE")
    def test_oi_missing(self):
        w=Wall(100,1000000,3)
        for n in (0,1,2):self.assertFalse(w.update(at(n),"x",105,body(104,110,102,105),{}))
        self.assertEqual(w.age,0)
if __name__=="__main__":unittest.main()
