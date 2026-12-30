"""Synthetic quality research tests; no data or services."""
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_nifty_oi_mp001_ack_qualified_v1 import fixture,cricket,FAIL,SUCCESS
from nifty_oi_mp001_ack_quality_core_v1 import *
class Tests(unittest.TestCase):
    def test_net_negative(self):
        f={"deltas":[-1,-2,4]}
        self.assertTrue(strict_gate(f,"PURE_OI",3))
        self.assertFalse(strict_gate(f,"PURE_OI",1))
        self.assertFalse(strict_gate({"deltas":[-1,-2,2]},"PURE_OI",3))
        self.assertTrue(strict_gate({"deltas":[-1,-2,3]},"PURE_OI",3))
    def test_frozen_replay(self):
        rows=fixture(FAIL+SUCCESS,retest=14)
        old=frozen.run(rows,50,cricket,"V2D","PURE_OI")
        self.assertEqual(replay(rows,50,cricket,"V2D",True),old)
        self.assertEqual(replay(rows,50,cricket,"V2D"),old)
        self.assertIs(frozen.run.__globals__["gate"],frozen.gate)
    def test_positive_total_blocks_real_ack3(self):
        rows=fixture(SUCCESS,retest=7)
        for v in rows[5]["legs"].values():v["call_oi"]=2000000
        base=replay(rows,50,cricket,"V2D")
        strict=replay(rows,50,cricket,"V2D",True)
        self.assertEqual(next(e for e in base["events"] if e["stage"]==3)["time"],rows[5]["time"])
        self.assertGreater(strict["counts"]["ACK3_NET_9M_NOT_NEGATIVE"],0)
        self.assertFalse(any(e["stage"]==3 and e["event"]=="ACK" and e["time"]==rows[5]["time"] for e in strict["events"]))
    def test_flags(self):
        z=flags("BEARISH",-500000,200000)
        self.assertTrue(z["CRICKET_PE_FALL_CE_RISE"])
        self.assertTrue(z["PE_FALL_5L"]);self.assertFalse(z["PE_FALL_10L"])
        self.assertTrue(z["CE_RISE_2L"]);self.assertFalse(z["CE_RISE_5L"])
        z=flags(None,None,None);self.assertEqual([k for k,v in z.items() if v],["BASE"])
    def test_same_attempt(self):
        rows=fixture(FAIL+SUCCESS,retest=14)
        r=replay(rows,50,cricket,"V2D");a=assess(rows,50,cricket,r)
        self.assertEqual(len(a),1);self.assertEqual(a[0]["attempt"],2)
        self.assertEqual(a[0]["ack5"]["event"]["attempt"],2)
    def test_horizon_complete(self):
        rows=fixture([100]+[90]*5+[10])
        e=dict(available_at=rows[0]["available_at"],spot=100)
        h=horizon(rows,0,e,None,15)
        self.assertEqual(h,dict(status="COMPLETE",samples=5,mfe=10,mae=0,first_hit_seconds={}))
    def test_horizon_invalidation(self):
        rows=fixture([100,90,10,5])
        e=dict(available_at=rows[0]["available_at"],spot=100)
        h=horizon(rows,0,e,dict(time=rows[2]["time"],event="INVALIDATED_REARM"),15)
        self.assertEqual(h,dict(status="INVALIDATED_REARM",samples=1,mfe=10,mae=0,first_hit_seconds={}))
        self.assertEqual(horizon(rows[:2]+rows[3:],0,e,None,15)["status"],"EVIDENCE_GAP")
    def test_threshold_timing(self):
        rows=fixture([100,120,70,40,90,90])
        e=dict(available_at=rows[0]["available_at"],spot=100)
        self.assertEqual(horizon(rows,0,e,None,15)["first_hit_seconds"],
            {"adverse_20":180.0,"favorable_20":360.0,"favorable_50":540.0})
    def test_summary(self):
        rows=fixture(FAIL+SUCCESS,retest=14)
        r=replay(rows,50,cricket,"V2D");a=assess(rows,50,cricket,r)
        d=dict(day="2026-12-30",runs={"V2D":{"BASE":{"attempts":a},"NET_NEGATIVE":{"attempts":a}}})
        self.assertEqual(summarize([d],"V2D",False,"BASE")["5"]["sessions"],1)
        self.assertEqual(summarize([d],"V2D",False,"PE_FALL")["5"]["sessions"],0)
if __name__=="__main__":unittest.main()
