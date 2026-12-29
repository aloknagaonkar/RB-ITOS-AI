import unittest,sys,tempfile,sqlite3,json,hashlib
from datetime import datetime,timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import replay_nifty_row_g8_research_v1 as g
import replay_nifty_row_g7_research_v1 as g7
from market_lab import nifty_three_strike_oi_service_v1 as svc
from market_lab import nifty_oi_quadrant_v1 as q
from market_lab import nifty_oi_row_f_shadow_v1 as sh
T=datetime(2026,12,29,10,30,tzinfo=svc.IST)
DAY=T.date().isoformat()
def case(side="PE",wall="SHORT_COVERING",opposing="SHORT_BUILDUP"):
    return dict(side=side,continuation_setup="CANDLE_BREAK",wall=None,trigger_level=25361.55),dict(
        wall_crossed=None,previous_wall_strike=25350,
        previous_wall=dict(side=side,strike=25350,quadrant=wall),
        opposing_at_wall=dict(side="CE" if side=="PE" else "PE",strike=25350,quadrant=opposing))
class Test(unittest.TestCase):
    def test_context_symmetric(self):
        for side in ("CE","PE"):
            c,e=case(side)
            self.assertIsNone(g.quadrant_gate(c,"CONTEXT_DUAL",e))
            self.assertIsNone(g.quadrant_gate(c,"CONTEXT_TRIPLE",e))
            self.assertEqual(g.quadrant_gate(c,"TRIPLE",e),"no_verified_wall_crossing")
            self.assertIsNone(c["wall"])
    def test_wall_gate(self):
        for status in ("LONG_BUILDUP","SHORT_BUILDUP","LONG_UNWINDING","FLAT","UNAVAILABLE"):
            c,e=case(wall=status)
            for gate in ("CONTEXT_DUAL","CONTEXT_TRIPLE"):
                self.assertEqual(g.quadrant_gate(c,gate,e),"wall_quadrant_"+status)
    def test_opposing_gate(self):
        for status in ("LONG_BUILDUP","SHORT_COVERING","LONG_UNWINDING","FLAT","UNAVAILABLE"):
            c,e=case(opposing=status)
            self.assertIsNone(g.quadrant_gate(c,"CONTEXT_DUAL",e))
            self.assertEqual(g.quadrant_gate(c,"CONTEXT_TRIPLE",e),"opposing_quadrant_"+status)
    def test_identity_and_missing_wall(self):
        c,e=case();e["previous_wall_strike"]=None
        self.assertEqual(g.quadrant_gate(c,"CONTEXT_TRIPLE",e),"context_wall_unavailable")
        c,e=case();e["previous_wall"]["strike"]=25300
        self.assertEqual(g.quadrant_gate(c,"CONTEXT_TRIPLE",e),"wall_identity_mismatch")
        c,e=case();e["opposing_at_wall"]["strike"]=25300
        self.assertEqual(g.quadrant_gate(c,"CONTEXT_TRIPLE",e),"opposing_identity_mismatch")
        c,e=case();e["opposing_at_wall"]["side"]="PE"
        self.assertEqual(g.quadrant_gate(c,"CONTEXT_TRIPLE",e),"opposing_identity_mismatch")
        c,e=case();c["wall"]=25350
        self.assertEqual(g.quadrant_gate(c,"CONTEXT_TRIPLE",e),"unsupported_context_setup")
    def test_true_wall_requires_actual_crossing(self):
        c,e=case();c.update(continuation_setup="FARSH_TOOTA",wall=25350,trigger_level=25350)
        self.assertEqual(g.quadrant_gate(c,"CONTEXT_TRIPLE",e),"wall_identity_mismatch")
        e["wall_crossed"]=25350
        self.assertIsNone(g.quadrant_gate(c,"CONTEXT_TRIPLE",e))
    def test_shared_rules(self):
        self.assertEqual(g.DISTANCE,g7.DISTANCE)
        self.assertEqual(g.WINDOW,g7.WINDOW)
        self.assertEqual(g.ALLOWED_QUADRANTS,g7.ALLOWED_QUADRANTS)
        for v,c in g7.VARIANTS.items():self.assertEqual(g.VARIANTS[v],c)
        self.assertTrue(all(c["exit"]=="TRAIL40_20" for c in g.VARIANTS.values()))
    def run_fixture(self,cross):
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
                                           ltp=(120 if side=="PE" else 80) if after else 100,volume=1000))
                return dict(provider="upstox",underlying=svc.UNDERLYING,expiry=DAY,received_at=at.isoformat(),
                            spot=spot,catalog=cat,quotes=quotes)
            def insert(ident,at,spot,after=False):
                v=snap(at,spot,after)
                db.execute("insert into observations values(?,?,?,?)",(ident,at.isoformat(),json.dumps(v),DAY))
                return v
            original=[]
            a=insert(1,T-timedelta(minutes=3),25310 if cross else 25295)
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
            admitted=set(g.VARIANTS) if cross else {"G6_PURE_OI","G8_DUAL","G8_TRIPLE"}
            for v in g.VARIANTS:
                self.assertEqual(result["variants"][v]["trades"],int(v in admitted))
                if v in admitted:
                    self.assertEqual(result["trades"][v][0]["spot_points"],41)
                    self.assertEqual(audit["admission"][v],"ENTRY_MODELED")
            for v in ("G8_DUAL","G8_TRIPLE"):
                p=result["trades"][v][0]
                self.assertEqual(p["continuation_setup"],"FARSH_TOOTA" if cross else "CANDLE_BREAK")
                self.assertEqual(p["context_wall_strike"],25300 if cross else 25250)
                self.assertEqual(p["wall"],25300 if cross else None)
                self.assertEqual(p["opposing_evidence"]["strike"],p["context_wall_strike"])
                self.assertEqual(p["opposing_evidence"]["quadrant"],"SHORT_BUILDUP")
            if not cross:
                self.assertEqual(audit["setups"]["G7_TRIPLE"]["reason"],"no_verified_wall_crossing")
            old=g7.run_day(root,dbpath,DAY,svc,sh,q,seed)
            for v in g7.VARIANTS:
                self.assertEqual(result["variants"][v],old["variants"][v])
                self.assertEqual(result["trades"][v],old["trades"][v])
            def no_seed(*a,**kw):raise ValueError("MISSING_SEED")
            bare=g.run_day(root,dbpath,DAY,svc,sh,q,no_seed)
            self.assertEqual(bare["variants"],result["variants"])
    def test_recorded_wall_replay(self):self.run_fixture(True)
    def test_recorded_candle_replay(self):self.run_fixture(False)

if __name__=="__main__":unittest.main()
