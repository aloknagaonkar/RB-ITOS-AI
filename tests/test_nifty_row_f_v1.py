import unittest, json, tempfile, sqlite3, hashlib
from pathlib import Path
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
from market_lab import nifty_oi_quadrant_v1 as q
from market_lab import nifty_oi_row_f_shadow_v1 as sh

T=datetime(2026,12,23,10,0,tzinfo=ZoneInfo("Asia/Kolkata"))
def snap(t,p,o,expiry="2026-12-29"):
    return dict(provider="upstox",underlying="NSE_INDEX|Nifty 50",expiry=expiry,received_at=t.isoformat(),
        spot=25360,catalog=[dict(key="C",strike=25300,side="CE"),dict(key="P",strike=25350,side="PE")],
        quotes=[dict(key="C",ltp=p,oi=o),dict(key="P",ltp=100,oi=2000000)])
def records(p=101,o=900):
    return [(13-i,snap(T-timedelta(seconds=i*15),p if i<12 else 100,o if i<12 else 1000)) for i in range(13)]
def row():
    return dict(observation_id=13,observed_at=T.isoformat(),expiry="2026-12-29",time=T.isoformat(),spot=25360,
      signal=dict(direction="BULLISH",score=6),support=[dict(strike=25350,distance=10)],resistance=[],pcr=1,
      recommendations={"ITM":dict(action="BUY CALL (CE)",reason="Farsh Bounce: test",side="CE",strike=25300,ltp=101,stop=25330,target=25400)})
class Test(unittest.TestCase):
    def test_quadrants(self):
        for p,o,name in [(101,1100,"LONG_BUILDUP"),(99,1100,"SHORT_BUILDUP"),(101,900,"SHORT_COVERING"),(99,900,"LONG_UNWINDING"),(100,900,"FLAT")]:
            self.assertEqual(q.compare(records(p,o),row(),25300,"CE",T)["quadrant"],name)
    def test_guards(self):
        self.assertEqual(q.compare(records()[:12],row(),25300,"CE",T)["quadrant"],"UNAVAILABLE")
        self.assertEqual(q.compare(records(),row(),25300,"CE",T+timedelta(seconds=121))["reason"],"STALE")
        r=records();r[-1][1]["expiry"]="2026-12-30"
        self.assertEqual(q.compare(r,row(),25300,"CE",T)["reason"],"EXPIRY_OR_SOURCE_MISMATCH")
        r=records();r[-1][1]["quotes"][0]["oi"]=None
        self.assertEqual(q.compare(r,row(),25300,"CE",T)["quadrant"],"UNAVAILABLE")
        self.assertEqual(q.compare(records(),row(),25300,"CE",T-timedelta(seconds=1))["quadrant"],"UNAVAILABLE")
    def test_query(self):
        c=sqlite3.connect(":memory:")
        c.execute("create table observations(id integer primary key, session_date text,snapshot text)")
        c.execute("create index ix_observations_session_date_id on observations(session_date,id)")
        for i,s in records():c.execute("insert into observations values(?,?,?)",(i,T.date().isoformat(),json.dumps(s)))
        c.execute("insert into observations values(?,?,?)",(14,T.date().isoformat(),json.dumps(snap(T+timedelta(seconds=1),99,200))))
        self.assertEqual(q.records(c.execute,row(),T),records())
    def test_independent_model(self):
        state=sh.new(T.date().isoformat());r=row()
        body=dict(open=25350,close=25360)
        ev=q.evidence(records(101,1100),r,T)
        sh.enter(state,r,body,ev,T,13)
        self.assertIsNotNone(state["positions"]["E"])
        self.assertIsNone(state["positions"]["F"])
        r["time"]=(T+timedelta(minutes=3)).isoformat()
        sh.enter(state,r,body,q.evidence(records(),row(),T),T+timedelta(minutes=3),14)
        self.assertIsNotNone(state["positions"]["F"])
        before=len(state["decisions"])
        sh.enter(state,r,body,ev,T+timedelta(minutes=3),14)
        self.assertEqual(len(state["decisions"]),before)
        tick=snap(T+timedelta(minutes=4),120,800);tick["spot"]=25401
        sh.consume(state,15,T+timedelta(minutes=4),tick)
        self.assertEqual(len(state["trades"]),2)
        self.assertEqual(state["positions"],{"E":None,"F":None})
    def test_no_body(self):
        self.assertFalse(sh.eligible(row(),None))
        self.assertFalse(sh.eligible(row(),dict(open=25400,close=25300)))
    def test_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"e.jsonl"
            bars=[dict(timestamp=(T-timedelta(minutes=i)).isoformat(),open=100,high=103,low=99,close=102) for i in (3,2,1)]
            r=dict(model="HILEGA_MARKET_EVIDENCE_V1",sequence=1,previous_hash="0"*64,
                   kind="underlying",status="OK",acquired_utc=T.isoformat(),args={"now":T.isoformat()},response=bars)
            r["record_hash"]=hashlib.sha256(sh.canonical(r)).hexdigest()
            p.write_bytes(sh.canonical(r)+b"\n")
            reader=sh.Evidence(p);reader.refresh()
            self.assertEqual(reader.body(T,T)["close"],102)
            self.assertIsNone(reader.body(T,T-timedelta(seconds=1)))
            with p.open("ab") as f:f.write(b'{"bad":true}\n')
            reader.refresh()
            self.assertIsNone(reader.body(T,T))
    def test_rollover_state(self):
        with tempfile.TemporaryDirectory() as d:
            a=sh.new(T.date().isoformat())
            sh.atomic(Path(d)/f"row_f_shadow_{a['session']}.json",a)
            self.assertEqual(sh.read_state(a["session"],d),a)
            self.assertIsNone(sh.read_state("2026-12-24",d))
if __name__=="__main__":unittest.main()
