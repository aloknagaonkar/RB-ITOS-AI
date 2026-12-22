"""Standard-library integrity and isolation tests; no VM or broker access."""
import gc
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from market_lab import hilega_verified_audit_snapshot_v1 as v


def row_bytes(seq, previous, payload=None):
    row = dict(sequence=seq, previous_hash=previous, stage="DIRECTIONAL_DECISION",
               status="PROCESSED", payload=payload if payload is not None else
               {"text": "निफ्टी", "nested": [{"quote": 12.25, "flags": [True, None]}]})
    row["record_hash"] = hashlib.sha256(json.dumps(
        row, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        default=str).encode()).hexdigest()
    return (json.dumps(row, ensure_ascii=False) + "\n").encode(), row["record_hash"]


class VerifiedCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "audit.jsonl"
        self.path.write_bytes(b"")
        self.seq = 0
        self.last = None

    def append(self, payload=None):
        self.seq += 1
        line, self.last = row_bytes(self.seq, self.last, payload)
        with self.path.open("ab") as f:
            f.write(line)
        return line

    def test_cold_warm_append_exact_parity_and_counts(self):
        for _ in range(3):
            self.append()
        before = self.path.read_bytes()
        baseline = v.verified_snapshot(self.path)
        with v.verified_snapshot_cache(self.path) as cache:
            self.assertEqual(v.verified_snapshot(self.path), baseline)
            self.assertEqual(cache.last_stats["newly_verified_records"], 3)
            self.assertEqual(v.verified_snapshot(self.path), baseline)
            self.assertEqual(cache.last_stats["newly_verified_records"], 0)
            self.assertEqual(cache.last_stats["bytes_hashed"], len(before))
            self.append({"new": 1})
            rows = v.verified_snapshot(self.path)
            self.assertEqual(rows[:3], baseline)
            self.assertEqual(cache.last_stats["newly_verified_records"], 1)
            self.assertEqual(cache.last_stats["previous_verified_bytes"], len(before))
        self.assertEqual(rows, v.verified_snapshot(self.path))

    def test_nested_mutation_cannot_poison_cached_history(self):
        self.append()
        baseline = v.verified_snapshot(self.path)
        with v.verified_snapshot_cache(self.path):
            a = v.verified_snapshot(self.path)
            a[0]["payload"]["nested"][0]["flags"].append("mutated")
            a[0]["record_hash"] = "bad"
            a.append({"extra": True})
            self.assertEqual(v.verified_snapshot(self.path), baseline)

    def test_gc_state_restored_on_success_and_failure(self):
        self.append()
        original=gc.isenabled()
        try:
            gc.enable()
            with v.verified_snapshot_cache(self.path):
                v.verified_snapshot(self.path)
                v.verified_snapshot(self.path)
                self.assertTrue(gc.isenabled())
                with patch.object(v.pickle,"loads",side_effect=RuntimeError("fixture")):
                    with self.assertRaisesRegex(RuntimeError,"fixture"):
                        v.verified_snapshot(self.path)
                self.assertTrue(gc.isenabled())
            gc.disable()
            with v.verified_snapshot_cache(self.path):
                v.verified_snapshot(self.path)
                v.verified_snapshot(self.path)
                self.assertFalse(gc.isenabled())
        finally:
            if original:gc.enable()
            else:gc.disable()

    def test_same_size_valid_rehash_is_rejected(self):
        self.append({"x": "A"})
        old = self.path.stat()
        with v.verified_snapshot_cache(self.path):
            v.verified_snapshot(self.path)
            changed, _ = row_bytes(1, None, {"x": "B"})
            self.assertEqual(len(changed), old.st_size)
            self.path.write_bytes(changed)
            os.utime(self.path, ns=(old.st_atime_ns, old.st_mtime_ns))
            with self.assertRaisesRegex(v.JournalError, "SOURCE_PREFIX_REPLACED"):
                v.verified_snapshot(self.path)
            with self.assertRaisesRegex(v.JournalError, "SOURCE_CACHE_REQUIRES_REVIEW"):
                v.verified_snapshot(self.path)

    def test_in_place_corruption_after_append_is_rejected(self):
        self.append({"x": "A"})
        with v.verified_snapshot_cache(self.path):
            v.verified_snapshot(self.path)
            self.append()
            with self.path.open("r+b") as f:
                data=f.read()
                f.seek(0);f.write(data.replace(b'"x": "A"', b'"x": "B"'))
            with self.assertRaisesRegex(v.JournalError, "SOURCE_PREFIX_REPLACED"):
                v.verified_snapshot(self.path)

    def test_replacement_inode_even_identical_bytes_rejected(self):
        self.append()
        with v.verified_snapshot_cache(self.path):
            v.verified_snapshot(self.path)
            new = self.path.with_name("replacement")
            new.write_bytes(self.path.read_bytes())
            os.replace(new, self.path)
            with self.assertRaisesRegex(v.JournalError, "SOURCE_IDENTITY_CHANGED"):
                v.verified_snapshot(self.path)

    def test_truncation_rejected(self):
        self.append()
        with v.verified_snapshot_cache(self.path):
            v.verified_snapshot(self.path)
            self.path.write_bytes(b"")
            with self.assertRaisesRegex(v.JournalError, "SOURCE_TRUNCATED"):
                v.verified_snapshot(self.path)

    def test_bad_suffix_never_committed(self):
        self.append()
        with v.verified_snapshot_cache(self.path) as cache:
            v.verified_snapshot(self.path)
            old = dict(cache.last_stats)
            with self.path.open("ab") as f:
                f.write(row_bytes(2, "wrong")[0])
            with self.assertRaisesRegex(v.JournalError, "SOURCE_CHAIN_INVALID"):
                v.verified_snapshot(self.path)
            self.assertEqual(cache.last_stats, old)

    def test_incomplete_suffix_rejected(self):
        self.append()
        with v.verified_snapshot_cache(self.path):
            v.verified_snapshot(self.path)
            with self.path.open("ab") as f:
                f.write(b'{"partial":')
            with self.assertRaisesRegex(v.JournalError, "SOURCE_JOURNAL_INCOMPLETE"):
                v.verified_snapshot(self.path)

    def test_empty_and_blank_lines_then_append(self):
        self.path.write_bytes(b"\n \n")
        with v.verified_snapshot_cache(self.path) as cache:
            self.assertEqual(v.verified_snapshot(self.path), [])
            self.assertEqual(cache.last_stats["newly_verified_records"], 0)
            self.append()
            self.assertEqual(len(v.verified_snapshot(self.path)), 1)
        self.assertEqual(len(v.verified_snapshot(self.path)), 1)

    def test_append_after_copy_only_seen_on_next_poll(self):
        self.append()
        with v.verified_snapshot_cache(self.path) as cache:
            first = v.verified_snapshot(self.path, after_copy=self.append)
            self.assertEqual(len(first), 1)
            self.assertEqual(len(v.verified_snapshot(self.path)), 2)
            self.assertEqual(cache.last_stats["newly_verified_records"], 1)

    def test_different_path_and_stricter_bounds_legacy_verification(self):
        self.append()
        other = self.path.with_name("other")
        other.write_bytes(b"broken")
        with v.verified_snapshot_cache(self.path) as cache:
            v.verified_snapshot(self.path)
            with self.assertRaisesRegex(v.JournalError, "SOURCE_JOURNAL_INCOMPLETE"):
                v.verified_snapshot(other)
            with self.assertRaisesRegex(v.JournalError, "SOURCE_RECORD_TOO_LARGE"):
                v.verified_snapshot(self.path,max_record_bytes=10)
            self.assertEqual(cache.last_stats["newly_verified_records"], 1)
            v.verified_snapshot(self.path)
            self.assertEqual(cache.last_stats["newly_verified_records"], 0)

    def test_custom_size_limit_not_weakened(self):
        line=self.append()
        with v.verified_snapshot_cache(self.path,max_bytes=len(line)) as cache:
            self.assertEqual(len(v.verified_snapshot(self.path,max_bytes=len(line))),1)
            self.append()
            with self.assertRaisesRegex(v.JournalError,"SOURCE_JOURNAL_TOO_LARGE"):
                v.verified_snapshot(self.path,max_bytes=len(line))

    def test_cache_memory_limit_fails_closed(self):
        self.append()
        with v.verified_snapshot_cache(self.path,max_cache_bytes=1):
            with self.assertRaisesRegex(v.JournalError,"SOURCE_CACHE_TOO_LARGE"):
                v.verified_snapshot(self.path)

    def test_scope_exit_restores_uncached_and_new_scope_cold(self):
        self.append()
        with v.verified_snapshot_cache(self.path):
            v.verified_snapshot(self.path)
        with patch.object(v, "_verified_rows", wraps=v._verified_rows) as validator:
            v.verified_snapshot(self.path)
            validator.assert_called_once()
        with v.verified_snapshot_cache(self.path) as cache:
            self.assertEqual(len(v.verified_snapshot(self.path)),1)
            self.assertEqual(cache.last_stats["newly_verified_records"],1)

    def test_default_legacy_still_checks_chain(self):
        self.append()
        self.path.write_bytes(self.path.read_bytes().replace(b"PROCESSED",b"CORRUPTED"))
        with self.assertRaisesRegex(v.JournalError,"SOURCE_CHAIN_INVALID"):
            v.verified_snapshot(self.path)


if __name__ == "__main__":
    unittest.main()
