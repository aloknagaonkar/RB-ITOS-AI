import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import research_nifty_oi_wall_formation_v1 as m
import research_nifty_oi_wall_fingerprints_v1 as f
from test_research_nifty_oi_wall_fingerprints_v1 import row, DAY

def fixture():
    r=row()
    r["quadrants"]["put_at_wall"]["quadrant"]="LONG_BUILDUP"
    r["quadrants"]["call_at_wall"]["quadrant"]="SHORT_BUILDUP"
    r["flow_changes"]=[1,2,3]
    r["trace"]=[]
    for offset,clock,i in [(-9,"10:21:00",0),(-6,"10:24:05",1),(-3,"10:27:10",2),(0,"10:30:20",3),(3,"10:33:15",4)]:
        r["trace"].append(dict(offset_min=offset,observed_at=DAY+"T"+clock+"+05:30",expiry=DAY,
                                fixed_strike=100,spot=110-i,support={"strike":100},resistance={"strike":150},
                                fixed_leg=dict(call_oi=100+i*5,call_ltp=50-i,put_oi=200+i*5,put_ltp=20+i)))
    return r

class Tests(unittest.TestCase):
    def test_phase2_frozen(self):
        r=fixture(); s=m.sequence(r)
        self.assertTrue(s["complete_9m"])
        self.assertEqual(s["wall_oi_rise_2of3"],"YES")
        self.assertEqual(s["wall_quadrants"],["LONG_BUILDUP"]*3)
        self.assertEqual(s["opposite_quadrants"],["SHORT_BUILDUP"]*3)
        self.assertIn("FB_PHASE2_FROZEN",m.variants(r,s))
        self.assertIn("FB_PHASE2_PLUS_RISE_AND_FLOW",m.variants(r,s))
    def test_future_cannot_affect_signal(self):
        r=fixture(); before=m.sequence(r)
        r["trace"][-1]["fixed_leg"]["put_oi"]=9999999
        r["outcomes"]["30"]["points"]=-999
        self.assertEqual(before,m.sequence(r))
        self.assertNotIn(3,m.trace_points(r))
        self.assertIn(3,m.trace_points(r,True))
    def test_bad_identity_and_duplicate(self):
        r=fixture();r["trace"][0]["expiry"]="2026-12-31"
        r["trace"].append(dict(r["trace"][1]))
        self.assertNotIn(-9,m.trace_points(r));self.assertNotIn(-6,m.trace_points(r))
        self.assertEqual(m.sequence(r)["wall_oi_rise_2of3"],"MISSING")
    def test_late_and_misaligned_trace(self):
        r=fixture();r["trace"][3]["observed_at"]=DAY+"T10:30:59+05:30"
        r["trace"][2]["observed_at"]=DAY+"T10:30:35+05:30"
        self.assertNotIn(0,m.trace_points(r));self.assertNotIn(-3,m.trace_points(r))
        self.assertFalse(m.sequence(r)["complete_9m"])
    def test_missing_trace_does_not_filter_base(self):
        r=fixture();r["trace"]=[]
        v=m.variants(r,m.sequence(r))
        self.assertIn("FB_PHASE2_FROZEN",v)
        self.assertNotIn("FB_PHASE2_PLUS_RISE_AND_FLOW",v)
    def test_continuation_excursions_correct_direction(self):
        r=fixture();r.update(previous_close_signed_distance=10,spot_signed_distance=-5)
        r["reaction"]["close_signed_distance"]=-5
        r["outcomes"]["30"]=dict(points=-25,mfe=4,mae=30)
        a=m.summarize([(r,m.sequence(r))])["horizons"]["30"]
        self.assertEqual(a["median_favorable_excursion"],30)
        self.assertEqual(a["median_adverse_excursion"],4)
        self.assertEqual(a["success"],1)
        self.assertNotIn("FB_PHASE2_FROZEN",m.variants(r,m.sequence(r)))
    def test_fixture_full_report(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"source";dst=Path(d)/"out";src.mkdir()
            r=fixture();meta=dict(model=f.SOURCE,observation_only=True,broker_execution_enabled=False,trade_simulation=False,
                            accepted_dates=[DAY],coverage={"FARSH_contacts":1,"CHHAT_contacts":0},
                            first_contacts={k+"|all":dict(contacts=n) for k,n in (("FARSH",1),("CHHAT",0))})
            path=src/"summary.json";path.write_text(json.dumps(meta));before=path.read_bytes()
            (src/(DAY+".json")).write_text(json.dumps(dict(day=DAY,coverage=meta["coverage"],contacts=[r])))
            p=subprocess.run([sys.executable,"-I","-B",str(Path(m.__file__)),"--source",str(src),"--report",str(dst)],capture_output=True,text=True,check=True)
            self.assertIn("READ_ONLY_WALL_FORMATION_COMPLETE",p.stdout)
            self.assertEqual(path.read_bytes(),before)
            report=json.loads((dst/"summary.json").read_text())
            self.assertEqual(report["coverage"]["CLEAN_CONTACTS"],1)
            self.assertEqual(len(json.loads((dst/"farsh_bounce_candidate_sequences.json").read_text())),1)
            self.assertNotIn("TRACE_OFFSET_-15",report["coverage"])

if __name__=="__main__":unittest.main()
