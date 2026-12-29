import sys
import unittest
from datetime import datetime,timedelta
from pathlib import Path
import tempfile, sqlite3, json, hashlib

sys.path[:0]=[str(Path(__file__).resolve().parents[1]/"scripts"),str(Path(__file__).resolve().parents[1]/"backend")]
import research_nifty_oi_prebreak_formation_v1 as p
from market_lab import nifty_three_strike_oi_service_v1 as svc
from market_lab import nifty_oi_quadrant_v1 as q, nifty_oi_row_f_shadow_v1 as sh

T=datetime(2026,12,18,10,15,tzinfo=svc.IST)
EXP="2026-12-24"

def row(side="CE",wall=100,spot=90,at=T):
    return dict(side=side,wall=wall,spot=spot,expiry=EXP,time=at.isoformat(),
                recorded_at=at.isoformat(),quote_received_at=(at-timedelta(seconds=1)).isoformat())

def quotes(prices,expiry=EXP):
    return [(T+timedelta(seconds=15*i),T+timedelta(seconds=15*i-1),spot,expiry)
            for i,spot in enumerate(prices,1)]

class TestPrebreak(unittest.TestCase):
    def test_strict_mirror_before_wall(self):
        for sign in (1,-1):
            spot=100-10*sign
            self.assertTrue(p.prewall(dict(spot=spot),dict(spot=spot),dict(close=spot),dict(close=spot),100,sign))
            self.assertFalse(p.prewall(dict(spot=100),dict(spot=spot),dict(close=spot),dict(close=spot),100,sign))
            self.assertFalse(p.prewall(dict(spot=spot),dict(spot=spot),dict(close=spot),dict(close=100+sign),100,sign))
            self.assertFalse(p.prewall(dict(spot=100-151*sign),dict(spot=spot),dict(close=spot),dict(close=spot),100,sign))
    def test_sampled_outcomes_all_four(self):
        for side,sign in (("CE",1),("PE",-1)):
            r=row(side,spot=100-10*sign)
            for path,expected in [([90]*20,"NEVER_CROSSED"),
                 ([101]*19+[90],"FALSE_BREAK_RECLAIM"),
                 ([101]*20,"CROSSED_WEAK_END"),
                 ([120]*20,"SUSTAINED_BREAK_20")]:
                x=p.classify(r,quotes([100+sign*(v-100) for v in path]),[],5,svc)
                self.assertEqual(x["label"],expected)
                self.assertEqual(x["points"],path[-1]-90)
                self.assertIsNone(x["first_verified_close_beyond_at"])
    def test_coverage_and_wrong_expiry(self):
        r=row()
        self.assertIsNone(p.classify(r,quotes([120]*19),[],5,svc))
        self.assertIsNone(p.classify(r,quotes([120]*20,"2027-01-01"),[],5,svc))
        xs=quotes([120]*20); self.assertIsNone(p.classify(r,xs[:3]+xs[7:],[],5,svc))
    def test_receipt_causality_prevents_future_recorded_stale_cross(self):
        r=row()
        xs=quotes([90]*20)
        xs[0]=(xs[0][0],T-timedelta(seconds=2),120,EXP)
        self.assertEqual(p.classify(r,xs,[],5,svc)["label"],"NEVER_CROSSED")
        xs=quotes([90]*20);xs[1]=(xs[1][0],xs[0][1]-timedelta(seconds=1),120,EXP)
        self.assertIsNone(p.classify(r,xs,[],5,svc))
    def test_verified_future_close_separate_and_bounded(self):
        cs=[dict(recorded_at=(T+timedelta(minutes=n)).isoformat(),expiry=EXP,body=dict(close=101),spot=101) for n in (0,6)]
        a=p.classify(row(),quotes([90]*20),cs,5,svc)
        self.assertIsNone(a["first_verified_close_beyond_at"])
        cs.append(dict(recorded_at=(T+timedelta(minutes=3)).isoformat(),expiry=EXP,body=dict(close=101),spot=101))
        self.assertIsNotNone(p.classify(row(),quotes([120]*20),cs,5,svc)["first_verified_close_beyond_at"])
    def test_fixed_contract_key_and_persistence(self):
        rs=[];snaps={}
        for i in range(6):
            at=T+timedelta(minutes=3*(i-5))
            rs.append(dict(time=at.isoformat(),observed_at=at.isoformat(),observation_id=i,spot=90,
                           expiry=EXP,pcr=1.0,resistance=[],support=[]))
            key="OTHER" if i==0 else "CE100"
            snaps[i]=dict(catalog=[dict(key=key,strike=100,side="CE"),dict(key="PE100",strike=100,side="PE")],
                          quotes=[dict(key=key,ltp=10+i,oi=1000-10*i),dict(key="PE100",ltp=20-i,oi=1000+10*i)])
        tr=p.fixed_trace(100,"CE",rs,snaps,svc,q)
        self.assertIsNone(tr[0]["legs"]["CE"])
        a=p.persistence(tr,"CE")
        self.assertTrue(a["oi_fall_2of3"]);self.assertEqual(a["total_9m"],-30);self.assertIsNone(a["total_15m"])
        self.assertTrue(p.persistence(tr,"PE")["oi_rise_2of3"])
        rs[-2]["expiry"]="OTHER"
        self.assertIsNone(p.persistence(p.fixed_trace(100,"CE",rs,snaps,svc,q),"CE")["oi_fall_2of3"])
    def test_variants_ignore_future_and_keep_long_buildup_separate(self):
        r=dict(prewall=True,side="CE",distance=25,flow_changes=[10,3,-1],cricket_aligned=True,pcr_pass=True,
               candle_break=True,wall_leg=dict(quadrant="SHORT_COVERING"),opposite_leg=dict(quadrant="SHORT_BUILDUP"),
               itm_leg=dict(quadrant="SHORT_COVERING"),original_fingerprint=True,
               wall_persistence=dict(oi_fall_2of3=True),net_oi=-20,wall_shift=50)
        a=p.variants(r);self.assertIn("TRIPLE_PLUS_PERSISTENT_FLOW",a);self.assertNotIn("DIST_LE_20",a)
        self.assertIn("EARLY_NET_OPPOSED",a)
        r["outcomes"]={"30":{"label":"NEVER_CROSSED"}}
        self.assertEqual(a,p.variants(r))
        r["itm_leg"]["quadrant"]="LONG_BUILDUP"
        self.assertIn("TRIPLE_SC_SB_LB",p.variants(r));self.assertNotIn("TRIPLE_SC_SB_SC",p.variants(r))
        r["prewall"]=False;self.assertEqual(p.variants(r),[])
    def test_episode_quiet_period_fixed_wall_and_side(self):
        rs=[dict(row(at=T+timedelta(minutes=m),side=s,wall=w),variants=["X"]) for m,s,w in
            [(0,"CE",100),(3,"CE",100),(6,"PE",100),(6,"CE",150),(17,"CE",100),(32,"CE",100)]]
        self.assertEqual(p.episodes(rs,"X",svc),[rs[i] for i in (0,3,2,5)])
    def test_stats_missing_is_not_failure(self):
        result=p.classify(row(),quotes([120]*20),[],5,svc)
        rs=[dict(row(),outcomes={str(h):result if h==5 and ok else None for h in p.HORIZONS}) for ok in (True,False)]
        s=p.stats(rs)["horizons"]["5"]
        self.assertEqual((s["covered"],s["missing"],s["sustained_pct"]),(1,1,100))
    def test_full_day_reconstruction(self):self.full_day(False)
    def test_full_day_cec_reconstruction(self):self.full_day(True)
    def full_day(self,bull):
        day=T.date().isoformat()
        start=T.replace(hour=9,minute=15)
        cut=start+timedelta(minutes=15)
        with tempfile.TemporaryDirectory() as tmp:
            repo=Path(tmp);dbpath=repo/"lab.db"
            db=sqlite3.connect(dbpath)
            db.execute("CREATE TABLE observations(id INTEGER PRIMARY KEY,recorded_at TEXT,snapshot TEXT,session_date TEXT)")
            db.execute("CREATE INDEX ix_observations_session_date_id ON observations(session_date,id)")
            for i in range(1501):
                at=start+timedelta(seconds=15*i);after=at>=cut
                spot=25362 if not after else 25352 if at==cut else 25305 if at==cut+timedelta(seconds=15) else 25328
                if bull:spot=50700-spot
                catalog=[];quotes=[]
                for strike in range(25200,25501,50):
                    for side in ("PE","CE"):
                        key=f"{strike}-{side}";catalog.append(dict(key=key,strike=strike,side=("CE" if side=="PE" else "PE") if bull else side))
                        quotes.append(dict(key=key,oi=(2000000 if after else 3000000) if side=="PE" else (3000000 if after else 2000000),
                            prev_oi=500000 if side=="PE" else 2000000,ltp=(120 if side=="PE" else 80) if after else 100,volume=1000))
                snap=dict(provider="upstox",underlying=svc.UNDERLYING,expiry=day,received_at=at.isoformat(),spot=spot,catalog=catalog,quotes=quotes)
                db.execute("INSERT INTO observations VALUES(?,?,?,?)",(i+1,at.isoformat(),json.dumps(snap),day))
            db.commit();db.close()
            journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl";journal.parent.mkdir(parents=True)
            tip="0"*64
            with journal.open("wb") as f:
                for seq,boundary in enumerate((cut-timedelta(minutes=3),cut),1):
                    close=25361 if seq==1 else 25352
                    bars=[dict(timestamp=(boundary-timedelta(minutes=i)).isoformat(),open=close+2,high=close+3,low=close-1,close=close) for i in (3,2,1)]
                    if bull:
                        for b in bars:
                            b.update(open=50700-b["open"],close=50700-b["close"],high=50700-b["low"],low=50700-b["high"])
                    rec=dict(model="HILEGA_MARKET_EVIDENCE_V1",sequence=seq,previous_hash=tip,kind="underlying",status="OK",acquired_utc=boundary.isoformat(),args=dict(now=boundary.isoformat()),response=bars)
                    tip=hashlib.sha256(sh.canonical(rec)).hexdigest();rec["record_hash"]=tip;f.write(sh.canonical(rec)+b"\n")
            original=hashlib.sha256(dbpath.read_bytes()).hexdigest()
            result=p.day_run(repo,dbpath,day,svc,sh,q)
            self.assertEqual(result["counts"]["expected_entry_boundaries"],91)
            self.assertGreaterEqual(result["counts"]["verified_entry_boundaries"],1)
            rs=[x for x in result["rows"] if x["side"]==("CE" if bull else "PE")]
            self.assertTrue(rs)
            self.assertTrue(all(x["prewall"] for x in rs))
            self.assertTrue(any(x["outcomes"]["5"] is not None for x in rs))
            self.assertEqual(hashlib.sha256(dbpath.read_bytes()).hexdigest(),original)
if __name__=="__main__":unittest.main()
