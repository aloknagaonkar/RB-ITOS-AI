import unittest, sys, tempfile, sqlite3, json, hashlib
from datetime import datetime,timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import replay_nifty_row_g5_research_v1 as g
import replay_nifty_row_g4_research_v1 as g4
import replay_nifty_row_g_research_v1 as baseline
from market_lab import nifty_three_strike_oi_service_v1 as svc
from market_lab import nifty_oi_quadrant_v1 as q
from market_lab import nifty_oi_row_f_shadow_v1 as sh

T=datetime(2026,12,29,10,30,tzinfo=svc.IST)
DAY=T.date().isoformat()
def row(spot=25290):
    return dict(spot=spot,pcr=1.0, support=[dict(strike=25250)],resistance=[dict(strike=25300)],
                ladder=[dict(strike=25300,put_chg=-400000,call_chg=100000,put_ltp=90),
                        dict(strike=25350,put_ltp=120)])
def prev():return dict(spot=25310,support=[dict(strike=25300)],resistance=[dict(strike=25350)])
def test_entry(config,body=None,quadrant="SHORT_COVERING",spot=25290,trend=None):
    return g.entry_g(config,row(spot),prev(),body or dict(open=25310,close=25290),
        dict(direction="BEARISH",score=6),-1000000,trend,svc,q,lambda *_:dict(quadrant=quadrant))
class Test(unittest.TestCase):
    def test_hysteresis(self):
        self.assertEqual(g.move_atm(25300,25330,0),25350)
        self.assertEqual(g.move_atm(25300,25330,15),25300)
        self.assertEqual(g.move_atm(25300,25340,15),25350)
    def test_same_basket(self):
        def r(at,base,net):
            return dict(time=at.isoformat(),base=base,expiry=DAY,ladder=[dict(strike=k,call_chg=0,put_chg=net) for k in (25250,25300,25350,25400)])
        a=r(T,25300,1000000);b=r(T+timedelta(minutes=3),25250,500000)
        sig,net=g.same_basket_signal([a,b],25250,svc)
        self.assertEqual(sig["direction"],"BEARISH")
        self.assertEqual(net,1500000)
        self.assertIsNone(g.same_basket_signal([a,b],25250,svc,True)[0])
    def test_break_and_strict_body(self):
        body=dict(open=25320,close=25305)
        self.assertEqual(test_entry(g.VARIANTS["G1_BREAK_BODY"],body)[1],"eligible")
        self.assertEqual(test_entry(g.VARIANTS["G2_BREAK_CLOSE"],body)[1],"close_not_beyond_wall")
        self.assertEqual(test_entry(g.VARIANTS["G2_BREAK_CLOSE"])[0]["side"],"PE")
    def test_trend_and_quadrant(self):
        self.assertTrue(g.trend_state(list(range(2500,2400,-1)))["bear"])
        self.assertTrue(g.trend_state(list(range(2400,2500)))["bull"])
        self.assertEqual(test_entry(g.G3)[1],"trend_unavailable")
        self.assertEqual(test_entry(g.G3,trend=dict(bear=True),quadrant="LONG_BUILDUP")[1],"quadrant_LONG_BUILDUP")
        self.assertEqual(test_entry(g.VARIANTS["G_LONG_BUILDUP"],trend=dict(bear=True),quadrant="LONG_BUILDUP")[1],"eligible")
    def test_exit(self):
        p=dict(side="PE",entry_spot=25300,entry_ltp=100,mfe=0,mae=0,stop=25320,target=25250)
        self.assertIsNone(g.exit_update(p,25240,140,T,"TRAIL20_20"))
        self.assertEqual(g.exit_update(p,25262,120,T,"TRAIL20_20")["exit_reason"],"TRAIL")
        self.assertEqual(g.exit_update(p,25240,140,T,"TARGET")["exit_reason"],"TARGET")
        self.assertEqual(g.exit_update(p,25301,99,T,"BE30")["exit_reason"],"BREAKEVEN_30PT")
    def test_causal_body(self):
        def sample(cut):
            return (cut,cut,[dict(timestamp=(cut-timedelta(minutes=i)).isoformat(),open=100,high=103,low=99,close=101) for i in (3,2,1)])
        cut=T.replace(hour=9,minute=30)
        samples=[sample(cut.replace(minute=m)) for m in (18,21,24,27,30)]
        e=sh.Evidence(Path("unused"));e.caught_up=True
        self.assertIsNone(g.candle_trend(cut,cut-timedelta(seconds=1),e,samples,[100]*2500,svc))
        self.assertIsNotNone(g.candle_trend(cut,cut,e,samples,[100]*2500,svc))
    def test_recorded_replay(self):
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
                        quotes.append(dict(key=key,oi=oi,prev_oi=2000000 if side=="CE" else 3000000,
                                           ltp=120 if after and side=="PE" else 100,volume=1000))
                return dict(provider="upstox",underlying=svc.UNDERLYING,expiry=DAY,received_at=at.isoformat(),
                            spot=spot,catalog=cat,quotes=quotes)
            def insert(ident,at,spot,after=False):
                v=snap(at,spot,after)
                db.execute("insert into observations values(?,?,?,?)",(ident,at.isoformat(),json.dumps(v),DAY))
                return v
            original=[]
            a=insert(1,T-timedelta(minutes=3),25310)
            original.append(svc.make_row(a,1,T-timedelta(minutes=3),25250,[]))
            for i in range(2,14):insert(i,T-timedelta(seconds=(14-i)*15),25310)
            b=insert(14,T+timedelta(seconds=5),25290,True)
            original.append(svc.make_row(b,14,T,25250,original))
            insert(15,T+timedelta(seconds=20),25249,True)
            insert(16,T.replace(hour=15,minute=15),25249,True)
            db.commit();db.close()
            (data/"nifty_three_strike_history.json").write_text(json.dumps(dict(date=DAY,rows=original)))
            bars=[dict(timestamp=(T-timedelta(minutes=i)).isoformat(),open=25310,high=25311,low=25289,close=25290) for i in (3,2,1)]
            r=dict(model="HILEGA_MARKET_EVIDENCE_V1",sequence=1,previous_hash="0"*64,kind="underlying",
                   status="OK",acquired_utc=T.isoformat(),args=dict(now=T.isoformat()),response=bars)
            r["record_hash"]=hashlib.sha256(sh.canonical(r)).hexdigest()
            journal.write_bytes(sh.canonical(r)+b"\n")
            seed=lambda *a,**kw:([dict(close=25400)]*2500,{})
            result=g.run_day(root,dbpath,DAY,svc,sh,q,seed)
            old=g4.run_day(root,dbpath,DAY,svc,sh,q,seed)
            for name in g4.VARIANTS:
                self.assertEqual(result["variants"][name],old["variants"][name])
                self.assertEqual(result["trades"][name],old["trades"][name])
            self.assertEqual(result["coverage"]["causal_pairs"],1)
            self.assertEqual(result["variants"]["G2_BREAK_CLOSE"]["trades"],1)
            self.assertEqual(result["trades"]["G2_BREAK_CLOSE"][0]["spot_points"],41)
            self.assertEqual(result["variants"]["G3_TREND_D20"]["trades"],0)
    def test_recorded_g4_replay(self):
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
                        quotes.append(dict(key=key,oi=oi,prev_oi=2000000 if side=="CE" else 3000000,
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
            old=g4.run_day(root,dbpath,DAY,svc,sh,q,seed)
            for name in g4.VARIANTS:
                self.assertEqual(result["variants"][name],old["variants"][name])
                self.assertEqual(result["trades"][name],old["trades"][name])
            self.assertEqual(result["coverage"]["causal_pairs"],1)
            self.assertEqual(result["variants"]["G2_BREAK_CLOSE"]["trades"],0)
            self.assertEqual(result["variants"]["G4_BREAK1_TARGET"]["trades"],1)
            self.assertEqual(result["trades"]["G4_BREAK1_TARGET"][0]["spot_points"],41)
            self.assertEqual(result["g4_audit"][T.isoformat()]["admission"]["G4_BREAK1_TARGET"],"ENTRY_MODELED")
    def test_recorded_g5_positive_net_replay(self):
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
            old=g4.run_day(root,dbpath,DAY,svc,sh,q,seed)
            for name in g4.VARIANTS:
                self.assertEqual(result["variants"][name],old["variants"][name])
                self.assertEqual(result["trades"][name],old["trades"][name])
            self.assertEqual(result["coverage"]["causal_pairs"],1)
            self.assertEqual(result["variants"]["G2_BREAK_CLOSE"]["trades"],0)
            self.assertEqual(result["variants"]["G4_BREAK1_TARGET"]["trades"],0)
            self.assertEqual(result["variants"]["G5_BREAK1_CRICKET_TRAIL40_20"]["trades"],1)
            self.assertEqual(result["variants"]["G5_BREAK1_ABS6_TRAIL40_20"]["trades"],0)
            self.assertEqual(result["variants"]["G5_BREAK1_FLOW2_TRAIL40_20"]["trades"],0)
            self.assertGreater(result["g4_audit"][T.isoformat()]["net_oi"],0)
            self.assertEqual(result["trades"]["G5_BREAK1_CRICKET_TRAIL40_20"][0]["spot_points"],41)
            self.assertEqual(result["g4_audit"][T.isoformat()]["admission"]["G5_BREAK1_CRICKET_TRAIL40_20"],"ENTRY_MODELED")
    def g4(self,mode="BREAK1",spot=25290,body=None,previous=None,bull=False,pcr=1.0,
           net=None,quadrant="SHORT_COVERING",trend=None,prior_trend=None):
        r=row(spot);r["pcr"]=pcr
        r["ladder"] += [dict(strike=25250,call_ltp=90),dict(strike=25200,call_ltp=100)]
        prevbar=previous or dict(open=25310,close=25300,high=25315,low=25295)
        sig=dict(direction="BULLISH" if bull else "BEARISH",score=6)
        trend=trend if trend is not None else dict(bull=bull,bear=not bull)
        prior=prior_trend if prior_trend is not None else dict(ema10=25310 if bull else 25300,
                                                              ema30=25300 if bull else 25310)
        return g.entry_g4(g.VARIANTS[f"G4_{mode}_TARGET"],r,body or dict(open=25300,close=25290),
                          prevbar,sig,net if net is not None else (1000000 if bull else -1000000),
                          trend,prior,svc,q,lambda *_:dict(quadrant=quadrant))
    def test_g4_break_no_wall_required(self):
        ri,why=self.g4()
        self.assertEqual(why,"eligible")
        self.assertEqual(ri["trigger_level"],25295)
        self.assertEqual(ri["stop"],25315)
        self.assertEqual(ri["side"],"PE")
        self.assertNotIn("wall",ri)
        self.assertEqual(self.g4(spot=25280)[0]["trigger_distance"],15)
    def test_g4_pullback_distinct(self):
        p=dict(open=25290,close=25310,high=25320,low=25285)
        self.assertEqual(self.g4("BREAK1",spot=25298,previous=p,body=dict(open=25309,close=25298))[1],
                         "continuation_pattern_not_met")
        ri,why=self.g4("PULLBACK1",spot=25298,previous=p,body=dict(open=25309,close=25298))
        self.assertEqual(why,"eligible")
        self.assertEqual(ri["trigger_level"],25302.5)
        self.assertEqual(self.g4("EITHER",spot=25280,previous=p,body=dict(open=25309,close=25280))[0]["continuation_setup"],"BREAK1")
    def test_g4_symmetric_bullish(self):
        p=dict(open=25290,close=25285,high=25295,low=25280)
        ri,why=self.g4(bull=True,spot=25300,previous=p,body=dict(open=25288,close=25300))
        self.assertEqual(why,"eligible")
        self.assertEqual(ri["side"],"CE")
        self.assertEqual(ri["stop"],25275)
    def test_g4_guards(self):
        self.assertEqual(self.g4(pcr=1.16)[1],"pcr")
        self.assertEqual(self.g4(net=-599999)[1],"net_oi_confirmation")
        self.assertEqual(self.g4(trend=dict(bear=False))[1],"trend_filter")
        self.assertEqual(self.g4(prior_trend=dict(ema10=25320,ema30=25310))[1],"prior_trend_not_established")
        self.assertEqual(self.g4(spot=25295)[1],"spot_reversed_trigger")
        self.assertEqual(self.g4(spot=25274)[1],"trigger_distance")
        self.assertEqual(self.g4(quadrant="LONG_BUILDUP")[1],"quadrant_LONG_BUILDUP")
    def test_g4_verified_ohlc(self):
        cut=T
        def sample(acq,invalid=False):
            bars=[dict(timestamp=(cut-timedelta(minutes=i)).isoformat(),open=100,high=103+i,low=99,close=101) for i in (3,2,1)]
            if invalid:bars.append(bars[-1])
            return acq,acq,bars
        e=sh.Evidence(Path("unused"));e.caught_up=True;e.recent=[]
        past=sample(cut+timedelta(seconds=5))
        future=sample(cut+timedelta(seconds=50))
        invalid=sample(cut+timedelta(seconds=7),True)
        self.assertIsNone(g.verified_ohlc(cut,cut,e,[past,future],svc,q))
        self.assertIsNone(g.verified_ohlc(cut,cut+timedelta(seconds=10),e,[invalid],svc,q))
        self.assertEqual(g.verified_ohlc(cut,cut+timedelta(seconds=10),e,[past,invalid,future],svc,q)["high"],106)
        self.assertEqual(e.recent,[])
    def test_g4_variant_matrix(self):
        self.assertEqual(len(g.VARIANTS),53)
        self.assertEqual({k:g.VARIANTS[k] for k in g4.VARIANTS},g4.VARIANTS)
        self.assertEqual(len([v for v in g.VARIANTS if v.startswith("G5_")]),21)
        self.assertEqual({k:g.VARIANTS[k] for k in baseline.VARIANTS},baseline.VARIANTS)
        self.assertEqual(len([v for v in g.VARIANTS if v.startswith("G4_")]),15)
    def test_g5_flow_rules(self):
        self.assertEqual(g.oi_reason("ABS6",1000000,[-2000000],False,svc),"net_oi_confirmation")
        self.assertIsNone(g.oi_reason("CRICKET",1000000,[-2000000],False,svc))
        self.assertIsNone(g.oi_reason("FLOW2",1000000,[-600000,-600000],False,svc))
        self.assertEqual(g.oi_reason("FLOW2",1000000,[-1200000,1],False,svc),"flow_confirmation")
        self.assertEqual(g.oi_reason("FLOW3",1000000,[-1200000,-600000],False,svc),"flow_unavailable")
        self.assertIsNone(g.oi_reason("FLOW3",1000000,[200000,200000,200000],True,svc))
        self.assertEqual(g.oi_reason("FLOW3",1000000,[200000,None,200000],True,svc),"flow_unavailable")
        self.assertIsNone(g.oi_reason("FLOW12",1000000,[-1200000],False,svc))
        self.assertEqual(g.oi_reason("FLOW12",1000000,[-1199999],False,svc),"flow_confirmation")
        self.assertEqual(g.oi_reason("CRICKET",None,[],False,svc),"net_oi_unavailable")
    def test_g5_early_separate(self):
        r=row(25290)
        sig=dict(direction="BEARISH",score=6)
        body=dict(open=25300,close=25290)
        previous=dict(open=25310,close=25300,high=25315,low=25295)
        trend=dict(ema10=25305,ema30=25300,rsi9=40,wma21=55,bear=False)
        prior=dict(ema10=25310,ema30=25300,rsi9=45,wma21=56)
        def entry(rule,net):
            return g.entry_g4(g.VARIANTS[f"G5_BREAK1_{rule}_TRAIL40_20"],r,body,previous,sig,net,
                trend,prior,svc,q,lambda *_:dict(quadrant="SHORT_COVERING"),[-1200000])
        self.assertEqual(entry("CRICKET",1000000)[1],"trend_filter")
        self.assertEqual(entry("EARLY_ABS6",1000000)[1],"net_oi_confirmation")
        self.assertEqual(entry("EARLY_ABS6",-1000000)[1],"eligible")
        self.assertEqual(entry("EARLY_CRICKET",1000000)[1],"eligible")
        self.assertFalse(g.early_trend_ok(25302,trend,False))
        self.assertTrue(g.early_trend_ok(25310,dict(ema10=25300,ema30=25305,rsi9=60,wma21=55),True))
    def test_g5_locked_flow_gap(self):
        def r(at,base,net):
            return dict(time=at.isoformat(),base=base,expiry=DAY,ladder=[dict(strike=k,call_chg=0,put_chg=net) for k in (25250,25300,25350)])
        a=r(T,25250,1000000);b=r(T+timedelta(minutes=3),25250,500000)
        sig,net,changes=g.same_basket_signal([a,b],25250,svc,locked=True,include_changes=True)
        self.assertEqual(changes,[-1500000])
        self.assertEqual(sig["direction"],"BEARISH")
        b["time"]=(T+timedelta(minutes=6)).isoformat()
        self.assertEqual(g.same_basket_signal([a,b],25250,svc,locked=True,include_changes=True)[2],[])
        b["time"]=(T+timedelta(minutes=3)).isoformat();a["base"]=25300
        self.assertEqual(g.same_basket_signal([a,b],25250,svc,locked=True,include_changes=True)[2],[])
    def test_summary(self):
        s=g.summary([dict(spot_points=x,option_points=None) for x in (20,-10,5,-20)],1)
        self.assertEqual(s["net_spot_points"],-5)
        self.assertEqual(s["max_closed_trade_dd_points"],25)
        self.assertEqual(s["unresolved"],1)
if __name__=="__main__":unittest.main()
