import sys,unittest,tempfile,json,threading
from pathlib import Path
from datetime import datetime,timedelta
from urllib.request import urlopen
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from nifty_oi_mrpe_forward_v1 import *
from test_nifty_oi_mp001_ack_qualified_v1 import fixture,cricket,FAIL,SUCCESS

class Tests(unittest.TestCase):
    def setUp(self):
        self.t=datetime(2026,12,30,10,0,tzinfo=IST)
        self.s=state_new("2026-12-30","hash",self.t)
    def test_frozen_rearm(self):
        rows=fixture(FAIL+SUCCESS,retest=14)
        run=detector.run(rows,50,cricket,"V2D","PURE_OI")
        self.assertEqual(run["max_stage"],5)
        p=projection(run,True)
        self.assertEqual(p["stage"],5)
        self.assertEqual(p["attempts"][0]["status"],"INVALIDATED")
        self.assertEqual(p["attempts"][0]["invalidation"]["event"],"INVALIDATED_REARM")
        self.assertEqual(len([x for x in p["attempts"][1]["steps"] if x["evidence"]]),5)
        self.assertFalse(projection(run,False)["active"])
    def test_expiry_and_restart_stale(self):
        r=fixture(SUCCESS,retest=7);run=detector.run(r,50,cricket,"V2D","PURE_OI")
        n=stamp(r[-1]["available_at"]);s=self.s
        s.update(rows=r,events=run["events"],attempts=run["attempts"],updated_at=n.isoformat(),last_quote_received_at=n.isoformat(),last_quote_expiry=r[-1]["expiry"],status="OBSERVING")
        self.assertTrue(view(s,n)["patterns"][0]["active"])
        self.assertFalse(view(s,n+timedelta(seconds=16))["patterns"][0]["active"])
        s["last_quote_expiry"]="2027-01-12"
        self.assertFalse(view(s,n)["fresh"])
        s["last_quote_expiry"]=r[-1]["expiry"];s["gaps"]=[dict(at=(n+timedelta(seconds=1)).isoformat(),reason="PROCESS_RESTART")]
        self.assertFalse(view(s,n+timedelta(seconds=1))["fresh"])
    def test_baseline_priority_independent(self):
        b=dict(entry_spot=100,entry_ltp=15,entry_route="BASE")
        a=dict(entry_spot=101,entry_ltp=14,entry_route="ASSISTED")
        self.assertEqual(choose(b,a)["entry_spot"],100)
        self.assertEqual(choose(None,a)["entry_route"],"ASSISTED")
        pair=dict(received=self.t,recorded=self.t)
        self.assertEqual(admit(self.s,{BASE:b,UNION:choose(b,a)},self.t,self.t,self.t,pair),{BASE:"ENTRY_MODELED",UNION:"ENTRY_MODELED"})
        self.assertIsNot(self.s["positions"][BASE],self.s["positions"][UNION])
        self.assertEqual(admit(self.s,{UNION:a},self.t,self.t,self.t,pair)[UNION],"ACTIVE_POSITION")
    def test_no_old_or_late_entry(self):
        p=dict(entry_spot=100,entry_ltp=15)
        pair=dict(received=self.t,recorded=self.t)
        self.assertEqual(admit(self.s,{UNION:p},self.t,self.t+timedelta(seconds=60),self.t,pair),{})
        self.assertEqual(admit(self.s,{UNION:p},self.t,self.t+timedelta(seconds=1),self.t+timedelta(seconds=1),pair),{})
        self.assertEqual(admit(self.s,{UNION:p},self.t,self.t+timedelta(seconds=26),self.t,pair),{})
    def test_json_round_trip_and_restore(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"s.json";self.s["rows"]=fixture([90,91]);atomic(p,self.s)
            s=restore(p,self.s["session"],"hash",self.t)
            self.assertEqual(s["restarts"],1)
            self.assertEqual(decode_rows(s["rows"]),self.s["rows"])
            with self.assertRaises(ValueError):restore(p,self.s["session"],"different",self.t)
    def test_contract_duplicate(self):
        with self.assertRaises(ValueError):legs({"catalog":[dict(strike=100,side="PE",key="x"),dict(strike=100,side="PE",key="y")]},{100:{}})
    def test_handler_read_only_stale(self):
        shared={"state":view(self.s,self.t)}
        with ThreadingHTTPServer(("127.0.0.1",0),handler(shared,threading.Lock(),b"<html>demo</html>")) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                root="http://127.0.0.1:"+str(server.server_port)
                with urlopen(root+"/api/mrpe/status") as r:
                    v=json.load(r);self.assertFalse(v["broker_execution_enabled"]);self.assertFalse(v["fresh"])
                    self.assertEqual(r.headers["Cache-Control"],"no-store")
                with urlopen(root+"/compact") as r:self.assertEqual(r.read(),b"<html>demo</html>")
            finally:server.shutdown()
    def test_same_boundary_ack3_not_advance(self):
        r=fixture(SUCCESS,retest=7)
        run=detector.run(r,50,cricket,"V2D","PURE_OI")
        e=next(e for e in run["events"] if e["stage"]==3)
        c=context(r,run,assess(r,50,cricket,run),e["available_at"],r[0]["expiry"])
        self.assertEqual(early_gate("A",c,95,{"open":99,"close":95},{"low":100},[-1],100,True,{"direction":"BEARISH"},None)[1],"MP_STAGE_NOT_PRIOR")
if __name__=="__main__":unittest.main()
