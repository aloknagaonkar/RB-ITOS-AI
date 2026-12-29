import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend"))
from market_lab.nifty_row_g8_forward_ui_v1 import view, MODEL, IDENTITY, VARIANTS, IST

class ViewTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.now=datetime(2026,12,29,11,0,tzinfo=IST)
        self.day=self.now.date().isoformat()
        self.path=self.root/"data/live-observation/nifty-row-g8-forward-v1"/f"session_{self.day}.json"
        self.path.parent.mkdir(parents=True)
        self.state=dict(model=MODEL,identity=IDENTITY,session=self.day,observation_only=True,broker_execution_enabled=False,
            recorded_live=True,full_session_verified=False,updated_at=self.now.isoformat(),status="OBSERVING",
            positions={k:None for k in VARIANTS},trades={k:[] for k in VARIANTS},summary={k:dict(trades=0) for k in VARIANTS},
            decisions={},gaps=[])
    def save(self): self.path.write_text(json.dumps(self.state))
    def test_valid_and_nonmutation(self):
        self.save(); before=self.path.read_bytes()
        r=view(self.root,now=self.now)
        self.assertTrue(r["available"]);self.assertFalse(r["stale"])
        self.assertEqual(set(r["positions"]),set(VARIANTS))
        self.assertEqual(before,self.path.read_bytes())
    def test_missing(self):
        self.assertEqual(view(self.root,now=self.now)["status"],"SESSION_NOT_RECORDED")
        self.assertFalse(self.path.exists())
    def test_safety(self):
        for k,v in (("identity","wrong"),("broker_execution_enabled",True),("recorded_live",False),("full_session_verified",True),("session","2026-12-28")):
            old=self.state[k];self.state[k]=v;self.save()
            self.assertFalse(view(self.root,now=self.now)["available"]);self.state[k]=old
    def test_invalid_dates(self):
        for invalid in ("../../etc/passwd","2026-12-30","2026-02-31"):
            with self.assertRaises(ValueError):view(self.root,invalid,now=self.now)
    def test_stale_and_midnight(self):
        self.save()
        self.assertTrue(view(self.root,now=self.now+timedelta(seconds=46))["stale"])
        self.assertFalse(view(self.root,now=self.now+timedelta(days=1))["available"])
        self.assertTrue(view(self.root,self.day,now=self.now+timedelta(days=1))["historical"])
    def test_audit_preserved(self):
        k=self.now.isoformat();self.state["decisions"][k]=dict(time=k,status="DEADLINE_EXPIRED",timing={"attempts":14})
        self.save()
        self.assertEqual(view(self.root,now=self.now)["decisions"],self.state["decisions"])
    def test_bad_json_and_symlink(self):
        self.path.write_text("{")
        self.assertFalse(view(self.root,now=self.now)["available"])
        self.path.unlink();self.path.symlink_to("/etc/passwd")
        self.assertFalse(view(self.root,now=self.now)["available"])

if __name__=="__main__": unittest.main()
