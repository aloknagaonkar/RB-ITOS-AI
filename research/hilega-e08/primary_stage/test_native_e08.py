import unittest
from datetime import datetime,timezone,timedelta
from market_lab.hilega_e08_spot_trailing_v1 import Config,Store,REASON
from market_lab.hilega_e08_native_observation_v1 import NativeObserver,replay_engine,VERSION,POLICY
T=datetime(2026,12,15,4,tzinfo=timezone.utc)
class NativeTests(unittest.TestCase):
 def setUp(self):self.s=Store(":memory:");self.a=NativeObserver(self.s,Config(True,"C"))
 def tearDown(self):self.s.close()
 def test_advisory_and_no_actual_fill(self):
  pid=self.a.position("CE",T,1000,T)
  self.a.spot(pid,1040,T+timedelta(seconds=1),T+timedelta(seconds=1))
  x=self.a.spot(pid,1020,T+timedelta(seconds=2),T+timedelta(seconds=2))
  self.assertEqual(x["intent"]["reason"],REASON)
  d=self.a.view(pid);self.assertTrue(d["observation_only"]);self.assertIsNone(d["actual_exit_timestamp"])
 def test_reconstructed_ignored(self):
  self.assertEqual(self.a.audit(dict(stage="DIRECTIONAL_DECISION",status="PROCESSED",payload=dict(strategy_version=VERSION,policy_id=POLICY,reconstructed=True)),T),[])
 def test_late_entry_rejected(self):
  with self.assertRaises(ValueError):self.a.position("CE",T,1000,T+timedelta(seconds=6))
 def test_native_legacy_closure(self):
  pid=self.a.position("CE",T,1000,T)
  a=T+timedelta(minutes=3);name="STRUCTURAL_EXIT_RSI_CROSS_BELOW_WMA21"
  row=dict(stage="DIRECTIONAL_DECISION",status="PROCESSED",payload=dict(strategy_version=VERSION,policy_id=POLICY,decision_timestamp=a.isoformat(),accepted_events=[name],event_details=[dict(event_type=name,event_time=a.isoformat(),entry_time=T.isoformat(),exit_reason="RSI")]))
  self.a.audit(row,a);self.assertEqual(self.s.get(pid)["phase"],"CLOSED")
 def test_chronological_opportunity(self):
  class Engine:
   def __init__(self):self.active=None;self.trades=[];self.i=0
   def advance(self,b,m):
    self.i+=1;at=datetime.fromisoformat(b["start"])+timedelta(minutes=3);events=[]
    if self.i<3 and self.active is None:
     self.active=dict(trade_id=str(self.i),side="CE",entry_time=at.isoformat(),entry_price=1000)
     events=[dict(event="ENTRY")]
    elif self.i==3 and self.active:
     self.trades.append(dict(self.active,exit_reasons=["LEGACY"]));self.active=None;events=[dict(event="EXIT")]
    return {"events":events}
   def result(self):return {"trades":self.trades}
  bars=[dict(start=(T+timedelta(minutes=i*3)).isoformat()) for i in range(3)]
  obs=[dict(spot=p,exchange_at=(T+timedelta(minutes=3,seconds=i)).isoformat(),received_at=(T+timedelta(minutes=3,seconds=i)).isoformat()) for i,p in enumerate([1040,1020,1018],1)]
  a=replay_engine(Engine(),bars,[],obs,Config());c=replay_engine(Engine(),bars,[],obs)
  self.assertEqual(len(a["trades"]),1);self.assertEqual(len(c["trades"]),2);self.assertEqual(c["trades"][0]["points"],18)
if __name__=="__main__":unittest.main()

class HookTests(unittest.TestCase):
 def test_gap_and_restart_fail_closed(self):
  from market_lab.hilega_e08_publisher_adapter_v1 import PublisherE08
  import tempfile
  with tempfile.TemporaryDirectory() as td:
   p=PublisherE08(td);pid=p.observer.position("CE",T,1000,T)
   def tick(x,i):
    t=T+timedelta(seconds=i);p.tick({"ltpc":{"ltp":x,"ltt":int(t.timestamp()*1000)}},t)
   tick(1040,1);self.assertEqual(p.store.get(pid)["trail"],"1020")
   tick(1000,8);self.assertEqual(p.store.get(pid)["continuity_block"],"SPOT_OBSERVATION_GAP");self.assertIsNone(p.store.get(pid)["intent"])
   p.close();p=PublisherE08(td);self.assertEqual(p.store.get(pid)["continuity_block"],"RESTART_GAP_NOT_RECONCILED");p.close()


class DelayedCaptureTests(unittest.TestCase):
 def test_late_signal_uses_fresh_tick_and_preserves_native_identity(self):
  from market_lab.hilega_e08_publisher_adapter_v1 import PublisherE08
  import tempfile
  with tempfile.TemporaryDirectory() as td:
   p=PublisherE08(td)
   name="ENTRY_PATH1_ROUTE_A_CROSS_RSI50_ABOVE_WMA21"
   row=dict(stage="DIRECTIONAL_DECISION",status="PROCESSED",payload=dict(strategy_version=VERSION,policy_id=POLICY,decision_timestamp=T.isoformat(),accepted_events=[name],event_details=[dict(event_type=name,event_time=T.isoformat(),entry_time=T.isoformat(),entry_price=1000)]))
   seen=T+timedelta(seconds=30);pid=p.observer.key("CE",T)
   self.assertEqual(p.audit(row,seen)[0]["event"],"ENTRY_QUEUED")
   def tick(x,i,delay=0):
    t=T+timedelta(seconds=i);p.tick({"ltpc":{"ltp":x,"ltt":int(t.timestamp()*1000)}},t+timedelta(seconds=delay))
   tick(1010,29,1);self.assertIsNone(p.store.get(pid))
   tick(1010,31);s=p.store.get(pid)
   self.assertEqual(s["entry_spot"],"1010");self.assertEqual(s["native_signal_spot"],"1000")
   self.assertEqual(s["entry_delay_seconds"],31);self.assertFalse(s["pre_reference_excursion_known"])
   tick(1050,32);self.assertEqual(p.store.get(pid)["trail"],"1030")
   tick(1030,33);self.assertEqual(p.store.get(pid)["intent"]["reason"],REASON)
   p.audit(row,seen+timedelta(seconds=4));self.assertEqual(len(p.active()),1)
   p.close()
 def test_pending_cancelled_and_old_signal_rejected(self):
  from market_lab.hilega_e08_publisher_adapter_v1 import PublisherE08
  import tempfile
  with tempfile.TemporaryDirectory() as td:
   p=PublisherE08(td);pid=p.observer.key("PE",T)
   self.assertEqual(p.queue_entry("PE",T,1000,T+timedelta(seconds=91))["event"],"ENTRY_REJECTED")
   p.queue_entry("PE",T,1000,T+timedelta(seconds=30));p.cancel_entry(pid)
   self.assertFalse(p.pending);self.assertIsNone(p.store.get(pid));p.close()
