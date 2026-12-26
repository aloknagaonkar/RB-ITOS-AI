"""Append-safe prefix tests; only disposable journals are touched."""
import fcntl
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from market_lab.hilega_verified_audit_reader_v2_2 import VerifiedAuditReaderV22
from market_lab.hilega_verified_audit_snapshot_v1 import JournalError, verified_snapshot
from test_hilega_verified_audit_reader_v2 import record, line, fixture, scan_commit


def locked_append(path, row):
    with path.open('ab') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(line(row))
        f.flush()
        fcntl.flock(f, fcntl.LOCK_UN)


class V22Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_cold_and_warm_append_boundary_progress_without_retry(self):
        import market_lab.hilega_verified_audit_reader_v2_2 as mod
        original = mod._decode
        for warm in (False, True):
            with self.subTest(warm=warm):
                path, a, b = fixture(self.root)
                reader = VerifiedAuditReaderV22()
                combined = []
                if warm:
                    combined.extend(scan_commit(reader, path).records)
                    c = record(3, b['record_hash'])
                    locked_append(path, c)
                    next_row = record(4, c['record_hash'])
                else:
                    next_row = record(3, b['record_hash'])
                boundary = path.stat().st_size
                entered, done = threading.Event(), threading.Event()
                waits, errors = [], []
                def writer():
                    try:
                        if not entered.wait(3):
                            raise RuntimeError('decode not entered')
                        with path.open('ab') as f:
                            start = time.perf_counter_ns()
                            fcntl.flock(f, fcntl.LOCK_EX)
                            waits.append((time.perf_counter_ns() - start) / 1e6)
                            f.write(line(next_row))
                            f.flush()
                            fcntl.flock(f, fcntl.LOCK_UN)
                    except Exception as exc:
                        errors.append(exc)
                    finally:
                        done.set()
                def delayed(*args):
                    if not entered.is_set():
                        entered.set()
                        if not done.wait(2):
                            raise AssertionError('writer delayed by decode')
                        time.sleep(.18)
                    return original(*args)
                thread = threading.Thread(target=writer, daemon=True)
                thread.start()
                try:
                    with patch.object(mod, '_decode', side_effect=delayed):
                        first = scan_commit(reader, path)
                finally:
                    thread.join(3)
                self.assertFalse(thread.is_alive() or errors)
                self.assertLessEqual(waits[0], 160)
                self.assertEqual(first.cursor.size, boundary)
                self.assertEqual(reader.last_scan_metrics.retries, 0)
                combined.extend(first.records)
                second = scan_commit(reader, path)
                self.assertEqual(second.records, (next_row,))
                combined.extend(second.records)
                self.assertEqual(combined, verified_snapshot(path))

    def test_growth_cannot_hide_mutation_after_old_prefix_read(self):
        import market_lab.hilega_verified_audit_reader_v2_2 as mod
        path, _, b = fixture(self.root)
        reader = VerifiedAuditReaderV22()
        old = scan_commit(reader, path).cursor
        c = record(3, b['record_hash'])
        locked_append(path, c)
        original = mod._decode
        def corrupt(*args):
            with path.open('r+b') as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                raw = f.read()
                f.seek(0)
                f.write(raw.replace(b'100', b'999', 1))
                f.seek(0, os.SEEK_END)
                f.write(line(record(4, c['record_hash'])))
                f.flush()
                fcntl.flock(f, fcntl.LOCK_UN)
            return original(*args)
        with patch.object(mod, '_decode', side_effect=corrupt):
            with self.assertRaisesRegex(JournalError, 'SOURCE_PREFIX_REPLACED'):
                reader.scan(path)
        self.assertEqual(reader.cursor, old)

    def test_growth_cannot_hide_valid_rechained_cold_prefix(self):
        import market_lab.hilega_verified_audit_reader_v2_2 as mod
        path, a, b = fixture(self.root)
        reader = VerifiedAuditReaderV22()
        original = mod._decode
        changed = False
        def replace_content(*args):
            nonlocal changed
            if not changed:
                changed = True
                first = record(1, price=900, unicode='भारत')
                second = record(2, first['record_hash'], price=901)
                third = record(3, second['record_hash'], price=902)
                path.write_bytes(line(first)+b' \n'+line(second)+line(third))
            return original(*args)
        with patch.object(mod, '_decode', side_effect=replace_content):
            with self.assertRaises(JournalError):
                reader.scan(path)
        self.assertIsNone(reader.cursor)

    def test_truncate_and_replace_fail_closed(self):
        import market_lab.hilega_verified_audit_reader_v2_2 as mod
        original = mod._decode
        for kind in ('truncate', 'replace'):
            with self.subTest(kind=kind):
                path, a, b = fixture(self.root)
                reader = VerifiedAuditReaderV22()
                old = scan_commit(reader, path).cursor
                locked_append(path, record(3, b['record_hash']))
                def mutate(*args):
                    if kind == 'truncate':
                        path.write_bytes(line(a))
                    else:
                        new = self.root / 'replacement'
                        new.write_bytes(path.read_bytes())
                        os.replace(new, path)
                    return original(*args)
                with patch.object(mod, '_decode', side_effect=mutate):
                    with self.assertRaises(JournalError):
                        reader.scan(path)
                self.assertEqual(reader.cursor, old)

    def test_capture_guard_fails_closed(self):
        import market_lab.hilega_verified_audit_reader_v2_2 as mod
        path, _, b = fixture(self.root)
        reader = VerifiedAuditReaderV22(max_capture_bytes=1)
        original = mod._decode
        added = False
        def append_once(*args):
            nonlocal added
            if not added:
                added = True
                locked_append(path, record(3, b['record_hash']))
            return original(*args)
        with patch.object(mod, '_decode', side_effect=append_once):
            with self.assertRaisesRegex(JournalError, 'SOURCE_PREFIX_CAPTURE_MEMORY_LIMIT'):
                reader.scan(path)
        self.assertIsNone(reader.cursor)

    def test_unchanged_fastpath_and_ack(self):
        path, a, b = fixture(self.root)
        reader = VerifiedAuditReaderV22()
        one = reader.scan(path)
        reader.discard(one)
        self.assertIsNone(reader.cursor)
        self.assertEqual(scan_commit(reader, path).records, (a,b))
        with patch.object(reader, '_capture_prefix_digest', side_effect=AssertionError('unneeded capture')):
            same = scan_commit(reader, path)
        self.assertEqual(same.decoded_records, 0)
        self.assertEqual(same.mode, 'UNCHANGED')

    def test_capture_deadline_rejects_without_advancing(self):
        import market_lab.hilega_verified_audit_reader_v2_2 as mod
        path, _, b = fixture(self.root)
        reader = VerifiedAuditReaderV22(capture_budget_ms=1)
        decode = mod._decode
        preadv = os.preadv
        added = False
        def add(*args):
            nonlocal added
            if not added:
                added=True
                locked_append(path, record(3,b['record_hash']))
            return decode(*args)
        def slow(*args):
            time.sleep(.01)
            return preadv(*args)
        with patch.object(mod, '_decode', side_effect=add), patch.object(os,'preadv',side_effect=slow):
            with self.assertRaisesRegex(JournalError,'SOURCE_PREFIX_CAPTURE_BUDGET_EXCEEDED'):
                reader.scan(path)
        self.assertIsNone(reader.cursor)


if __name__ == '__main__':
    unittest.main()
