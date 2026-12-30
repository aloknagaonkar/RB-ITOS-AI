"""Forensic pipeline tests: prefix-only features, identity and frozen ACK attribution."""
import sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_nifty_oi_mp001_ack_qualified_v1 import fixture,cricket,FAIL,SUCCESS
from nifty_oi_mp001_ack_qualified_core_v1 import run
from nifty_oi_mp001_ack_forensics_core_v1 import cohort,contiguous,delta_wall,matched_pcr_delta,event_features,extract,aggregate

class Tests(unittest.TestCase):
    def test_groups(self):
        self.assertEqual([cohort(x) for x in (None,0,49.99,50,99.99,100,250)],
          ["UNPRICED","WEAK_BELOW_50","WEAK_BELOW_50","MODERATE_50_99","MODERATE_50_99","STRONG_100_PLUS","STRONG_100_PLUS"])
    def test_no_future_input(self):
        rows=fixture(FAIL+SUCCESS,retest=14)
        a=event_features(rows,14,50,cricket,80,100)
        rows[15]["quote_spot"]=1;rows[15]["legs"][100]["put_oi"]=99999999
        self.assertEqual(a,event_features(rows,14,50,cricket,80,100))
    def test_identity_and_gap(self):
        rows=fixture([90]*4)
        for r in rows:
            for v in r["legs"].values():v.update(call_ltp=20,put_ltp=30)
        self.assertEqual(delta_wall(rows,100,"call",3)["oi"],300000)
        rows[1]["legs"][100]["keys"][0]="changed"
        self.assertIsNone(delta_wall(rows,100,"call",3)["oi"])
        self.assertIsNone(matched_pcr_delta(rows,3))
        del rows[2]
        self.assertEqual(len(contiguous(rows,2,4)),1)
    def test_missing_premium_never_classified(self):
        rows=fixture([90]*4)
        self.assertEqual(delta_wall(rows,100,"call",3)["quadrant"],"UNAVAILABLE")
    def test_first_ack5_and_rearm_attempt(self):
        rows=fixture(FAIL+SUCCESS,retest=14)
        r=run(rows,50,cricket,"V2D","PURE_OI")
        f=extract(rows,50,cricket,r)
        self.assertEqual(f["setup"]["attempt"],2)
        self.assertEqual(f["setup"]["ack1_to_ack5_minutes"],12)
        self.assertEqual(f["outcome"]["mfe"],5)
        self.assertEqual(f["cohort"],"WEAK_BELOW_50")
        self.assertEqual(aggregate([f])["setup"]["attempt"]["median"],2)
        self.assertEqual(aggregate([])["n"],0)
    def test_event_mismatch_fails_closed(self):
        rows=fixture(SUCCESS,retest=7);r=run(rows,50,cricket,"V2D","PURE_OI")
        r["events"][0]["spot"]+=1
        with self.assertRaisesRegex(ValueError,"EVENT_EVIDENCE_MISMATCH"):extract(rows,50,cricket,r)

if __name__=="__main__":unittest.main()
