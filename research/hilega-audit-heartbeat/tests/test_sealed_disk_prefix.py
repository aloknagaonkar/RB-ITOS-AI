"""Disk cache parity, lease scope, limits, and sealed delta fixtures."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import stage_sealed_disk_worker_review as stage
from benchmark_sealed_disk import isolated_definitions,ReviewBlocked
from sealed_disk_fixture import FIXTURE
from test_closed_worker_stage import WORKER
from market_lab.hilega_verified_disk_prefix_v1 import verified_disk_prefix_cache,VerifiedDiskPrefix


def line(n,prev,value):
    row=dict(sequence=n,previous_hash=prev,payload={"value":value,"nested":[1,{"unicode":"निफ्टी"}]})
    row["record_hash"]=hashlib.sha256(json.dumps(row,sort_keys=True,separators=(",",":"),ensure_ascii=False,default=str).encode()).hexdigest()
    return (json.dumps(row,ensure_ascii=False)+"\n").encode(),row["record_hash"]


class DiskTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.path=self.root/"audit"
        self.path.touch()
        self.first,self.last=line(1,None,"A")
        self.path.write_bytes(self.first)
        self.old=isolated_definitions(FIXTURE.encode())
        self.new=isolated_definitions(stage.instrument_bridge(FIXTURE.encode()))

    def read(self,module):
        with module["verified_poll_scope"](self.path) as rows:
            self.assertIs(module["verified_records"](self.path),rows)
            return list(rows)

    def test_cold_warm_append_and_independent_poll_close(self):
        expected=self.read(self.old)
        with verified_disk_prefix_cache(self.path) as cache:
            with self.new["verified_poll_scope"](self.path) as rows:
                self.assertEqual(list(rows),expected)
                self.assertEqual(cache.last_stats["newly_verified_records"],1)
                rows[0]["payload"]["nested"].append("caller change")
                with self.new["verified_poll_scope"](self.path) as nested:
                    self.assertIs(nested,rows)
            self.assertTrue(rows._data.closed)
            with self.new["verified_poll_scope"](self.path) as next_rows:
                self.assertIsNot(next_rows,rows)
                self.assertEqual(list(next_rows),expected)
                self.assertEqual(cache.last_stats["newly_verified_records"],0)
            self.assertTrue(next_rows._data.closed)
            second,_=line(2,self.last,"B")
            with self.path.open("ab") as f:f.write(second)
            self.assertEqual(self.read(self.new),self.read(self.old))
            self.assertEqual(cache.last_stats["newly_verified_records"],1)
            self.assertEqual(cache.last_stats["total_records"],2)

    def test_valid_full_rehash_of_historical_row_rejected(self):
        with verified_disk_prefix_cache(self.path):
            self.read(self.new)
            changed,_=line(1,None,"B")
            self.assertEqual(len(changed),len(self.first))
            oldstat=self.path.stat()
            self.path.write_bytes(changed)
            os.utime(self.path,ns=(oldstat.st_atime_ns,oldstat.st_mtime_ns))
            with self.assertRaisesRegex(ReviewBlocked,"SOURCE_CHAIN_INVALID"):
                self.read(self.new)
            with self.assertRaisesRegex(ReviewBlocked,"SOURCE_CACHE_REQUIRES_REVIEW"):
                self.read(self.new)
        # Outside the opt-in scope, legacy validation remains the default.
        self.assertEqual(self.read(self.new)[0]["payload"]["value"],"B")

    def test_inode_replacement_and_truncation(self):
        with verified_disk_prefix_cache(self.path):
            self.read(self.new)
            replacement=self.root/"replacement"
            replacement.write_bytes(self.first);os.replace(replacement,self.path)
            with self.assertRaisesRegex(ReviewBlocked,"SOURCE_CHANGED_OR_TRUNCATED"):
                self.read(self.new)
        with verified_disk_prefix_cache(self.path):
            self.read(self.new)
            self.path.write_bytes(b"")
            with self.assertRaisesRegex(ReviewBlocked,"SOURCE_CHANGED_OR_TRUNCATED"):
                self.read(self.new)

    def test_unfinished_wrong_chain_and_unicode_blank_lines(self):
        self.path.write_bytes("\u2003\n".encode()+self.first+b" \n")
        with verified_disk_prefix_cache(self.path) as cache:
            self.assertEqual(self.read(self.new),self.read(self.old))
            self.assertEqual(cache.last_stats["total_records"],1)
            with self.path.open("ab") as f:f.write(b"{")
            with self.assertRaisesRegex(ReviewBlocked,"SOURCE_JOURNAL_INCOMPLETE"):
                self.read(self.new)
        self.path.write_bytes(self.first)
        with verified_disk_prefix_cache(self.path):
            self.read(self.new)
            with self.path.open("ab") as f:f.write(line(2,"wrong","bad")[0])
            with self.assertRaisesRegex(ReviewBlocked,"SOURCE_CHAIN_INVALID"):
                self.read(self.new)

    def test_original_limits_preserved_and_fail_closed(self):
        factory=self.new["_VerifiedSourceRecords"]
        for limits,reason in [
            (dict(max_bytes=1,max_record_bytes=1024,max_count=1),"SOURCE_SNAPSHOT_RESOURCE_LIMIT"),
            (dict(max_bytes=1024,max_record_bytes=3,max_count=1),"SOURCE_RECORD_TOO_LARGE"),
            (dict(max_bytes=1024,max_record_bytes=1024,max_count=0),"SOURCE_RECORD_COUNT_LIMIT")]:
            with self.subTest(reason=reason):
                c=VerifiedDiskPrefix(self.path)
                with self.assertRaisesRegex(ReviewBlocked,reason):
                    c.read(factory,ReviewBlocked,**limits)

    def test_failure_closes_private_disk_snapshot_and_never_publishes(self):
        factory=self.new["_VerifiedSourceRecords"]
        created=[]
        def capture():
            snapshot=factory();created.append(snapshot);return snapshot
        cache=VerifiedDiskPrefix(self.path)
        limits=dict(max_bytes=4096,max_record_bytes=1024,max_count=10)
        old=cache.read(capture,ReviewBlocked,**limits)
        old.close()
        with self.path.open("ab") as f:f.write(b"bad")
        with self.assertRaisesRegex(ReviewBlocked,"SOURCE_JOURNAL_INCOMPLETE"):
            cache.read(capture,ReviewBlocked,**limits)
        self.assertTrue(created[-1]._data.closed)
        self.assertTrue(created[-1]._index.closed)
        self.assertEqual(cache.last_stats["total_records"],1)

    def test_other_path_original_reader_and_session_scope_reset(self):
        other=self.root/"other"
        other.write_bytes(self.first)
        with verified_disk_prefix_cache(self.path) as cache:
            self.read(self.new)
            with self.new["verified_poll_scope"](other) as records:
                self.assertEqual(len(records),1)
            self.assertEqual(cache.last_stats["newly_verified_records"],1)
        with verified_disk_prefix_cache(self.path) as cache:
            self.read(self.new)
            self.assertEqual(cache.last_stats["newly_verified_records"],1)


class DeltaTests(unittest.TestCase):
    def test_verified_delta_only_preserves_closed_guard(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"sealed";root.mkdir()
            source=b"# pinned source\n"
            source_sha=stage.sha(source)
            files={stage.BRIDGE:FIXTURE.encode(),stage.WORKER:WORKER,stage.SOURCE:source,
                   stage.GUARD:f"STAGED_SOURCE_SHA256={source_sha!r}\n".encode()}
            for name,data in files.items():
                path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
            manifest=json.dumps(dict(files={p:stage.sha(data) for p,data in files.items()},
                       execution_factory_configured=False,production_execution_enabled=False)).encode()
            (root/"RELEASE-MANIFEST.json").write_bytes(manifest)
            out=Path(d)/"delta"
            with patch.object(stage,"BASE_BRIDGE_SHA",stage.sha(files[stage.BRIDGE])), \
                 patch.object(stage,"BASE_WORKER_SHA",stage.sha(WORKER)), \
                 patch.object(stage,"SEALED_SOURCE_SHA",source_sha):
                report=stage.review(root,expected_manifest=stage.sha(manifest),output=out)
            self.assertEqual(set(report["changed_files"]),{stage.BRIDGE,stage.WORKER,stage.HELPER})
            self.assertFalse(report["activation_authorized"])
            self.assertFalse((out/"RELEASE-MANIFEST.json").exists())
            self.assertFalse((out/stage.SOURCE).exists())
            self.assertEqual((root/"RELEASE-MANIFEST.json").read_bytes(),manifest)
            self.assertEqual((root/stage.BRIDGE).read_bytes(),files[stage.BRIDGE])
            self.assertEqual((root/stage.SOURCE).read_bytes(),source)


if __name__=="__main__":unittest.main()
