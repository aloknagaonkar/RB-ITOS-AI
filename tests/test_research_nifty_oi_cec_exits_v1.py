import sys,unittest,tempfile,sqlite3,json,hashlib,copy
from pathlib import Path
from datetime import datetime,timedelta
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/"scripts"),str(Path(__file__).resolve().parents[1]/"backend")]
import research_nifty_oi_cec_exits_v1 as m
from market_lab import nifty_three_strike_oi_service_v1 as svc
from market_lab import nifty_oi_quadrant_v1 as q

DAY="2026-12-18";T=datetime.fromisoformat(DAY+"T10:30:30+05:30");CUT=T.replace(second=0)
def obs(i,sec,expiry=DAY):
    at=T+timedelta(seconds=sec)
    return dict(id=i,recorded=at,received=at,expiry=expiry,provider="upstox",underlying=svc.UNDERLYING)
def snap(o,spot=25340,price=100,key="CE25300"):
    return dict(provider="upstox",underlying=svc.UNDERLYING,expiry=o["expiry"],received_at=o["received"].isoformat(),
                spot=spot,catalog=[dict(key=key,strike=25300,side="CE")],
                quotes=[dict(key=key,ltp=price,oi=1000,prev_oi=1000,volume=100)])
def row(i=1,at=T,original=True):
    r=dict(time=at.replace(second=0).isoformat(),recorded_at=at.isoformat(),quote_received_at=at.isoformat(),
           observation_id=i,expiry=DAY,side="CE",spot=25340,wall=25350,prewall=True,distance=10,
           body={"close":25339},previous_body={"close":25325},flow_changes=[10,7,-2],cricket_aligned=True,
           pcr_pass=True,candle_break=True,wall_leg={"quadrant":"SHORT_COVERING"},opposite_leg={"quadrant":"SHORT_BUILDUP"},
           itm_leg={"quadrant":"SHORT_COVERING"},original_fingerprint=original,wall_persistence={"oi_fall_2of3":True},
           net_oi=10,wall_shift=0,outcomes={"30":{"label":"NEVER_CROSSED"}})
    r["variants"]=m.formation.variants(r);return r
def position(policy):
    o=obs(1,0)
    return m.new_position(row(),o,25340,snap(o),svc,q,"CEC_PERSISTENT|"+policy)

class TestCEC(unittest.TestCase):
    def test_fixed_targets_and_stops(self):
        for name,stop,target in (("A_SL20_T40",20,40),("B_SL25_T50",25,50),("C_SL30_T60",30,60)):
            self.assertIsNone(m.exit_reason(name,target-1,target-1,T))
            self.assertEqual(m.exit_reason(name,target,target,T),"TARGET")
            self.assertEqual(m.exit_reason(name,-stop,0,T),"STOP_LOSS")
    def test_trailing_and_be(self):
        self.assertIsNone(m.exit_reason("D_SL25_TRAIL30_20",1,29,T))
        self.assertEqual(m.exit_reason("D_SL25_TRAIL30_20",10,30,T),"TRAIL")
        self.assertIsNone(m.exit_reason("E_SL30_TRAIL40_20",0,39,T))
        self.assertEqual(m.exit_reason("E_SL30_TRAIL40_20",20,40,T),"TRAIL")
        self.assertEqual(m.exit_reason("F_SL30_BE30_TRAIL40_20",-1,31,T),"BE30")
        self.assertEqual(m.exit_reason("F_SL30_BE30_TRAIL40_20",19,40,T),"TRAIL")
        self.assertEqual(m.exit_reason("A_SL20_T40",1,1,T.replace(hour=15,minute=15)),"EOD_1515")
    def test_selection_ignores_future_and_quiet_dedup(self):
        rs=[row(1),row(2,T+timedelta(minutes=3)),row(3,T+timedelta(minutes=18),False)]
        a=m.choose(rs,DAY,svc)
        self.assertEqual([r["observation_id"] for r in a["CEC_PERSISTENT"]],[1,3])
        self.assertEqual([r["observation_id"] for r in a["CEC_ORIGINAL"]],[1])
        rs[0]["outcomes"]["30"]["label"]="SUSTAINED_BREAK_20"
        self.assertEqual(a,m.choose(rs,DAY,svc))
        rs[0]["variants"].append("FAKE")
        with self.assertRaisesRegex(ValueError,"REPORT_VARIANTS_MISMATCH"):m.choose(rs,DAY,svc)
    def test_future_recording_guard(self):
        r=row();r["recorded_at"]=(CUT+timedelta(seconds=61)).isoformat()
        with self.assertRaisesRegex(ValueError,"REPORT_CAUSAL"):m.choose([r],DAY,svc)
    def test_same_contract_and_sampled_exit(self):
        p=position("A_SL20_T40");o=obs(2,15)
        status,r=m.update(p,o,25385,snap(o,25385,120,key="OTHER"),svc,q)
        self.assertEqual(status,"CLOSED");self.assertEqual(r["spot_points"],45)
        self.assertIsNone(r["option_points"])
        self.assertEqual(p["strike"],25300)
    def test_missing_option_entry_not_fake_profit(self):
        o=obs(1,0);s=snap(o);s["quotes"]=[]
        p=m.new_position(row(),o,25340,s,svc,q,"CEC_PERSISTENT|A_SL20_T40")
        self.assertIsNone(p["entry_ltp"])
        o2=obs(2,15)
        status,r=m.update(p,o2,25385,snap(o2,25385),svc,q)
        self.assertEqual(status,"CLOSED");self.assertIsNone(r["option_points"])
        self.assertIsNone(m.stats([r],[])["option"]["net"])
    def test_gaps_no_synthetic_exit(self):
        p=position("A_SL20_T40");o=obs(2,46)
        status,r=m.update(p,o,25400,snap(o,25400),svc,q)
        self.assertEqual(status,"UNRESOLVED");self.assertNotIn("spot_points",r)
    def test_identity_mismatch(self):
        o=obs(2,0)
        self.assertIsNone(m.new_position(row(),o,25340,snap(o),svc,q,"CEC_PERSISTENT|A_SL20_T40"))
    def test_db_replay_readonly_independent_policies(self):
        with tempfile.TemporaryDirectory() as d:
            dbp=Path(d)/"lab.db";db=sqlite3.connect(dbp)
            db.execute("CREATE TABLE observations(id INTEGER PRIMARY KEY,recorded_at TEXT,snapshot TEXT,session_date TEXT)")
            for i,sec,spot,price in ((1,0,25340,100),(2,15,25372,116),(3,30,25385,128),(4,45,25402,140),(5,60,25380,125)):
                o=obs(i,sec)
                db.execute("INSERT INTO observations VALUES(?,?,?,?)",(i,o["recorded"].isoformat(),json.dumps(snap(o,spot,price)),DAY))
            db.commit();db.close();before=hashlib.sha256(dbp.read_bytes()).hexdigest()
            r=m.day_run(dbp,DAY,[row()],svc,q)
            for model in ("CEC_PERSISTENT","CEC_ORIGINAL"):
                self.assertEqual(r["closed"][model+"|A_SL20_T40"][0]["spot_points"],45)
                self.assertEqual(r["closed"][model+"|B_SL25_T50"][0]["spot_points"],62)
                self.assertEqual(r["closed"][model+"|E_SL30_TRAIL40_20"][0]["spot_points"],40)
                self.assertEqual(r["closed"][model+"|F_SL30_BE30_TRAIL40_20"][0]["option_points"],25)
            self.assertEqual(before,hashlib.sha256(dbp.read_bytes()).hexdigest())
    def test_unresolved_blocks_later_entries(self):
        with tempfile.TemporaryDirectory() as d:
            dbp=Path(d)/"lab.db";db=sqlite3.connect(dbp)
            db.execute("CREATE TABLE observations(id INTEGER PRIMARY KEY,recorded_at TEXT,snapshot TEXT,session_date TEXT)")
            for i,sec,spot in ((1,0,25340),(2,46,25345),(3,900,25340),(4,915,25400)):
                o=obs(i,sec)
                db.execute("INSERT INTO observations VALUES(?,?,?,?)",(i,o["recorded"].isoformat(),json.dumps(snap(o,spot)),DAY))
            db.commit();db.close()
            r=m.day_run(dbp,DAY,[row(),row(3,T+timedelta(minutes=15))],svc,q)
            model="CEC_PERSISTENT|A_SL20_T40"
            self.assertEqual(len(r["unresolved"][model]),1)
            self.assertNotIn(model,r["closed"])
            self.assertEqual(r["per_model"][model]["suppressed_active_blocked_or_same_sample"],1)
if __name__=="__main__":unittest.main()
