import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import research_nifty_oi_wall_fingerprints_v1 as f

DAY="2026-12-14"
def row(kind="FARSH", close=5, spot=5, previous=10, points=25):
    direction=1 if kind=="FARSH" else -1
    leg=lambda c,p:dict(call_oi=c,put_oi=p,call_ltp=10,put_ltp=10)
    return dict(time=DAY+"T10:30:00+05:30",kind=kind,wall_strike=100,spot=100+direction*spot,
        expiry=DAY,episode_first=True,previous_close_signed_distance=previous,spot_signed_distance=spot,
        reaction=dict(close_signed_distance=close,color="GREEN"),
        quote_received_at=DAY+"T10:30:40+05:30",quadrants={k:{"quadrant":"SHORT_COVERING"} for k in ("put_at_wall","call_at_wall","candidate_itm")},
        trace=[dict(offset_min=o,fixed_strike=100,expiry=DAY,observed_at=DAY+"T"+t+"+05:30",fixed_leg=leg(100+i,200-i))
               for o,t,i in [(-9,"10:21:00",0),(-3,"10:27:00",10),(0,"10:30:30",30),(3,"10:33:00",1000)]],
        flow_changes=[5],net_oi=-10,signal={"direction":"BULLISH"},pcr=1.0,wall_shift=0,
        outcomes={str(h):dict(points=points,mfe=max(0,points),mae=max(0,-points)) for h in f.HORIZONS})

class Tests(unittest.TestCase):
    def test_labels_mirror(self):
        for kind in ("FARSH","CHHAT"):
            self.assertEqual(f.outcome(row(kind),30),"REVERSAL_FOLLOWTHROUGH")
            self.assertEqual(f.outcome(row(kind,points=-25),30),"HOLD_FAILED_BREAK")
            self.assertEqual(f.outcome(row(kind,close=-5,spot=-5,points=-25),30),"BREAK_FOLLOWTHROUGH")
            self.assertEqual(f.outcome(row(kind,close=-5,spot=-5,points=25),30),"FALSE_BREAK_RECLAIM")
    def test_exclude_already_crossed_disagreement(self):
        self.assertEqual(f.setup(row(previous=-5)),"ALREADY_AT_OR_BEYOND")
        self.assertEqual(f.setup(row(close=-5,spot=5)),"DISAGREEMENT_OR_AT_WALL")
        self.assertEqual(f.setup(row(previous=None)),"MISSING_CONTEXT")
    def test_endpoint_not_wall_cross_alone(self):
        self.assertEqual(f.outcome(row(close=-5,spot=-50,points=25),30),"OTHER")
        self.assertEqual(f.outcome(row(points=5),30),"OTHER")
    def test_fixed_strike_and_no_future(self):
        r=row();self.assertEqual(f.fixed_changes(r,-9)["put_oi"],-30)
        with self.assertRaises(ValueError):f.fixed_changes(r,3)
        r["trace"][0]["expiry"]="different"
        self.assertIsNone(f.fixed_changes(r,-9)["put_oi"])
    def test_no_wrong_itm(self):
        r=row(close=-5,spot=-5)
        self.assertTrue(all("reversal_itm" not in k for k in f.groups([r])))
    def test_missing_and_split(self):
        r=row();r["outcomes"]["30"]=None
        self.assertEqual(f.metrics([r],30)["missing"],1)
        self.assertEqual(f.cohort("2026-12-29"),"KNOWN_EXAMPLES")
        self.assertEqual(f.cohort("2026-11-30"),"DEVELOPMENT")
        self.assertEqual(f.cohort(DAY),"LATER_RETROSPECTIVE")
    def test_full_report(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"source";dst=Path(d)/"out";src.mkdir()
            rows=[row(),row("CHHAT",close=-5,spot=-5,points=-25)]
            meta=dict(model=f.SOURCE,observation_only=True,broker_execution_enabled=False,trade_simulation=False,
                      accepted_dates=[DAY],coverage={"FARSH_contacts":1,"CHHAT_contacts":1},
                      first_contacts={k+"|all":dict(contacts=1) for k in ("FARSH","CHHAT")})
            path=src/"summary.json";path.write_text(json.dumps(meta)); before=path.read_bytes()
            (src/(DAY+".json")).write_text(json.dumps(dict(day=DAY,coverage=meta["coverage"],contacts=rows)))
            p=subprocess.run([sys.executable,str(Path(f.__file__)),"--source",str(src),"--report",str(dst)],capture_output=True,text=True,check=True)
            self.assertIn("READ_ONLY_WALL_FINGERPRINT_COMPLETE",p.stdout)
            self.assertEqual(path.read_bytes(),before)
            out=json.loads((dst/"summary.json").read_text())
            self.assertEqual(out["groups"]["FARSH|HOLD|ALL"]["LATER_RETROSPECTIVE"]["30"]["success"],1)
            self.assertEqual(len(out["examples"]),2)

if __name__=="__main__":unittest.main()
