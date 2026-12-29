import sys,unittest,sqlite3,tempfile,json,hashlib
from datetime import datetime,timedelta
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/"scripts"),str(Path(__file__).resolve().parents[1]/"backend")]
import research_nifty_oi_four_patterns_v1 as p
from market_lab import nifty_three_strike_oi_service_v1 as svc
from market_lab import nifty_oi_row_f_shadow_v1 as sh, nifty_oi_quadrant_v1 as q
T=datetime(2026,12,29,10,15,tzinfo=svc.IST)
DAY=T.date().isoformat()
def case(side):
    return dict(side=side,continuation_setup="CANDLE_BREAK",wall=None,quadrant="SHORT_COVERING"),dict(
        previous_wall_strike=25350,wall_crossed=None,
        previous_wall=dict(strike=25350,side=side,quadrant="SHORT_COVERING"),
        opposing_at_wall=dict(strike=25350,side="PE" if side=="CE" else "CE",quadrant="SHORT_BUILDUP"))
class Test(unittest.TestCase):
    def test_fec_early(self):
        c,x=case("PE");r=p.pattern(c,x,32979000,[-2318000])
        self.assertEqual(r["name"],"FEC");self.assertTrue(r["early"])
        self.assertFalse(p.pattern(c,x,-2640000,[-2318000])["early"])
    def test_cec_symmetry(self):
        c,x=case("CE");r=p.pattern(c,x,-100,[1200000])
        self.assertEqual(r["name"],"CEC");self.assertTrue(r["early"])
    def test_independent_admission(self):
        for side,net,flow,allowed_model,blocked_model in (("CE",-100,[20],"OIP-002_CEC","OIP-001_FEC"),("PE",100,[-20],"OIP-001_FEC","OIP-002_CEC")):
            c,x=case(side);f=p.pattern(c,x,net,flow)
            self.assertTrue(p.allowed(allowed_model,c,x,f))
            self.assertFalse(p.allowed(blocked_model,c,x,f))
            self.assertFalse(p.allowed(allowed_model,c,x,None))
    def test_reversal_hypotheses(self):
        class Fake:
            row_e_pcr_reason=staticmethod(svc.row_e_pcr_reason)
            wall_at=staticmethod(lambda row,kind:row.get(kind))
            candidate=staticmethod(lambda row,bull,mode,ref:dict(side="CE" if bull else "PE",strike=24950 if bull else 25050,ltp=100,stop=ref["strike"]+(-20 if bull else 20),target=25100 if bull else 24900))
        for bull in (True,False):
            sign=1 if bull else -1;side="CE" if bull else "PE";other="PE" if bull else "CE"
            row=dict(spot=25000+sign*10,pcr=1.0)
            prev={"support" if bull else "resistance":{"strike":25000}}
            prior=dict(open=25000+sign*30,close=25000+sign*5)
            body=dict(open=25000-sign*2,close=25000+sign*10,low=24996 if bull else 24988,high=25012 if bull else 25004)
            sig=dict(direction="BULLISH" if bull else "BEARISH",score=6)
            qf=lambda strike,s:dict(strike=strike,side=s,quadrant="SHORT_COVERING" if s==side else "SHORT_BUILDUP")
            c,why,ev=p.reversal_candidate(row,prev,body,prior,sig,100,[sign*20],Fake,qf)
            self.assertEqual(why,"eligible");self.assertEqual(c["model"],"OIP-003_FRR" if bull else "OIP-004_CRR")
            self.assertEqual(c["stop"],25000-sign*20)
            self.assertEqual(ev["unique_legs"],3)
            for r,b,pr,f,qr,reason in (
                (dict(row,spot=25000+sign*21),body,prior,[sign*20],qf,"spot_distance"),
                (row,dict(body,**{"low" if bull else "high":25000-sign*21}),prior,[sign*20],qf,"wall_not_tested"),
                (row,body,dict(prior,open=prior["close"]),[sign*20],qf,"prior_approach"),
                (row,body,prior,[-sign*20],qf,"directional_flow"),
                (row,body,prior,[sign*20],lambda k,s:dict(strike=k,side=s,quadrant="LONG_BUILDUP"),"itm_quadrant_LONG_BUILDUP")):
                c,why,_=p.reversal_candidate(r,prev,b,pr,sig,100,f,Fake,qr)
                self.assertIsNone(c);self.assertEqual(why,reason)
            c,why,_=p.reversal_candidate(row,prev,None,prior,sig,100,[sign*20],Fake,qf)
            self.assertEqual(why,"verified_ohlc_unavailable")
    def test_invalid(self):
        c,x=case("PE")
        for net,flow in [(None,[-1]),(100,[]),(100,[None]),(100,[50])]:self.assertIsNone(p.pattern(c,x,net,flow))
        c["quadrant"]="LONG_BUILDUP";self.assertIsNone(p.pattern(c,x,100,[-50]))
        c,x=case("PE");x["wall_crossed"]=25350;self.assertIsNone(p.pattern(c,x,100,[-50]))
        c,x=case("PE");x["opposing_at_wall"]["quadrant"]="UNAVAILABLE";self.assertIsNone(p.pattern(c,x,100,[-50]))
    def test_horizon_and_gap(self):
        e=dict(recorded_at=T.isoformat(),side="PE",spot=100,expiry=DAY)
        q=[(T+timedelta(seconds=i*15),100-i,DAY) for i in range(1,61)]
        self.assertEqual(p.excursion(e,q,svc,15)["points"],60)
        self.assertIsNone(p.excursion(e,q[:20]+q[25:],svc,15))
        self.assertIsNone(p.excursion(e,q[:-3],svc,15))
    def test_anchor_not_future(self):
        def row(i,seconds,delay=0,expiry=DAY):
            rec=T+timedelta(seconds=seconds)
            return dict(id=i,recorded=rec,received=rec-timedelta(seconds=delay),provider="upstox",underlying=svc.UNDERLYING,expiry=expiry)
        rows=[row(1,0,1),row(2,10),row(3,20),row(4,181,40),row(5,245)]
        ev=p.source_rows(rows,DAY,svc)
        a=p.anchors(ev,T,svc)
        self.assertEqual(a[T]["id"],2);self.assertNotIn(T+timedelta(minutes=3),a)
    def test_discovery_split(self):
        self.assertEqual(p.holdout(DAY,[DAY]),"DISCOVERY")
        self.assertEqual(p.holdout("2026-12-11",["2026-12-11"]),"DISCOVERY")
        self.assertEqual(p.holdout("2026-09-28",["2026-09-28",DAY]),"DEVELOPMENT")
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
            result=p.day_run(repo,dbpath,DAY,svc,sh,q)
            self.assertEqual(result["coverage"]["expected_entry_boundaries"],91)
            self.assertEqual(result["coverage"]["verified_pairs"],1)
            self.assertEqual(result["pattern_matches"],1)
            self.assertTrue(result["episodes"][0]["pattern"]["early"])
            self.assertEqual(result["summary"]["FEC_CEC_EARLY"]["trades"],1)
            self.assertEqual(result["trades"]["FEC_CEC_EARLY"][0]["spot_points"],24)
            self.assertEqual(result["summary"]["OIP-002_CEC" if bull else "OIP-001_FEC"]["trades"],1)
            self.assertEqual(result["summary"]["OIP-001_FEC" if bull else "OIP-002_CEC"]["trades"],0)
            self.assertEqual(set(result["summary"]),set(p.ALL_MODELS))
            self.assertEqual(p.aggregates([result])["strategies"]["OIP-002_CEC" if bull else "OIP-001_FEC"]["trades"],1)
            self.assertEqual(hashlib.sha256(dbpath.read_bytes()).hexdigest(),original)
if __name__=="__main__":unittest.main()
