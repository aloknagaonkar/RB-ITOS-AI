"""Offline installer safety regressions; no systemd, HTTP or VM access."""
import importlib.util
import json
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

p = Path(__file__).resolve().parents[1]/"scripts/deploy_nifty_row_f_be30_v1.py"
spec = importlib.util.spec_from_file_location("be30_deploy", p)
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)


class InstallerTests(unittest.TestCase):
    def test_closed_hours(self):
        d.closed_hours(datetime(2026,12,27,12,0,tzinfo=d.IST))
        d.closed_hours(datetime(2026,12,28,15,35,tzinfo=d.IST))
        with self.assertRaisesRegex(RuntimeError, "DEPLOY_OUTSIDE"):
            d.closed_hours(datetime(2026,12,28,9,30,tzinfo=d.IST))

    def test_exact_pin_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, pkg = Path(tmp)/"repo", Path(tmp)/"pkg"
            for root, payload in ((repo,b"old"), (pkg,b"new")):
                root.mkdir()
                (root/"a").write_bytes(payload)
            pairs = {"a": (d.sha(repo/"a"),d.sha(pkg/"a"))}
            with patch.object(d,"FILES",pairs), patch.object(d,"UNCHANGED",{}):
                d.pins(repo,pkg)
                (pkg/"a").write_bytes(b"tampered")
                with self.assertRaisesRegex(RuntimeError,"CANDIDATE_HASH_MISMATCH"):
                    d.pins(repo,pkg)

    def test_retry_503(self):
        from urllib.error import HTTPError
        from unittest.mock import MagicMock
        opener=MagicMock()
        response=opener.open.return_value.__enter__.return_value
        response.status=200
        response.read.return_value=b"ok"
        opener.open.side_effect=[HTTPError("local",503,"warming",{},None),opener.open.return_value]
        with patch.object(d,"build_opener",return_value=opener),patch.object(d.time,"sleep"):
            self.assertEqual(d.get("/api/health"),b"ok")
            self.assertEqual(opener.open.call_count,2)

    def test_install_and_rollback(self):
        for fail in (False,True):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);repo=root/"repo";pkg=root/"pkg"
                repo.mkdir();pkg.mkdir()
                (repo/"a").write_bytes(b"old");(pkg/"a").write_bytes(b"new")
                pairs={"a":(d.sha(repo/"a"),d.sha(pkg/"a"))}
                events=[]
                state={u:dict(InvocationID="before",MainPID="1",ActiveState="active",NRestarts="0") for u in (d.API,d.OI)}
                def system(action,unit):
                    events.append((action,unit))
                    if action=="start":
                        state[unit]=dict(state[unit],InvocationID="after")
                smoke_calls=[0]
                def smoke():
                    smoke_calls[0]+=1
                    if fail and smoke_calls[0]==2:
                        raise RuntimeError("post-deploy smoke")
                with patch.multiple(d,FILES=pairs,UNCHANGED={},REFS=()), \
                    patch.object(d,"closed_hours"),patch.object(d,"protected",return_value={"protected":"same"}), \
                    patch.object(d,"protected_files",return_value={}),patch.object(d,"shadow_files",return_value={}), \
                    patch.object(d,"identity",side_effect=lambda u:state[u].copy()),patch.object(d,"system",side_effect=system), \
                    patch.object(d,"smoke",side_effect=smoke),patch.object(d,"get",return_value=b"ok"), \
                    patch.object(d,"run_tests"),patch.object(d.Path,"home",return_value=root),patch.object(d.time,"sleep"):
                    if fail:
                        with self.assertRaisesRegex(RuntimeError,"post-deploy smoke"):
                            d.install(repo,pkg,True)
                    else:
                        d.install(repo,pkg,True)
                self.assertEqual((repo/"a").read_bytes(),b"old" if fail else b"new")
                self.assertEqual({u for _,u in events},{d.API,d.OI})
                self.assertEqual(len(list(root.glob("nifty-be30-backup-*/receipt.json"))),0 if fail else 1)
                if not fail:
                    receipt=json.loads(next(root.glob("nifty-be30-backup-*/receipt.json")).read_text())
                    self.assertFalse(receipt["broker_execution_enabled"])


if __name__ == "__main__":
    unittest.main()
