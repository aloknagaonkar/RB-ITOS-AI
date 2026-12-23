"""Deterministic contention/integrity tests on temporary fixtures ONLY."""
import fcntl
import hashlib
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from market_lab.hilega_verified_audit_reader_v2_1 import VerifiedAuditReaderV21
from market_lab.hilega_verified_audit_snapshot_v1 import verified_snapshot, JournalError
from test_hilega_verified_audit_reader_v2 import record, line, fixture, scan_commit


class V21Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_cold_unchanged_tail_ack_and_restart(self):
        path, a, b = fixture(self.root)
        reader = VerifiedAuditReaderV21()
        first = reader.scan(path)
        self.assertIsNone(reader.cursor)
        self.assertEqual(first.records, tuple(verified_snapshot(path)))
        reader.discard(first)
        first = scan_commit(reader, path)
        self.assertEqual(first.records, (a, b))
        same = scan_commit(reader, path)
        self.assertEqual((same.mode, same.decoded_records), ('UNCHANGED', 0))
        c = record(3, b['record_hash'])
        with path.open('ab') as f:
            f.write(line(c))
        tail = scan_commit(reader, path)
        self.assertEqual(tail.records, (c,))
        self.assertEqual(first.records + tail.records, tuple(verified_snapshot(path)))
        self.assertEqual(tail.cursor.prefix_sha256, hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(scan_commit(VerifiedAuditReaderV21(), path).records,
                         tuple(verified_snapshot(path)))

    def test_writer_acquires_during_cold_and_incremental_decode(self):
        # Gate decoding until a genuinely competing writer acquires LOCK_EX.
        # With V2's long shared-lock scope this test cannot complete successfully.
        for warm in (False, True):
            with self.subTest(warm=warm):
                path, a, b = fixture(self.root)
                reader = VerifiedAuditReaderV21(max_attempts=3)
                if warm:
                    old = scan_commit(reader, path)
                    c = record(3, b['record_hash'])
                    with path.open('ab') as f:
                        f.write(line(c))
                    next_row = record(4, c['record_hash'])
                else:
                    old = None
                    next_row = record(3, b['record_hash'])
                entered, done = threading.Event(), threading.Event()
                waits, errors = [], []
                import market_lab.hilega_verified_audit_reader_v2_1 as mod
                original = mod._decode
                def writer():
                    try:
                        if not entered.wait(3):
                            raise RuntimeError('decode never entered')
                        with path.open('ab') as f:
                            start = time.perf_counter_ns()
                            fcntl.flock(f, fcntl.LOCK_EX)
                            waits.append((time.perf_counter_ns() - start) / 1e6)
                            try:
                                f.write(line(next_row))
                                f.flush()
                                os.fsync(f.fileno())
                            finally:
                                fcntl.flock(f, fcntl.LOCK_UN)
                    except Exception as exc:
                        errors.append(exc)
                    finally:
                        done.set()
                def slow_decode(*args):
                    if not entered.is_set():
                        entered.set()
                        if not done.wait(2):
                            raise AssertionError('writer blocked by decode')
                        time.sleep(0.18)
                    return original(*args)
                t = threading.Thread(target=writer, daemon=True)
                t.start()
                try:
                    with patch.object(mod, '_decode', side_effect=slow_decode):
                        batch = scan_commit(reader, path)
                finally:
                    t.join(3)
                self.assertFalse(t.is_alive() or errors)
                self.assertEqual(len(waits), 1)
                self.assertLessEqual(waits[0], 160)
                self.assertEqual(reader.last_scan_metrics.retries, 1)
                self.assertLessEqual(reader.last_scan_metrics.max_shared_hold_ms, 160)
                self.assertEqual((old.records if old else ()) + batch.records,
                                 tuple(verified_snapshot(path)))

    def test_growth_exhaustion_does_not_advance(self):
        path, _, b = fixture(self.root)
        reader = VerifiedAuditReaderV21(max_attempts=2, retry_delay_ms=0)
        old = scan_commit(reader, path).cursor
        c = record(3, b['record_hash'])
        with path.open('ab') as f:
            f.write(line(c))
        import market_lab.hilega_verified_audit_reader_v2_1 as mod
        original = mod._decode
        seq, previous = 3, c['record_hash']
        def mutate(*args):
            nonlocal seq, previous
            seq += 1
            next_row = record(seq, previous)
            previous = next_row['record_hash']
            with path.open('ab') as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                f.write(line(next_row))
                f.flush()
                fcntl.flock(f, fcntl.LOCK_UN)
            return original(*args)
        with patch.object(mod, '_decode', side_effect=mutate):
            with self.assertRaisesRegex(JournalError, 'SOURCE_UNSTABLE_RETRY_EXHAUSTED'):
                reader.scan(path)
        self.assertEqual(reader.cursor, old)
        self.assertEqual(reader.last_scan_metrics.attempts, 2)
        self.assertFalse(reader.last_scan_metrics.accepted)
        self.assertEqual(scan_commit(reader, path).records, tuple(verified_snapshot(path)[2:]))

    def test_truncate_replace_or_tamper_between_boundaries(self):
        for kind in ('truncate', 'replace', 'same_size_tamper'):
            with self.subTest(kind=kind):
                path, a, b = fixture(self.root)
                reader = VerifiedAuditReaderV21()
                old = scan_commit(reader, path).cursor
                c = record(3, b['record_hash'])
                with path.open('ab') as f:
                    f.write(line(c))
                import market_lab.hilega_verified_audit_reader_v2_1 as mod
                original = mod._decode
                def mutate(*args):
                    if kind == 'truncate':
                        path.write_bytes(line(a))
                    elif kind == 'replace':
                        replacement = self.root / 'replacement'
                        replacement.write_bytes(path.read_bytes())
                        os.replace(replacement, path)
                    else:
                        info = path.stat()
                        path.write_bytes(path.read_bytes().replace(b'100', b'900', 1))
                        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
                    return original(*args)
                with patch.object(mod, '_decode', side_effect=mutate):
                    with self.assertRaises(JournalError):
                        reader.scan(path)
                self.assertEqual(reader.cursor, old)

    def test_prefix_tampering_and_invalid_tail(self):
        path, _, b = fixture(self.root)
        reader = VerifiedAuditReaderV21()
        old = scan_commit(reader, path).cursor
        raw = path.read_bytes()
        path.write_bytes(raw.replace(b'100', b'999', 1))
        with self.assertRaisesRegex(JournalError, 'SOURCE_PREFIX_REPLACED'):
            reader.scan(path)
        self.assertEqual(reader.cursor, old)
        path.write_bytes(raw + b'{}')
        with self.assertRaisesRegex(JournalError, 'SOURCE_JOURNAL_INCOMPLETE'):
            reader.scan(path)
        self.assertEqual(reader.cursor, old)

    def test_writer_already_holds_lock(self):
        path, _, _ = fixture(self.root)
        reader = VerifiedAuditReaderV21(max_attempts=2, lock_wait_ms=5, retry_delay_ms=0)
        with path.open('ab') as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            with self.assertRaisesRegex(JournalError, 'SOURCE_UNSTABLE_RETRY_EXHAUSTED'):
                reader.scan(path)
            fcntl.flock(f, fcntl.LOCK_UN)
        self.assertIsNone(reader.cursor)
        self.assertEqual(reader.last_scan_metrics.shared_lock_sections, 0)
        self.assertEqual(scan_commit(reader, path).records, tuple(verified_snapshot(path)))


if __name__ == '__main__':
    unittest.main()
