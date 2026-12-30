import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_nifty_oi_mp001_ack_qualified_v1 import fixture,cricket,FAIL,SUCCESS
from nifty_oi_mp001_ack_quality_core_v1 import replay,assess
from nifty_oi_mp001_fec_overlap_core_v1 import *
from datetime import timedelta

class Tests(unittest.TestCase):
    def setUp(self):
        self.rows=fixture(FAIL+SUCCESS,retest=14)
        self.r=replay(self.rows,50,cricket,"V2D");self.a=assess(self.rows,50,cricket,self.r)
        self.ack4=next(e for e in self.r["events"] if e["stage"]==4 and e["event"]=="ACK")
        self.ack5=next(e for e in self.r["events"] if e["stage"]==5 and e["event"]=="ACK")
        self.expiry=self.rows[0]["expiry"]
    def test_no_future(self):
        t=(stamp(self.ack4["available_at"])-timedelta(seconds=1)).isoformat()
        c=context(self.rows,self.r,self.a,t,self.expiry)
        self.assertLess(c["stage"],4);self.assertNotIn("4",c["acks"])
    def test_simultaneous_not_lead(self):
        c=context(self.rows,self.r,self.a,self.ack4["available_at"],self.expiry)
        self.assertEqual(c["stage"],4)
        o={"contexts":{"V2D":c}}
        self.assertFalse(selected(o,"V2D","ACK4"))
        self.assertTrue(selected(o,"V2D","ACK3"))
    def test_earlier_ack4(self):
        t=(stamp(self.ack4["available_at"])+timedelta(seconds=30)).isoformat()
        c=context(self.rows,self.r,self.a,t,self.expiry)
        self.assertEqual(c["acks"]["4"]["lead_seconds"],30)
        self.assertTrue(selected({"contexts":{"V2D":c}},"V2D","ACK4_CE_RISE"))
    def test_invalidation_resets(self):
        e=next(e for e in self.r["events"] if e["event"]=="INVALIDATED_REARM")
        self.assertEqual(context(self.rows,self.r,self.a,e["available_at"],self.expiry)["stage"],0)
    def test_stale_and_expiry(self):
        self.assertEqual(context(self.rows,self.r,self.a,self.ack5["available_at"],"OTHER")["state"],"STALE_OR_EXPIRY")
        t=(stamp(self.rows[-1]["available_at"])+timedelta(seconds=241)).isoformat()
        self.assertIsNone(context(self.rows,self.r,self.a,t,self.expiry)["stage"])
    def test_overlap_identity_and_subgroups(self):
        t=(stamp(self.ack4["available_at"])+timedelta(seconds=30)).isoformat()
        a=dict(observation_id=999,time=self.ack4["time"],recorded_at=t,expiry=self.expiry,spot=65,
               side="PE",pattern={"name":"FEC"},eligible_models=[FEC])
        entry=dict(observation_id=999,entry_time=t,entry_spot=65,entry_ltp=10,expiry=self.expiry,side="PE",strike=80,contract_key="P80",
                   exit_time=self.ack5["available_at"],exit_reason="TRAIL",spot_points=5,option_points=None,mfe=7,mae=2)
        f=dict(audit=[a],trades={FEC:[entry]},unresolved={FEC:None},coverage={"verified_pairs":10},qualified_source_observations=1400)
        q={"runs":{p:{"BASE":{"detector":self.r,"attempts":self.a}} for p in POLICIES}}
        d=day_overlap("2026-12-30",self.rows,q,f);s=summarize([d])
        self.assertEqual(s["baseline"]["closed"],1)
        self.assertIsNone(s["baseline"]["option_net"])
        self.assertEqual(s["V2D"]["ACK4"]["with_context"]["closed"],1)
        self.assertEqual(s["V2D"]["ACK5"]["without_context"]["closed"],1)
        entry["expiry"]="WRONG"
        with self.assertRaises(ValueError):day_overlap("2026-12-30",self.rows,q,f)
if __name__=="__main__":unittest.main()
