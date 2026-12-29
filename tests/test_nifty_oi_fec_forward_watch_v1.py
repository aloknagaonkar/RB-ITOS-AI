import unittest,sys,tempfile,sqlite3,json,hashlib
from datetime import datetime,timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import nifty_oi_fec_forward_watch_v1 as w
from market_lab import nifty_three_strike_oi_service_v1 as svc
from market_lab import nifty_oi_quadrant_v1 as q
from market_lab import nifty_oi_row_f_shadow_v1 as sh
T=datetime(2026,12,29,9,30,tzinfo=svc.IST)
DAY=T.date().isoformat()
class Test(unittest.TestCase):
    def test_fingerprint_strict(self):
        c=dict(side="PE",continuation_setup="CANDLE_BREAK",quadrant="SHORT_COVERING",wall=None)
        ctx=dict(wall_crossed=None,previous_wall_strike=25250,
                 previous_wall=dict(strike=25250,side="PE",quadrant="SHORT_COVERING"),
                 opposing_at_wall=dict(strike=25250,side="CE",quadrant="SHORT_BUILDUP"))
        self.assertIsNone(w.fec_reason(c,ctx,100,[-10]))
        self.assertIsNone(w.fec_reason(c,ctx,-100,[-10]))
        self.assertEqual(w.fec_reason(dict(c,side="CE"),ctx,100,[-10]),"fec_bearish_only")
        self.assertEqual(w.fec_reason(c,ctx,100,[10]),"fec_flow_not_eroding")
        self.assertEqual(w.fec_reason(c,dict(ctx,wall_crossed=25250),100,[-10]),"fec_wall_already_crossed")
        self.assertEqual(w.fec_reason(dict(c,quadrant="LONG_BUILDUP"),ctx,100,[-10]),"fec_itm_short_covering_required")
        self.assertIsNotNone(w.fec_reason(c,dict(ctx,opposing_at_wall=dict(strike=25250,side="CE",quadrant="LONG_BUILDUP")),100,[-10]))
    def test_no_retroactive_admit(self):
        start=T+timedelta(seconds=10);now=start+timedelta(seconds=1)
        s=w.new_state(DAY,start,"test")
        self.assertFalse(w.admit(s,T,({"admission":{}},{}),now,start))
        w.expired(s,now,start)
        self.assertEqual(s["decisions"][T.isoformat()]["status"],"MISSED_START_OR_RESTART")
    def test_deadline_and_actual_time(self):
        start=T-timedelta(seconds=1);s=w.new_state(DAY,start,"test")
        now=T+timedelta(seconds=60)
        self.assertFalse(w.admit(s,T,({"admission":{}},{}),now,start))
        s["pending"]=dict(time=T.isoformat(),attempts=12,last_wait_reason="WAIT_VERIFIED_BODY")
        w.expired(s,now,start)
        self.assertEqual(s["decisions"][T.isoformat()]["timing"]["attempts"],12)
        self.assertEqual(s["decisions"][T.isoformat()]["status"],"DEADLINE_EXPIRED")
    def test_active_position_preserved(self):
        s=w.new_state(DAY,T,"test");s["positions"]["OIP-001"]={"old":True}
        result=({"admission":{},"quote_recorded_at":T.isoformat()}, {"OIP-001":{"new":True}})
        self.assertTrue(w.admit(s,T,result,T+timedelta(seconds=1),T))
        self.assertEqual(s["positions"]["OIP-001"],{"old":True})
        self.assertEqual(s["decisions"][T.isoformat()]["admission"]["OIP-001"],"ACTIVE_POSITION")
    def test_freshness_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            dbpath=Path(tmp)/"db"
            db=sqlite3.connect(dbpath);db.execute("create table observations(id integer,recorded_at text,snapshot text,session_date text)")
            snap=dict(provider="upstox",underlying=svc.UNDERLYING,expiry=DAY,received_at=T.isoformat())
            db.execute("insert into observations values(1,?,?,?)",(T.isoformat(),json.dumps(snap),DAY));db.commit();db.close()
            with w.connect(dbpath) as ro:
                self.assertIsNotNone(w.latest(ro,DAY,T+timedelta(seconds=4),svc,T))
                self.assertIsNone(w.latest(ro,DAY,T+timedelta(seconds=26),svc,T))
                self.assertIsNone(w.latest(ro,DAY,T+timedelta(seconds=4),svc,T+timedelta(seconds=1)))
    def test_forward_causal_replay(self):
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
            start=T-timedelta(minutes=1)
            now=T+timedelta(seconds=6)
            e=sh.Evidence(journal);e.refresh()
            # The recorded fixture contains later data; select only the causal
            # observation visible at now, as a live read would.
            with w.connect(dbpath) as ro:
                raw=ro.execute("SELECT id,recorded_at,snapshot FROM observations WHERE id=14").fetchone()
                pair=dict(id=raw[0],recorded=svc.stamp(raw[1]),received=svc.stamp(json.loads(raw[2])["received_at"]),snapshot=json.loads(raw[2]))
                result,reason=w.evaluate(ro,root,DAY,T,pair,e,svc,q)
                self.assertIsNone(reason)
                self.assertIsNotNone(result)
                state=w.new_state(DAY,start,"test")
                before=dbpath.read_bytes()
                w.consume(state,pair,now,svc,sh)
                self.assertTrue(w.admit(state,T,result,now,start))
                self.assertFalse(w.admit(state,T,result,now,start))
                self.assertEqual(set(v for v,p in state["positions"].items() if p),{"OIP-001"})
                p=state["positions"]["OIP-001"]
                self.assertEqual(p["continuation_setup"],"CANDLE_BREAK")
                self.assertIsNone(p["wall"])
                self.assertEqual(p["entry_time"],now.isoformat())
                self.assertEqual(p["context_wall_strike"],25250)
                self.assertEqual(p["entry_spot"],25290)
                raw=ro.execute("SELECT id,recorded_at,snapshot FROM observations WHERE id=15").fetchone()
                nxt=dict(id=raw[0],recorded=svc.stamp(raw[1]),received=svc.stamp(json.loads(raw[2])["received_at"]),snapshot=json.loads(raw[2]))
                w.consume(state,nxt,T+timedelta(seconds=21),svc,sh)
                self.assertEqual(state["positions"]["OIP-001"]["mfe"],41)
                # Future observation cannot be consumed at the current time.
                bad=dict(nxt,id=16,received=T+timedelta(minutes=1),recorded=T+timedelta(minutes=1))
                w.consume(state,bad,T+timedelta(seconds=22),svc,sh)
                self.assertEqual(state["last_observation_id"],15)
                self.assertEqual(dbpath.read_bytes(),before)
                # Sampled retracement after 41 favorable points closes TRAIL40_20.
                later=T+timedelta(seconds=25)
                snap2=dict(nxt["snapshot"],spot=25272,received_at=later.isoformat())
                w.consume(state,dict(id=16,received=later,recorded=later,snapshot=snap2),later,svc,sh)
                self.assertIsNone(state["positions"]["OIP-001"])
                self.assertEqual(state["trades"]["OIP-001"][0]["exit_reason"],"TRAIL")
                self.assertEqual(state["trades"]["OIP-001"][0]["spot_points"],18)
                self.assertEqual(dbpath.read_bytes(),before)
                with self.assertRaises(sqlite3.OperationalError):ro.execute("DELETE FROM observations")
            save=root/"state.json";w.save(save,state,now,sh)
            self.assertEqual(json.loads(save.read_text())["positions"]["OIP-001"],state["positions"]["OIP-001"])

if __name__=="__main__":unittest.main()
