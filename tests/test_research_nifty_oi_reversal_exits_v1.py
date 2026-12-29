import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime,timedelta
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/"scripts"),str(Path(__file__).resolve().parents[1]/"backend")]
import research_nifty_oi_reversal_exits_v1 as m
from test_research_nifty_oi_wall_formation_v1 import fixture,DAY
from market_lab import nifty_three_strike_oi_service_v1 as svc
from market_lab import nifty_oi_quadrant_v1 as q

T=datetime.fromisoformat(DAY+"T10:30:40+05:30")
def obs(i,seconds,expiry=DAY):
    t=T+timedelta(seconds=seconds)
    return dict(id=i,recorded=t,received=t,expiry=expiry,provider="upstox",underlying=svc.UNDERLYING)

def snap(o,spot=105,price=100,key="CE100"):
    return dict(provider="upstox",underlying=svc.UNDERLYING,expiry=o["expiry"],received_at=o["received"].isoformat(),
                spot=spot,catalog=[dict(key=key,strike=50,side="CE")],
                quotes=[dict(key=key,ltp=price,oi=1000,prev_oi=1000,volume=100)])

def contact():
    r=fixture();r.update(side="CE",recorded_at=T.isoformat(),quote_received_at=T.isoformat(),observation_id=1)
    return r

class Tests(unittest.TestCase):
    def test_stop_target_and_be(self):
        for p,t in (("SL20_T20",20),("SL20_T30",30),("SL20_T40",40)):
            self.assertIsNone(m.exit_reason(p,t-1,t-1,T))
            self.assertEqual(m.exit_reason(p,t,t,T),"TARGET")
            self.assertEqual(m.exit_reason(p,-21,0,T),"STOP_LOSS")
        self.assertIsNone(m.exit_reason("BE30_T40",0,29,T))
        self.assertEqual(m.exit_reason("BE30_T40",-1,31,T),"BE30")
    def test_trail_and_eod(self):
        self.assertIsNone(m.exit_reason("TRAIL40_20",5,39,T))
        self.assertEqual(m.exit_reason("TRAIL40_20",19,40,T),"TRAIL")
        self.assertEqual(m.exit_reason("TRAIL20_20",0,20,T),"TRAIL")
        self.assertEqual(m.exit_reason("SL20_T40",1,1,T.replace(hour=15,minute=15)),"EOD_1515")
    def test_entry_exact_identity(self):
        r=contact();o=obs(1,0)
        p=m.new_position(r,o,105,snap(o),svc,q,"FBR_FB1|SL20_T20")
        self.assertEqual(p["strike"],50)
        self.assertIsNone(m.new_position(r,obs(2,0),105,snap(o),svc,q,"FBR_FB1|SL20_T20"))
        self.assertIsNone(m.new_position(r,o,106,snap(o),svc,q,"FBR_FB1|SL20_T20"))
    def test_first_sample_exit_and_missing_option(self):
        r=contact();o=obs(1,0);p=m.new_position(r,o,105,snap(o),svc,q,"FBR_FB1|SL20_T20")
        o2=obs(2,15);status,result=m.update(p,o2,129,snap(o2,129,120,key="DIFFERENT"),svc,q)
        self.assertEqual(status,"CLOSED");self.assertEqual(result["spot_points"],24)
        self.assertIsNone(result["option_points"])
    def test_gap_no_fill(self):
        o=obs(1,0);p=m.new_position(contact(),o,105,snap(o),svc,q,"FBR_FB1|SL20_T20")
        o2=obs(2,46);status,result=m.update(p,o2,140,snap(o2,140),svc,q)
        self.assertEqual(status,"UNRESOLVED")
        self.assertNotIn("spot_points",result)
    def test_unpriced_not_zero(self):
        a=m.stats([dict(spot_points=5,option_points=None,exit_reason='TARGET')],[])
        self.assertEqual(a['option_unpriced'],1);self.assertIsNone(a['option']['net'])
    def test_signal_future_not_used(self):
        r=contact();names=m.signal_names(r)
        r["outcomes"]["30"]["points"]=-500
        self.assertEqual(names,m.signal_names(r));self.assertEqual(names,["FBR_FB1","FBR_FB3","FBR_FB5"])
    def test_crr_candidate(self):
        r=contact();r.update(kind="CHHAT",side="PE",flow_changes=[-1,-2,-3])
        r["quadrants"]["call_at_wall"]["quadrant"]="SHORT_BUILDUP"
        r["quadrants"]["put_at_wall"]["quadrant"]="SHORT_COVERING"
        self.assertEqual(m.signal_names(r),["CRR_A"])
    def test_db_readonly_replay(self):
        with tempfile.TemporaryDirectory() as d:
            dbp=Path(d)/"lab.db";db=sqlite3.connect(dbp)
            db.execute("CREATE TABLE observations(id INTEGER PRIMARY KEY,recorded_at TEXT,snapshot TEXT,session_date TEXT)")
            for i,sec,spot,price in ((1,0,105,100),(2,15,130,115),(3,30,150,140),(4,45,125,120)):
                o=obs(i,sec)
                db.execute("INSERT INTO observations VALUES(?,?,?,?)",(i,o["recorded"].isoformat(),json.dumps(snap(o,spot,price)),DAY))
            db.commit();db.close();before=dbp.read_bytes()
            result=m.day_run(dbp,DAY,[contact()],svc,q)
            self.assertEqual(result["closed"]["FBR_FB1|SL20_T20"][0]["spot_points"],25)
            self.assertEqual(result["closed"]["FBR_FB1|SL20_T40"][0]["option_points"],40)
            self.assertEqual(result["closed"]["FBR_FB1|TRAIL40_20"][0]["exit_reason"],"TRAIL")
            self.assertEqual(before,dbp.read_bytes())

if __name__=="__main__":unittest.main()
