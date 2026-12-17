"""Review delta tests; fixtures never execute any worker."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import stage_closed_worker_review as stage
from market_lab.hilega_verified_audit_snapshot_v1 import VerifiedSnapshotCache,JournalError
from unittest.mock import patch

WORKER=b"""def main(a, bridge, registration):
    try:
        while True:
            result=registered_worker_poll(bridge,a.source,registration=registration)
            health=heartbeat(result)
            if a.once:return 0
            time.sleep(5)
    except Exception:
        raise
"""


class StageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home=Path(self.temp.name)
        self.release=self.home/"sealed";self.release.mkdir()
        files={stage.VERIFIER:b"# original verifier\n",
               stage.SOURCE:b"# guarded source\n",stage.WORKER:WORKER}
        for rel,raw in files.items():
            p=self.release/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw)
        self.files={rel:stage.sha(raw) for rel,raw in files.items()}
        self.manifest=json.dumps(dict(files=self.files,production_execution_enabled=False,
                                      execution_factory_configured=False)).encode()
        (self.release/"RELEASE-MANIFEST.json").write_bytes(self.manifest)
        self.output=self.home/"review"

    def review(self):
        with patch.object(stage,"BASE_VERIFIER_SHA",self.files[stage.VERIFIER]),              patch.object(stage,"BASE_SOURCE_SHA",self.files[stage.SOURCE]):
            return stage.review(self.release,expected_manifest=stage.sha(self.manifest),output=self.output)

    def test_review_emits_only_delta_not_sealed_package(self):
        report=self.review()
        self.assertFalse(report["activation_authorized"])
        self.assertFalse(report["release_manifest_rewritten"])
        self.assertEqual((self.release/"RELEASE-MANIFEST.json").read_bytes(),self.manifest)
        self.assertEqual((self.release/stage.WORKER).read_bytes(),WORKER)
        self.assertIn(b"with verified_snapshot_cache(a.source):",(self.output/stage.WORKER).read_bytes())
        self.assertFalse((self.output/"RELEASE-MANIFEST.json").exists())
        self.assertFalse((self.output/stage.SOURCE).exists())
        self.assertEqual(set(report["changed_files"]),{stage.VERIFIER,stage.WORKER})

    def test_changed_sealed_input_rejected_without_output(self):
        (self.release/stage.WORKER).write_bytes(WORKER+b"\n# modified")
        with self.assertRaisesRegex(ValueError,"SEALED_RELEASE_INPUT_CHANGED"):
            self.review()
        self.assertFalse(self.output.exists())

    def test_unexpected_loop_rejected(self):
        with self.assertRaisesRegex(ValueError,"EXPECTED_FIVE_SECOND_SLEEP_NOT_FOUND"):
            stage.instrument_worker(WORKER.replace(b"sleep(5)",b"sleep(20)"))

    def test_cache_cannot_be_shared_across_threads(self):
        p=self.home/"audit";p.touch();cache=VerifiedSnapshotCache(p)
        result=[]
        def other():
            try:cache.read()
            except JournalError as e:result.append(str(e))
        t=threading.Thread(target=other);t.start();t.join()
        self.assertEqual(result,["SOURCE_CACHE_OWNER_CHANGED"])


if __name__=="__main__":unittest.main()
