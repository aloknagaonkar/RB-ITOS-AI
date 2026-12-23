"""Hermetic tests for diagnostic episode handling; no runtime services."""
import ast
from collections import Counter, deque
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
import unittest

HERE=Path(__file__).resolve().parent
DAY="2026-12-23"
NOW=datetime.fromisoformat(DAY+"T10:00:00+05:30")
def local(v):return datetime.fromisoformat(v) if isinstance(v,str) else v
def require(ok,msg):
    if not ok:raise ValueError(msg)
class Continuity:
    def __init__(self,day):self.stats={"last_spot_at":None}
    def observe(self,f,received):
        if f["kind"]=="SPOT":self.stats["last_spot_at"]=f["exchange_at"]
        return f.get("flags",[])
    def result(self):return self.stats
class Ledger:
    def __init__(self,*a,**kw):
        self.model=SimpleNamespace(tracker=SimpleNamespace(position=None,block_reason=None))
        self.events=[]
    def append(self,e):
        self.events.append(e)
        t=self.model.tracker
        if t.position and not t.block_reason and e["kind"] in ("DISCONNECT","RESTART"):
            t.block_reason="SPOT_STREAM_DISCONNECTED"
def load_compare(path):
    tree=ast.parse(path.read_text())
    tree.body=[n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=="Compare"]
    scope=dict(Counter=Counter,deque=deque,ReviewLedger=Ledger,local=local,require=require,
        tap=SimpleNamespace(Continuity=Continuity,validate=lambda *a:None,canonical=lambda x:x),
        os=SimpleNamespace(getuid=lambda:1),LEDGER_NAME="ledger",BOUNDARY_BLOCK_V1="block",
        BOUNDARY_DEFER_V2="defer",PRIMARY_MODELS=(("combined",True,"20/20"),),SAMPLE_POLICY="test")
    exec(compile(tree,str(path),"exec"),scope)
    return scope["Compare"](DAY,Path("/unused"),[],primary=True,boundary_policy="defer")
def candidate():return load_compare(HERE/"live_profile_validation.py")
def ledger(c):return next(iter(c.models.values()))
def fresh(c,at):
    c.connected=True;c.frame_at=at;c.spot_at=at

class Episodes(unittest.TestCase):
    def test_startup_burst(self):
        c=candidate()
        for i in range(18):
            fresh(c,NOW);c.fault(NOW+timedelta(milliseconds=i),reasons=("VALIDATOR_RECEIVER_LAG",))
        self.assertEqual((c.faults,c.fault_observations,c.suppressed_duplicate_fault_events),(1,18,17))
        self.assertEqual(c.fault_episode["phase"],"STARTUP_CATCHUP")
        self.assertFalse(c.ready(NOW))
    def test_recovery_requires_fresh_and_caught_up(self):
        c=candidate();fresh(c,NOW);c.fault(NOW)
        c.connected=True;c.frame_at=NOW
        c.finish_batch(NOW,True);self.assertIsNotNone(c.fault_episode)
        fresh(c,NOW);c.finish_batch(NOW,False);self.assertIsNotNone(c.fault_episode)
        c.finish_batch(NOW,True);self.assertIsNone(c.fault_episode)
        c.fault(NOW);self.assertEqual(c.faults,2)
        self.assertEqual(c.fault_episode["phase"],"LIVE")
    def test_active_owner_never_unblocked(self):
        c=candidate();fresh(c,NOW);c.fault(NOW)
        t=ledger(c).model.tracker;t.position={"trade_id":"A"}
        c.fault(NOW);self.assertEqual(c.faults,2)
        self.assertEqual(t.block_reason,"SPOT_STREAM_DISCONNECTED")
        fresh(c,NOW);c.finish_batch(NOW,True)
        self.assertEqual(t.block_reason,"SPOT_STREAM_DISCONNECTED")
        self.assertTrue(c.ready(NOW))
    def test_non_disconnect_retained(self):
        c=candidate();fresh(c,NOW);c.fault(NOW)
        c.fault(NOW,"RESTART");fresh(c,NOW);c.fault(NOW,"QUEUE_DROP")
        self.assertEqual([e["kind"] for e in ledger(c).events],["DISCONNECT","RESTART","QUEUE_DROP"])
    def test_frame_classification_and_duplicate_no_rearm(self):
        c=candidate()
        def row(kind,at,**kw):
            f=dict(kind=kind,pid=1,connected=True,exchange_at=at.isoformat(),
                received_at=at.isoformat(),instrument="test",spot=25000,**kw)
            return dict(frame=f,receiver_received_at=at.isoformat(),continuity_flags=f.get("flags",[]),record_hash="hash")
        c.frame(row("SPOT",NOW),NOW);self.assertTrue(c.ready(NOW))
        c.finish_batch(NOW,True)
        c.frame(row("STATUS",NOW),NOW+timedelta(seconds=6))
        self.assertFalse(c.ready(NOW+timedelta(seconds=6)))
        c.frame(row("SPOT",NOW,flags=["CONFLICTING_DUPLICATE_SPOT"]),NOW)
        self.assertIsNone(c.spot_at);self.assertEqual(c.coalesced_price_changes,1)
        self.assertEqual(c.fault_reason_counts["VALIDATOR_RECEIVER_LAG"],1)
        r=row("STATUS",NOW,flags=["X"]);r["continuity_flags"]=[]
        with self.assertRaisesRegex(ValueError,"CAPTURE_CONTINUITY_MISMATCH"):c.frame(r,NOW)
    def test_diagnostics_bounded(self):
        c=candidate()
        for i in range(40):
            fresh(c,NOW);c.fault(NOW);fresh(c,NOW);c.finish_batch(NOW,True)
        self.assertEqual(len(c.recent_fault_episodes),32)
        self.assertEqual(c.fault_episode_count,40)

if __name__=="__main__":unittest.main(verbosity=2)
