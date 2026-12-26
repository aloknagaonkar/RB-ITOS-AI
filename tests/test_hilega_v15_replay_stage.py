import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from market_lab import hilega_e08_historical_primary_v1 as M

class Stages(unittest.TestCase):
    def test_exact_pins_by_version(self):
        a=M.stage_pins(M.V14_VERSION);b=M.stage_pins(M.V15_VERSION)
        self.assertEqual(set(a),set(b))
        self.assertEqual({k for k in a if a[k]!=b[k]}, {'live_profile_validation.py','hilega_combined_policy_v1.py'})
        with self.assertRaises(M.ReplayUnavailable):M.stage_pins('unknown')
    def test_primary_uses_own_graph_after_rollover(self):
        with patch.object(M,'verify_stage') as verify:
            self.assertEqual(M.choose_stage(Path('/repo'),Path('/old'),Path('/new'),M.V14_VERSION,True),Path('/old'))
            verify.assert_called_once_with(Path('/old'),M.V14_VERSION)
    def test_primary_never_falls_back_after_tamper(self):
        with patch.object(M,'verify_stage',side_effect=M.ReplayUnavailable('tampered')) as verify:
            with self.assertRaises(M.ReplayUnavailable):M.choose_stage(Path('/repo'),Path('/old'),Path('/new'),M.V14_VERSION,True)
            verify.assert_called_once_with(Path('/old'),M.V14_VERSION)
    def test_comparator_uses_verified_archived_primary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);cfg=root/'config';cfg.mkdir()
            old=root/'old';new=root/'new';compare=root/'compare'
            (cfg/'hilega-e08-combined-live-view-2026-12-23.json').write_text(json.dumps(dict(model=M.MODEL,profile='20/20',strategy_mode=M.PRIMARY_MODE,session='2026-12-23',report_directory=str(old))))
            def verify(code,version):
                self.assertEqual(version,M.V14_VERSION)
                if code!=old:raise M.ReplayUnavailable('wrong graph')
            with patch.object(M,'private',side_effect=lambda p:p),patch.object(M,'verify_stage',side_effect=verify):
                self.assertEqual(M.choose_stage(root,compare,new,M.V14_VERSION,False),old)
    def test_comparator_without_verified_graph_fails(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(M,'verify_stage',side_effect=M.ReplayUnavailable('wrong')):
            with self.assertRaises(M.ReplayUnavailable):M.choose_stage(Path(tmp),Path('/old'),Path('/new'),M.V14_VERSION,False)

if __name__=='__main__':unittest.main()
