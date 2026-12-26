"""Qualification of deployment control paths; all systemd/HTTP calls mocked."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch,MagicMock
from urllib.error import HTTPError,URLError

script=Path(__file__).resolve().parents[1]/"scripts/deploy_hilega_phase9_c_v1.py"
spec=importlib.util.spec_from_file_location("deploy",script)
d=importlib.util.module_from_spec(spec);spec.loader.exec_module(d)

class RecoveryTests(unittest.TestCase):
    def test_transient_503_and_connection_retry(self):
        response=MagicMock();response.status=200;response.read.return_value=b'{"status":"ok"}'
        context=MagicMock();context.__enter__.return_value=response
        with patch.object(d,"urlopen",side_effect=[HTTPError("",503,"",None,None),URLError("warming"),context]),patch.object(d.time,"sleep") as sleep:
            self.assertEqual(d.get("/api/health"),{"status":"ok"})
            self.assertEqual([call.args[0] for call in sleep.call_args_list],[2,4])
    def test_permanent_404_no_retry(self):
        with patch.object(d,"urlopen",side_effect=HTTPError("",404,"",None,None)) as call:
            with self.assertRaises(HTTPError):d.get("/api/test")
            self.assertEqual(call.call_count,1)
    def test_restart_only_api(self):
        with patch.object(d.sp,"run") as run,patch.object(d,"get",return_value={"status":"ok","execution":"not_enabled"}),patch.object(d,"api_pid",return_value=42):
            self.assertEqual(d.restart(Path("/tmp/repo"),41),42)
            self.assertEqual(run.call_args.args[0],["systemctl","--user","restart","hilega-api.service"])
    def test_rollback_resets_only_api(self):
        with patch.object(d,"atomic") as atomic,patch.object(d,"unit",return_value={"MainPID":"0","ActiveState":"failed"}),patch.object(d.sp,"run") as run,patch.object(d,"restart") as restart,patch.object(d,"smoke"):
            d.rollback(Path("/tmp/repo"),Path("/tmp/backup"),["a.py","b.py"],True)
            self.assertEqual(atomic.call_count,2)
            self.assertEqual(run.call_args.args[0],["systemctl","--user","reset-failed","hilega-api.service"])
            restart.assert_called_once_with(Path("/tmp/repo"),0)
if __name__=="__main__":unittest.main()
