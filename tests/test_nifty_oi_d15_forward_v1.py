import sys,unittest,tempfile,json
from pathlib import Path
from datetime import datetime,timedelta
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend/market_lab"))
import nifty_oi_d15_forward_v1 as w
import nifty_oi_d15_ui_v1 as ui
T=datetime(2026,12,31,9,30,tzinfo=w.IST)
def shnew(day):return dict(session=day,positions={"E":None,"F":None},trades=[],decisions=[])
SH=SimpleNamespace(new=shnew)
class Tests(unittest.TestCase):
 def test_threshold_and_two(self):
    s=w.new("2026-12-31","x",SH,T);b=w.tracker(s,25300)
    self.assertFalse(b.update(T,"x",25415))
    self.assertFalse(b.update(T+w.STEP,"x",25416))
    self.assertTrue(b.update(T+2*w.STEP,"x",25422));self.assertEqual(b.base,25400)
 def test_restart_resets_pending_preserves_base(self):
    s=w.new("2026-12-31","x",SH,T);b=w.tracker(s,25300);b.update(T,"x",25270);s["basket"]=w.encode(b)
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)/"state.json";w.persist(p,s);r=w.recover(p,s["session"],"x",SH,T+w.STEP)
        self.assertEqual(r["basket"]["base"],25300);self.assertEqual(r["basket"]["pending"],0)
        self.assertFalse(w.tracker(r,25300).update(T+w.STEP,"x",25270))
 def test_fresh_bounds(self):
    p=dict(received=T,recorded=T+timedelta(seconds=1));self.assertFalse(w.fresh(p,T))
    self.assertTrue(w.fresh(p,T+timedelta(seconds=25)));self.assertFalse(w.fresh(p,T+timedelta(seconds=26)))
 def test_commit_no_late_duplicate_or_retroactive(self):
    s=w.new("2026-12-31","x",SH,T)
    p=dict(received=T,recorded=T)
    self.assertFalse(w.commit(s,None,T,p,T+w.WINDOW,T,None,None))
    self.assertFalse(w.commit(s,None,T,p,T,T+w.STEP,None,None))
    s["decisions"][T.isoformat()]={}
    self.assertFalse(w.commit(s,None,T,p,T,T,None,None))
 def test_projection_stale_replay_and_unsafe(self):
    s=w.new("2026-12-31","x",SH,T);s.update(status="OBSERVING",last_quote_received_at=T.isoformat())
    s["decisions"][T.isoformat()]=dict(time=T.isoformat(),status="EVALUATED")
    with tempfile.TemporaryDirectory() as d:
        root=Path(d);path=root/"session_2026-12-31.json";w.persist(path,s)
        self.assertTrue(ui.view(root=root,now=T)["fresh"]);self.assertFalse(ui.view("2026-12-31",root=root,now=T)["fresh"])
        self.assertFalse(ui.view(root=root,now=T+timedelta(seconds=30))["fresh"])
        s["broker_execution_enabled"]=True;w.persist(path,s);self.assertFalse(ui.view(root=root,now=T)["available"])
if __name__=="__main__":unittest.main()
