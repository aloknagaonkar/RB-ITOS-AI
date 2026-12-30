from datetime import datetime,timedelta
import json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"/"market_lab"))
from nifty_oi_mrpe_headless_v1 import Projection
from nifty_oi_mrpe_ui_v1 import view,IST,MODEL
class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.now=datetime(2026,12,30,10,0,tzinfo=IST)
        self.s=dict(model=MODEL,session="2026-12-30",status="OBSERVING",observation_only=True,broker_execution_enabled=False,
            updated_at=self.now.isoformat(),last_quote_received_at=self.now.isoformat(),fresh=True,regime="BEARISH_PATTERN_ACTIVE",
            patterns=[dict(id="MP-001",stage=3,active=True,state="ACTIVE")],positions={},trades={})
    def tearDown(self):self.tmp.cleanup()
    def write(self):Projection(self.root)["state"]=self.s
    def test_missing_projection(self):self.assertFalse(view(root=self.root,now=self.now)["available"])
    def test_live_projection(self):
        self.write();r=view(root=self.root,now=self.now)
        self.assertTrue(r["fresh"]);self.assertEqual(r["patterns"][0]["stage"],3)
    def test_stale_worker(self):
        self.write();r=view(root=self.root,now=self.now+timedelta(seconds=16))
        self.assertFalse(r["fresh"]);self.assertFalse(r["patterns"][0]["active"]);self.assertEqual(r["status"],"WORKER_STALE")
    def test_quote_stale(self):
        self.s["last_quote_received_at"]=(self.now-timedelta(seconds=26)).isoformat();self.write()
        self.assertFalse(view(root=self.root,now=self.now)["fresh"])
    def test_replay_not_live(self):
        self.write();r=view(self.s["session"],root=self.root,now=self.now)
        self.assertTrue(r["historical"]);self.assertFalse(r["fresh"]);self.assertFalse(r["patterns"][0]["active"])
    def test_reject_unsafe(self):
        self.s["broker_execution_enabled"]=True
        with self.assertRaises(ValueError):self.write()
        (self.root/"status_2026-12-30.json").write_text(json.dumps(self.s))
        self.assertFalse(view(root=self.root,now=self.now)["available"])
    def test_invalid_date(self):
        with self.assertRaises(ValueError):view("../",root=self.root,now=self.now)
    def test_wrong_session(self):
        self.s["session"]="2026-12-29"
        with self.assertRaises(ValueError):self.write()
if __name__=="__main__":unittest.main()
