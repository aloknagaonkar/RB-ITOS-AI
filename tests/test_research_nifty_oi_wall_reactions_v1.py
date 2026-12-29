import sys,unittest,sqlite3,tempfile,json,hashlib
from datetime import datetime,timedelta
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/"scripts"),str(Path(__file__).resolve().parents[1]/"backend")]
import research_nifty_oi_wall_reactions_v1 as w
from market_lab import nifty_three_strike_oi_service_v1 as svc
from market_lab import nifty_oi_row_f_shadow_v1 as sh, nifty_oi_quadrant_v1 as q
T=datetime(2026,12,29,10,15,tzinfo=svc.IST)
DAY=T.date().isoformat()
class Test(unittest.TestCase):
    def test_support_hold_and_failure_both_count(self):
        body=dict(open=100,high=107,low=95,close=106)
        self.assertEqual(w.contact(body,100,"FARSH")["close_side"],"HELD_SIDE")
        self.assertEqual(w.contact(body,100,"FARSH")["wick_penetration"],5)
        body.update(close=96)
        self.assertEqual(w.contact(body,100,"FARSH")["close_side"],"THROUGH")
    def test_resistance_and_opposite_color(self):
        body=dict(open=90,high=103,low=85,close=95)
        r=w.contact(body,100,"CHHAT")
        self.assertEqual(r["close_side"],"HELD_SIDE")
        self.assertEqual(r["color"],"GREEN") # no red-candle selection
        self.assertEqual(r["wick_penetration"],3)
    def test_crossings_included_and_no_contact_excluded(self):
        self.assertEqual(w.contact(dict(open=130,high=150,low=60,close=70),100,"FARSH")["close_side"],"THROUGH")
        self.assertIsNone(w.contact(dict(open=130,high=150,low=121,close=140),100,"FARSH"))
        self.assertIsNotNone(w.contact(dict(open=130,high=150,low=120,close=140),100,"FARSH"))
    def test_episode_identity(self):
        def rec(m,k="FARSH",strike=100):
            return dict(time=(T+timedelta(minutes=m)).isoformat(),kind=k,wall_strike=strike,expiry="2026-12-29")
        r=[rec(0),rec(3),rec(6,"CHHAT"),rec(6,strike=150),rec(18),rec(33)]
        w.mark_episodes(r,svc)
        self.assertEqual([x["episode_first"] for x in r],[True,False,True,True,True,True])
    def test_outcome_coverage_and_failed_cases(self):
        def event(pts):
            return dict(time=T.isoformat(),outcomes={str(h):None if pts is None else dict(points=pts,mfe=max(0,pts),mae=max(0,-pts)) for h in w.HORIZONS})
        out=w.stats([event(25),event(-30),event(None)])["horizons"]["30"]
        self.assertEqual(out["covered"],2);self.assertEqual(out["missing"],1)
        self.assertEqual(out["positive_end_pct"],50);self.assertEqual(out["adverse20_pct"],50)
    def test_fixed_strike_context(self):
        row=dict(time=T.isoformat(),observed_at=T.isoformat(),spot=119,pcr=1,base=100,expiry="2026-12-29",
            ladder=[dict(strike=100,call_oi=20,put_oi=40,call_ltp=19,put_ltp=10),dict(strike=150,call_oi=99)],
            support=[dict(strike=100,oi=40)],resistance=[dict(strike=150,oi=99)])
        a=w.point(row,100,svc)
        self.assertEqual(a["fixed_leg"]["call_oi"],20)
        self.assertEqual(a["resistance"]["strike"],150)
    def test_full_day_reconstruction(self):self.full_day(False)
    def test_full_day_cec_reconstruction(self):self.full_day(True)
    def full_day(self,bull):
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
                snap=dict(provider="upstox",underlying=svc.UNDERLYING,expiry=DAY,received_at=at.isoformat(),spot=spot,catalog=catalog,quotes=quotes)
                db.execute("INSERT INTO observations VALUES(?,?,?,?)",(i+1,at.isoformat(),json.dumps(snap),DAY))
            db.commit();db.close()
            journal=repo/"data/live-observation/hilega-directional-market-evidence-v1"/f"{DAY}.jsonl";journal.parent.mkdir(parents=True)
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
            result=w.day_run(repo,dbpath,DAY,svc,sh,q)
            self.assertEqual(result["coverage"]["expected_boundaries"],125)
            self.assertGreaterEqual(result["coverage"]["verified_boundaries"],1)
            self.assertGreater(len(result["contacts"]),0)
            self.assertTrue(any(x["kind"]==("CHHAT" if bull else "FARSH") for x in result["contacts"]))
            for event in result["contacts"]:
                self.assertIn("quadrants",event)
                self.assertIn("outcomes",event)
                self.assertTrue(all(x["phase"]=="AFTER_OUTCOME_ONLY" for x in event["trace"] if x["offset_min"]>0))
            self.assertEqual(hashlib.sha256(dbpath.read_bytes()).hexdigest(),original)
if __name__=="__main__":unittest.main()
