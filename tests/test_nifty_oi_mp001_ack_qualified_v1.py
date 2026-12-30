"""Synthetic strict-input and comparator policy checks (no runtime imports or database)."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from nifty_oi_mp001_ack_qualified_core_v1 import features,gate,run,summarize

IST=timezone(timedelta(hours=5,minutes=30))
def cricket(changes):
    if changes and abs(changes[0])>=1_200_000:
        return {"direction":"BULLISH" if changes[0]>0 else "BEARISH","score":6}
    return None
def fixture(prices,start="09:18",retest=None):
    t0=datetime.fromisoformat("2026-12-30T"+start+":00").replace(tzinfo=IST)
    rows=[]
    for i,p in enumerate(prices):
        t=t0+timedelta(minutes=3*i)
        b=dict(open=p,high=p,low=p,close=p)
        if i==retest:b.update(open=75,high=79)
        rows.append(dict(time=t.isoformat(),available_at=(t+timedelta(seconds=40)).isoformat(),
             observation_id=i,expiry="2027-01-05",quote_spot=p,body=b,
             legs={k:dict(keys=[f"C{k}",f"P{k}"],call_oi=2_000_000+i*100_000,put_oi=2_000_000,
                          call_chg=i*500_000,put_chg=0) for k in (50,80,100,150)}))
    return rows
FAIL=[90,90,90,110,95,105,110]
SUCCESS=[90,90,90,110,95,90,65,65,60]
class Tests(unittest.TestCase):
    def test_rearm_two_attempts(self):
        rows=fixture(FAIL+SUCCESS,retest=14)
        r=run(rows,50,cricket,"V2D","PURE_OI")
        self.assertEqual(r["max_stage"],5)
        self.assertEqual(r["attempts"],2)
        self.assertEqual(r["counts"]["INVALIDATED_REARM"],1)
        self.assertEqual(next(x for x in r["excursions"] if x["stage"]==5)["attempt"],2)
    def test_cutoff(self):
        r=run(fixture(FAIL+SUCCESS,start="13:03",retest=14),50,cricket,"V2D","PURE_OI")
        self.assertLess(r["max_stage"],4)
        self.assertEqual(r["attempts"],1)
        self.assertEqual(run(fixture(FAIL+SUCCESS,start="13:00",retest=14),50,cricket,"V2D","PURE_OI")["max_stage"],5)
    def test_features(self):
        rows=fixture([90]*4)
        f=features(rows,50,cricket)
        self.assertAlmostEqual(f["pcr"],2/2.3)
        self.assertEqual(f["deltas"],[-400000]*3)
        self.assertEqual(f["signal"]["direction"],"BEARISH")
        rows[-1]["legs"][100]["keys"][0]="DIFFERENT"
        f=features(rows,50,cricket)
        self.assertIsNone(f["deltas"])
        self.assertIsNone(f["signal"])
    def test_missing_oi_not_zero(self):
        rows=fixture([90]*4);rows[-1]["legs"][80]["put_oi"]=None
        f=features(rows,50,cricket)
        self.assertIsNone(f["pcr"]);self.assertIsNone(f["deltas"])
    def test_no_pcr_or_cricket_bypass(self):
        self.assertEqual(gate({"pcr":None,"signal":None},"PURE_OI",1),[])
        self.assertEqual(len(gate({"pcr":None,"signal":None},"PCR_CRICKET",1)),2)
        self.assertEqual(gate({"pcr":.9,"signal":{"direction":"BULLISH"}},"PCR_CRICKET",1),[])
        self.assertEqual(gate({"pcr":1.15,"signal":{"direction":"BEARISH"}},"PCR_CRICKET",3),[])
        self.assertTrue(gate({"pcr":1.16,"signal":{"direction":"BEARISH"}},"PCR_CRICKET",3))
    def test_gap_ends_attempt(self):
        rows=fixture(SUCCESS,retest=7)
        del rows[5]
        r=run(rows,50,cricket,"V2D","PURE_OI")
        self.assertEqual(r["counts"]["EVIDENCE_GAP"],1)
        self.assertEqual(r["max_stage"],2)
    def test_expiry_change_ends_attempt(self):
        rows=fixture(SUCCESS,retest=7)
        for row in rows[5:]:row["expiry"]="2027-01-12"
        self.assertEqual(run(rows,50,cricket,"V2D","PURE_OI")["max_stage"],2)
    def test_excursion_excludes_after_invalidation(self):
        rows=fixture(FAIL+[40,30])
        r=run(rows,50,cricket,"V2D","PURE_OI")
        e=next(x for x in r["excursions"] if x["stage"]==2)
        self.assertEqual(e["mfe"],0);self.assertEqual(e["mae"],10);self.assertEqual(e["samples"],1)
    def test_no_unobserved_excursion(self):
        r=run(fixture(SUCCESS[:-1],retest=7),50,cricket,"V2D","PURE_OI")
        self.assertEqual(r["max_stage"],5)
        self.assertIsNone(next(x for x in r["excursions"] if x["stage"]==5)["mfe"])
        s=summarize([r])["5"];self.assertEqual(s["sessions"],1);self.assertEqual(s["priced"],0)
if __name__=="__main__":unittest.main()
