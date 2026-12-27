import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

p=Path(__file__).resolve().parents[1]/"scripts/deploy_nifty_be30_monitor_v1.py"
spec=importlib.util.spec_from_file_location("be30_monitor_deploy",p)
d=importlib.util.module_from_spec(spec);spec.loader.exec_module(d)

class DeployTests(unittest.TestCase):
    def test_apply_and_rollback(self):
        for fail in (False,True):
            with self.subTest(fail=fail),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);repo=root/"repo";pkg=root/"package";dist=root/"dist";backup=root/"backup"
                for x in (repo,pkg,dist,backup):x.mkdir()
                for x in (repo,backup):
                    (x/"frontend/dist").mkdir(parents=True)
                    (x/"frontend/dist/index.html").write_text("old index")
                    (x/"a").write_text("old")
                (pkg/"a").write_text("new")
                (dist/"index.html").write_text("new index")
                pin={"a":d.sha(repo/"a")};new={"a":d.sha(pkg/"a")}
                calls=[]
                def smoke(repo,new=False):
                    if fail and new:raise RuntimeError("SMOKE_FAIL")
                with patch.multiple(d,PINS=pin,CANDIDATE=new,PROTECTED_PINS={}),patch.object(d,"ctl",side_effect=lambda *x:calls.append(x)),patch.object(d,"get",return_value=b'{"observation_only":true,"execution_enabled":false,"daily_summary":{"by_strategy":{"Row F BE30":{}}}}'),patch.object(d,"smoke",side_effect=smoke),patch.object(d,"protected",return_value={}),patch.object(d,"preserved",return_value={}),patch.object(d,"identity",return_value={"InvocationID":"new"}),patch.object(d.time,"sleep"):
                    if fail:
                        with self.assertRaisesRegex(RuntimeError,"SMOKE_FAIL"):
                            d.apply_files(repo,pkg,dist,backup,{},{"InvocationID":"old"},{})
                    else:d.apply_files(repo,pkg,dist,backup,{},{"InvocationID":"old"},{})
                self.assertEqual((repo/"a").read_text(),"old" if fail else "new")
                self.assertEqual((repo/"frontend/dist/index.html").read_text(),"old index" if fail else "new index")
                self.assertTrue(all(c[-1]==d.API for c in calls))
                self.assertEqual((backup/"receipt.json").exists(),not fail)
if __name__=="__main__":unittest.main()
