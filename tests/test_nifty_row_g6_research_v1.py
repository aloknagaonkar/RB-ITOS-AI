import unittest, sys, tempfile, sqlite3, json, hashlib
from datetime import datetime,timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import replay_nifty_row_g6_research_v1 as g
from market_lab import nifty_three_strike_oi_service_v1 as svc
from market_lab import nifty_oi_quadrant_v1 as q
from market_lab import nifty_oi_row_f_shadow_v1 as sh
T=datetime(2026,12,29,10,30,tzinfo=svc.IST)
DAY=T.date().isoformat()
class Test(unittest.TestCase):
    def candidate(self,spot=25290,close=25290,quad="SHORT_COVERING",pcr=1.0,
                  net=5000000,bull=False,wall=True,previous=True,signal=True):
        r=dict(spot=spot,pcr=pcr,support=[dict(strike=25250)],resistance=[dict(strike=25350)],
               ladder=[dict(strike=k,put_ltp=90,call_ltp=90) for k in range(25150,25551,50)])
        prev=dict(spot=25310 if not bull else 25290,
                  support=[dict(strike=25300 if wall else 25250)],resistance=[dict(strike=25300 if wall else 25350)])
        body=dict(open=25310 if not bull else 25290,close=close)
        prior=dict(high=25305,low=25295,open=25300,close=25300) if previous else None
        return g.entry_common(r,prev,body,prior,dict(direction="BULLISH" if bull else "BEARISH",score=6) if signal else None,
            net,svc,lambda *_:dict(quadrant=quad))
    def test_farsh(self):
        r,why=self.candidate()
        self.assertEqual(why,"eligible")
        self.assertEqual(r["continuation_setup"],"FARSH_TOOTA")
        self.assertEqual(r["trigger_level"],25300)
        self.assertEqual(r["stop"],25320)
    def test_candle_break_distinct(self):
        r,why=self.candidate(wall=False)
        self.assertEqual(why,"eligible")
        self.assertEqual(r["continuation_setup"],"CANDLE_BREAK")
        self.assertIsNone(r["wall"])
        self.assertEqual(r["stop"],25315)
    def test_bullish_symmetry(self):
        r,why=self.candidate(spot=25310,close=25310,bull=True,net=-5000000)
        self.assertEqual(why,"eligible")
        self.assertEqual(r["continuation_setup"],"CHHAT_TOOTI")
        self.assertEqual(r["stop"],25280)
    def test_quadrant_filter(self):
        self.assertEqual(self.candidate(quad="LONG_BUILDUP")[1],"eligible")
        for qd in ("LONG_UNWINDING","SHORT_BUILDUP","FLAT","UNAVAILABLE"):
            self.assertEqual(self.candidate(quad=qd)[1],"quadrant_"+qd)
    def test_data_gates(self):
        self.assertEqual(self.candidate(net=None)[1],"net_oi_unavailable")
        self.assertEqual(self.candidate(signal=False)[1],"cricket")
        self.assertEqual(self.candidate(pcr=1.2)[1],"pcr")
        self.assertEqual(self.candidate(close=25320)[1],"body_direction")
        self.assertEqual(self.candidate(spot=25270)[1],"trigger_distance")
        self.assertEqual(self.candidate(spot=25305,wall=False)[1],"spot_reversed_trigger")
    def test_trend_only_difference(self):
        self.assertIsNone(g.trend_reason(dict(bear=True),dict(ema10=10,ema30=20),False))
        self.assertEqual(g.trend_reason(dict(bear=False),dict(ema10=10,ema30=20),False),"trend_filter")
        self.assertEqual(g.trend_reason(dict(bear=True),dict(ema10=20,ema30=10),False),"prior_trend_not_established")
        self.assertEqual(g.trend_reason(None,None,False),"trend_unavailable")
        self.assertEqual({k:v["exit"] for k,v in g.VARIANTS.items()},{"G6_PURE_OI":"TRAIL40_20","G6_OI_EMA_RSI":"TRAIL40_20"})
    def test_trail(self):
        p=dict(side="PE",entry_spot=25300,entry_ltp=100,mfe=0,mae=0,stop=25320,target=25250)
        self.assertIsNone(g.exit_update(p,25260,140,T,"TRAIL40_20"))
        self.assertEqual(g.exit_update(p,25280,120,T,"TRAIL40_20")["exit_reason"],"TRAIL")
    def test_recorded_positive_net_replay(self):
        T=datetime(2026,12,29,9,30,tzinfo=svc.IST)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);data=root/"data";data.mkdir()
            journal=data/"live-observation/hilega-directional-market-evidence-v1"/f"{DAY}.jsonl"
            journal.parent.mkdir(parents=True)
            dbpath=data/"lab.db"
            db=sqlite3.connect(dbpath)
            db.execute("create table observations(id integer primary key, recorded_at text,snapshot text,session_date text)")
            db.execute("create index ix_observations_session_date_id on observations(session_date,id)")
            def snap(at,spot,after):
                cat=[];quotes=[]
                for strike in range(25150,25501,50):
                    for side in ("CE","PE"):
                        key=f"{strike}-{side}";cat.append(dict(key=key,strike=strike,side=side))
                        oi=3000000 if side=="PE" else 2000000
                        # PE contracts lose OI and gain premium during the break.
                        if after:oi=oi-1000000 if side=="PE" else oi+1000000
                        quotes.append(dict(key=key,oi=oi,prev_oi=2000000 if side=="CE" else 500000,
                                           ltp=120 if after and side=="PE" else 100,volume=1000))
                return dict(provider="upstox",underlying=svc.UNDERLYING,expiry=DAY,received_at=at.isoformat(),
                            spot=spot,catalog=cat,quotes=quotes)
            def insert(ident,at,spot,after=False):
                v=snap(at,spot,after)
                db.execute("insert into observations values(?,?,?,?)",(ident,at.isoformat(),json.dumps(v),DAY))
                return v
            original=[]
            a=insert(1,T-timedelta(minutes=3),25295)
            original.append(svc.make_row(a,1,T-timedelta(minutes=3),25250,[]))
            for i in range(2,14):insert(i,T-timedelta(seconds=(14-i)*15),25310)
            b=insert(14,T+timedelta(seconds=5),25290,True)
            original.append(svc.make_row(b,14,T,25250,original))
            insert(15,T+timedelta(seconds=20),25249,True)
            insert(16,T.replace(hour=15,minute=15),25249,True)
            db.commit();db.close()
            (data/"nifty_three_strike_history.json").write_text(json.dumps(dict(date=DAY,rows=original)))
            tip="0"*64
            with journal.open("wb") as f:
                for seq,minute in enumerate((18,21,24,27,30),1):
                    cut=T.replace(minute=minute)
                    close=25390-(seq-1)*25
                    if minute==27:close=25310
                    if minute==30:close=25290
                    bars=[dict(timestamp=(cut-timedelta(minutes=i)).isoformat(),
                               open=close+15,high=close+16,low=close-1,close=close) for i in (3,2,1)]
                    r=dict(model="HILEGA_MARKET_EVIDENCE_V1",sequence=seq,previous_hash=tip,kind="underlying",
                           status="OK",acquired_utc=cut.isoformat(),args=dict(now=cut.isoformat()),response=bars)
                    tip=hashlib.sha256(sh.canonical(r)).hexdigest();r["record_hash"]=tip
                    f.write(sh.canonical(r)+b"\n")
            seed=lambda *a,**kw:([dict(close=25400+(2500-i)*0.2) for i in range(2500)],{})
            result=g.run_day(root,dbpath,DAY,svc,sh,q,seed)
            self.assertEqual(result["coverage"]["causal_pairs"],1)
            audit=result["g4_audit"][T.isoformat()]
            self.assertGreater(audit["net_oi"],0)
            self.assertEqual(audit["quadrants"]["PE"]["itm"]["quadrant"],"SHORT_COVERING")
            self.assertEqual(audit["quadrants"]["PE"]["itm"]["price_change"],20)
            self.assertEqual(audit["quadrants"]["PE"]["itm"]["oi_change"],-1000000)
            for v in g.VARIANTS:
                self.assertEqual(result["variants"][v]["trades"],1)
                self.assertEqual(result["trades"][v][0]["spot_points"],41)
                self.assertEqual(audit["admission"][v],"ENTRY_MODELED")
            # Pure variant must trade even when the EMA/RSI seed is missing.
            def no_seed(*a,**kw):raise ValueError("MISSING_SEED")
            bare=g.run_day(root,dbpath,DAY,svc,sh,q,no_seed)
            self.assertEqual(bare["variants"]["G6_PURE_OI"]["trades"],1)
            self.assertEqual(bare["variants"]["G6_OI_EMA_RSI"]["trades"],0)
            self.assertEqual(bare["g4_audit"][T.isoformat()]["setups"]["G6_OI_EMA_RSI"]["reason"],"trend_unavailable")

if __name__=="__main__":unittest.main()
