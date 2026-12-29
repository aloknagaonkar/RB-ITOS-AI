import unittest, sys, tempfile, sqlite3, json, hashlib
from datetime import datetime,timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import replay_nifty_row_g7_research_v1 as g
import replay_nifty_row_g6_research_v1 as g6
from market_lab import nifty_three_strike_oi_service_v1 as svc
from market_lab import nifty_oi_quadrant_v1 as q
from market_lab import nifty_oi_row_f_shadow_v1 as sh
T=datetime(2026,12,29,10,30,tzinfo=svc.IST)
DAY=T.date().isoformat()

def case(side="PE",wall="SHORT_COVERING",opposing="SHORT_BUILDUP"):
    c=dict(side=side,continuation_setup="FARSH_TOOTA" if side=="PE" else "CHHAT_TOOTI",wall=25300,trigger_level=25300)
    e=dict(wall_crossed=25300,previous_wall=dict(side=side,strike=25300,quadrant=wall),
           opposing_at_wall=dict(side="CE" if side=="PE" else "PE",strike=25300,quadrant=opposing))
    return c,e
class Test(unittest.TestCase):
    def test_symmetric_pass(self):
        for side in ("CE","PE"):
            c,e=case(side)
            for cfg in g.VARIANTS.values():
                self.assertIsNone(g.quadrant_gate(c,cfg["gate"],e))
    def test_no_wall_never_inferred(self):
        c,e=case();c.update(continuation_setup="CANDLE_BREAK",wall=None)
        self.assertIsNone(g.quadrant_gate(c,"NONE",e))
        for gate in ("WALL","DUAL","TRIPLE"):
            self.assertEqual(g.quadrant_gate(c,gate,e),"no_verified_wall_crossing")
    def test_wall_identity(self):
        c,e=case();e["wall_crossed"]=25250
        self.assertEqual(g.quadrant_gate(c,"DUAL",e),"wall_identity_mismatch")
        c,e=case();e["previous_wall"]["strike"]=25250
        self.assertEqual(g.quadrant_gate(c,"DUAL",e),"wall_identity_mismatch")
    def test_wall_quadrant(self):
        for status in ("LONG_BUILDUP","SHORT_BUILDUP","LONG_UNWINDING","FLAT","UNAVAILABLE"):
            c,e=case(wall=status)
            self.assertIsNone(g.quadrant_gate(c,"WALL",e))
            for gate in ("DUAL","TRIPLE"):
                self.assertEqual(g.quadrant_gate(c,gate,e),"wall_quadrant_"+status)
    def test_opposing_quadrant(self):
        for status in ("LONG_BUILDUP","SHORT_COVERING","LONG_UNWINDING","FLAT","UNAVAILABLE"):
            c,e=case(opposing=status)
            self.assertIsNone(g.quadrant_gate(c,"DUAL",e))
            self.assertEqual(g.quadrant_gate(c,"TRIPLE",e),"opposing_quadrant_"+status)
    def test_opposing_identity(self):
        c,e=case();e["opposing_at_wall"]["side"]="PE"
        self.assertEqual(g.quadrant_gate(c,"TRIPLE",e),"opposing_identity_mismatch")
        c,e=case();e["opposing_at_wall"]["strike"]=25350
        self.assertEqual(g.quadrant_gate(c,"TRIPLE",e),"opposing_identity_mismatch")
    def test_shared_rules(self):
        for name,cfg in g.VARIANTS.items():self.assertEqual(cfg["exit"],"TRAIL40_20")
        self.assertEqual(g.ALLOWED_QUADRANTS,g6.ALLOWED_QUADRANTS)
        self.assertEqual(g.DISTANCE,g6.DISTANCE)
        self.assertEqual(g.WINDOW,g6.WINDOW)
    def test_recorded_wall_replay(self):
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
            a=insert(1,T-timedelta(minutes=3),25310)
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
            self.assertEqual(audit["setups"]["G7_TRIPLE"]["selected"],"FARSH_TOOTA")
            self.assertEqual(audit["quadrants"]["PE"]["previous_wall"]["strike"],25300)
            self.assertEqual(audit["quadrants"]["PE"]["previous_wall"]["quadrant"],"SHORT_COVERING")
            self.assertEqual(audit["quadrants"]["PE"]["opposing_at_wall"]["strike"],25300)
            self.assertEqual(audit["quadrants"]["PE"]["opposing_at_wall"]["side"],"CE")
            self.assertEqual(audit["quadrants"]["PE"]["opposing_at_wall"]["quadrant"],"SHORT_BUILDUP")
            old=g6.run_day(root,dbpath,DAY,svc,sh,q,seed)
            self.assertEqual(result["variants"]["G6_PURE_OI"],old["variants"]["G6_PURE_OI"])
            for newer,older in zip(result["trades"]["G6_PURE_OI"],old["trades"]["G6_PURE_OI"]):
                self.assertEqual({k:v for k,v in newer.items() if k not in ("gate_rule","opposing_evidence")},older)
            def no_seed(*a,**kw):raise ValueError("MISSING_SEED")
            bare=g.run_day(root,dbpath,DAY,svc,sh,q,no_seed)
            self.assertEqual(bare["variants"],result["variants"])

if __name__=="__main__":unittest.main()
