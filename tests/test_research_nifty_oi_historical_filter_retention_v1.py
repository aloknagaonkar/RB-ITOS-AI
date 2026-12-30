import hashlib,json,sqlite3,sys,tempfile,unittest
from pathlib import Path
from datetime import datetime,timedelta
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/"scripts"),str(Path(__file__).resolve().parents[1]/"backend")]
import research_nifty_oi_historical_filter_retention_v1 as h
from market_lab import nifty_three_strike_oi_service_v1 as svc,nifty_oi_row_f_shadow_v1 as sh,nifty_oi_quadrant_v1 as q
class Tests(unittest.TestCase):
    def test_dec30_and_winner(self):
        ev=dict(traded=dict(strike=25400,side="CE",quadrant="LONG_UNWINDING"),opposing_wall=dict(strike=25450,side="PE",quadrant="LONG_BUILDUP"))
        g,a=h.model_gates("CE",25400,25450,25468.7,dict(open=25474.35,close=25480),ev)
        self.assertTrue(g["BASE_F"])
        self.assertEqual(a["lag"],11.3)
        self.assertFalse(any(g[m] for m in h.MODELS if m.startswith("F_")))
        ev=dict(traded=dict(strike=25400,side="PE",quadrant="LONG_UNWINDING"),opposing_wall=dict(strike=25300,side="CE",quadrant="SHORT_BUILDUP"))
        g,_=h.model_gates("PE",25400,25300,25282.35,dict(open=25290,close=25280.9),ev)
        self.assertTrue(all(g.values()))
    def test_cohort_fixed(self):
        days=["2026-12-21","2026-12-22","2026-12-23","2026-12-29"]
        self.assertEqual(h.cohort(days[-1],days),"DISCOVERY")
        self.assertEqual(h.cohort(days[-2],days),"CHRONOLOGICAL_CHECK")
    def test_source_and_baseline_full_day(self):
        day="2026-12-23";start=datetime(2026,12,23,9,15,tzinfo=svc.IST)
        with tempfile.TemporaryDirectory() as tmp:
            repo=Path(tmp);dbpath=repo/"lab.db"
            with sqlite3.connect(dbpath) as db:
                db.execute("CREATE TABLE observations(id INTEGER PRIMARY KEY,recorded_at TEXT,snapshot TEXT,session_date TEXT)")
                db.execute("CREATE INDEX ix_observations_session_date_id ON observations(session_date,id)")
                catalog=[];quotes=[]
                for strike in range(25200,25501,50):
                    for side in ("CE","PE"):
                        key=f"{strike}-{side}";catalog.append(dict(key=key,strike=strike,side=side))
                        quotes.append(dict(key=key,oi=3000000,prev_oi=2000000,ltp=100,volume=1000))
                for i in range(1501):
                    at=start+timedelta(seconds=15*i)
                    snap=dict(provider="upstox",underlying=svc.UNDERLYING,expiry=day,received_at=at.isoformat(),spot=25362,catalog=catalog,quotes=quotes)
                    db.execute("INSERT INTO observations VALUES(?,?,?,?)",(i+1,at.isoformat(),json.dumps(snap),day))
            journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{day}.jsonl"
            journal.parent.mkdir(parents=True);tip="0"*64
            with journal.open("wb") as f:
                for i in range(1,126):
                    cut=start+timedelta(minutes=i*3)
                    bars=[dict(timestamp=(cut-timedelta(minutes=j)).isoformat(),open=25360,high=25363,low=25359,close=25362) for j in (3,2,1)]
                    # Include previous complete body in the same causal response.
                    if i>1:bars += [dict(timestamp=(cut-timedelta(minutes=j)).isoformat(),open=25360,high=25363,low=25359,close=25362) for j in (6,5,4)]
                    rec=dict(model="HILEGA_MARKET_EVIDENCE_V1",sequence=i,previous_hash=tip,kind="underlying",status="OK",acquired_utc=cut.isoformat(),args=dict(now=cut.isoformat()),response=bars)
                    tip=hashlib.sha256(sh.canonical(rec)).hexdigest();rec["record_hash"]=tip;f.write(sh.canonical(rec)+b"\n")
            before=hashlib.sha256(dbpath.read_bytes()).hexdigest()
            result=h.day_run(repo,dbpath,day,svc,sh,q)
            self.assertTrue(result["reference_baseline_match"]);self.assertEqual(result["coverage"]["verified_pairs"],91)
            self.assertEqual(result["summary"]["BASE_F"]["closed"],0)
            self.assertEqual(h.aggregate([result])["F_QL5"]["sessions"],1)
            self.assertEqual(hashlib.sha256(dbpath.read_bytes()).hexdigest(),before)
if __name__=="__main__":unittest.main()
