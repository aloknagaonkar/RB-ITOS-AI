"""Hermetic installer recovery tests: no systemd, network or VM writes."""
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch, call
from urllib.error import HTTPError, URLError

path = Path(__file__).resolve().parents[1] / "scripts/deploy_nifty_three_strike_oi_commentary_v1.py"
spec = importlib.util.spec_from_file_location("installer", path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def response(data=b'{}'):
    r = MagicMock()
    r.__enter__.return_value.status = 200
    r.__enter__.return_value.read.return_value = data
    return r


def error(code):
    return HTTPError("http://127.0.0.1:8123/test", code, "test", {}, io.BytesIO())


class RecoveryTests(unittest.TestCase):
    def test_503_and_refused_retry_without_restarts(self):
        with patch.object(m, "urlopen", side_effect=[error(503), URLError("refused"), response()]) as url, patch.object(m.time, "sleep") as sleep, patch.object(m,"system") as system:
            self.assertEqual(m.get("/api/test"), {})
            self.assertEqual(url.call_count, 3)
            self.assertEqual(sleep.call_args_list, [call(2), call(4)])
            system.assert_not_called()

    def test_nontransient_fails_immediately(self):
        with patch.object(m,"urlopen",side_effect=error(404)) as url, patch.object(m.time,"sleep") as sleep:
            with self.assertRaisesRegex(RuntimeError,"ROUTE_FAILED: /missing HTTP 404"):
                m.request("/missing")
            self.assertEqual(url.call_count,1)
            sleep.assert_not_called()

    def test_persistent_503_is_bounded_and_names_route(self):
        with patch.object(m,"urlopen",side_effect=[error(503) for _ in range(6)]) as url, patch.object(m.time,"sleep"):
            with self.assertRaisesRegex(RuntimeError,"ROUTE_FAILED: /api/test HTTP 503"):
                m.request("/api/test")
            self.assertEqual(url.call_count,6)

    def test_safety_mismatch_is_not_retried(self):
        with patch.object(m,"urlopen",return_value=response(json.dumps({"status":"ok","execution":"enabled"}).encode())) as url, patch.object(m.time,"sleep") as sleep:
            with self.assertRaisesRegex(RuntimeError,"API_EXECUTION_SAFETY_CHANGED"):
                m.api_ready()
            self.assertEqual(url.call_count,1)
            sleep.assert_not_called()

    def test_smoke_hits_each_route_once(self):
        with patch.object(m,"get",side_effect=[{"status":"ok","execution":"not_enabled"}]+[{}]*(len(m.ROUTES)-2)+[{"rows":[]}]) as get:
            self.assertEqual(m.smoke(),{"rows":[]})
            self.assertEqual([a.args[0] for a in get.call_args_list],list(m.ROUTES))

    def test_core_rollback_clears_start_limit_and_starts_only_targets(self):
        with patch.object(m,"system") as system, patch.object(m,"api_ready"), patch.object(m,"pid"), patch.object(m,"request"), patch.object(m,"get"):
            m.core_recovery()
            self.assertEqual(system.call_args_list,[
                call("stop",m.API), call("reset-failed",m.API), call("start",m.API),
                call("reset-failed",m.OI), call("start",m.OI)])

    def test_rollback_start_failure_no_restart_loop(self):
        with patch.object(m,"system",side_effect=[None,None,None]) as system, patch.object(m,"api_ready",side_effect=RuntimeError("not ready")), patch.object(m,"pid"), patch.object(m,"request"), patch.object(m,"get"):
            with self.assertRaisesRegex(RuntimeError,"not ready"):
                m.core_recovery()
            self.assertEqual(system.call_args_list,[call("stop",m.API),call("reset-failed",m.API),call("start",m.API)])


if __name__=="__main__":
    unittest.main()
