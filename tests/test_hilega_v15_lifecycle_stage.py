"""Isolated V1.5 first-session staging: no live units, network or ledger writes."""
from datetime import datetime
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
STAGE=ROOT/'research/hilega-e08/primary_stage'
spec=importlib.util.spec_from_file_location('life_v15',ROOT/'scripts/hilega_e08_lifecycle_v1.py')
life=importlib.util.module_from_spec(spec);spec.loader.exec_module(life)

class Stage(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name);self.repo=self.home/'repo'
        self.old=self.home/'e08-20-20-live-validation.previous'
        self.old.mkdir(mode=0o700)
        self.at=datetime(2026,12,28,9,6,tzinfo=life.IST)
        self.manager=life.Lifecycle(self.repo,self.home,None,now=lambda:self.at)
        life.private_dir(self.manager.root)
        self.pointer=dict(model='HILEGA_E08_COMBINED_LIVE_VIEW_V1',profile='20/20',
                          strategy_mode=life.MODE,session='2026-12-23',report_directory=str(self.old))
        self.pins={}
        for name in ('primary_stage_loader.py','run_primary_live_shadow.py','live_profile_validation.py',
                     'e08_independent_feed_tap.py','hilega_e08_independent_combined_v1.py','hilega_combined_policy_v1.py'):
            data=(STAGE/name).read_bytes() if name in ('live_profile_validation.py','hilega_combined_policy_v1.py') else b'# test fixture only\n'
            (self.old/name).write_bytes(data);self.pins[name]=life.sha(data)
        life.atomic(self.old/'PLAN.json',dict(stage_hashes=self.pins))
        for rel in (life.V15_POLICY_PATH,life.V15_ENGINE_INIT,life.CONTINUITY_V2_PATH):
            dst=self.repo/rel;dst.parent.mkdir(parents=True,exist_ok=True)
            dst.write_bytes((ROOT/rel).read_bytes())
        self.original={p.name:p.read_bytes() for p in self.old.iterdir()}
    def stage(self):
        return self.manager.stage(self.at.date(),self.pointer,prepared=([{}]*2500,{'verified':True}))
    def check_original(self):
        self.assertEqual({p.name:p.read_bytes() for p in self.old.iterdir()},self.original)
    def test_new_stage_uses_both_qualified_pins_only(self):
        a=self.stage();r=Path(a['report']);p=life.read(r/'PLAN.json')
        self.assertEqual(p['session'],'2026-12-28')
        self.assertEqual(p['stage_hashes']['hilega_combined_policy_v1.py'],life.V15_POLICY_SHA)
        self.assertEqual(p['stage_hashes']['live_profile_validation.py'],life.CONTINUITY_V2_SHA)
        for n,h in p['stage_hashes'].items():self.assertEqual(life.sha((r/n).read_bytes()),h)
        self.assertEqual(life.read(r/'PREVIOUS_POINTER.json'),self.pointer)
        self.check_original()
    def test_policy_tamper_blocks_before_creating_report(self):
        (self.repo/life.V15_POLICY_PATH).write_bytes(b'tampered')
        with self.assertRaisesRegex(RuntimeError,'V15_POLICY_PIN_MISMATCH'):self.stage()
        self.assertEqual(list(self.home.glob('e08-20-20-live-validation.*')),[self.old])
        self.check_original()
    def test_engine_version_mismatch_blocks(self):
        (self.repo/life.V15_ENGINE_INIT).write_bytes(b"VERSION='1.4'\n")
        with self.assertRaisesRegex(RuntimeError,'V15_ENGINE_VERSION_PIN_MISMATCH'):self.stage()
        self.check_original()
    def test_continuity_pin_still_enforced(self):
        (self.repo/life.CONTINUITY_V2_PATH).write_bytes(b'tampered')
        with self.assertRaisesRegex(RuntimeError,'CONTINUITY_V2_PIN_MISMATCH'):self.stage()
        self.check_original()
    def test_archived_tamper_still_enforced(self):
        (self.old/'hilega_combined_policy_v1.py').write_bytes(b'tampered')
        with self.assertRaisesRegex(RuntimeError,'STAGE_PIN_MISMATCH'):self.stage()

if __name__=='__main__':unittest.main()
