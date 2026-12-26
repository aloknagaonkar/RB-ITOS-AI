import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from market_lab.hilega_verified_audit_reader_v2 import VerifiedAuditReader
from market_lab.hilega_verified_audit_snapshot_v1 import JournalError, verified_snapshot


def record(seq, previous=None, **payload):
    core = dict(sequence=seq, previous_hash=previous, payload=payload)
    core['record_hash'] = hashlib.sha256(json.dumps(
        core, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
        default=str).encode()).hexdigest()
    return core


def line(row):
    return (json.dumps(row, ensure_ascii=False) + '\n').encode()


def fixture(tmp_path):
    path = tmp_path / 'journal.jsonl'
    a = record(1, price=100, unicode='भारत')
    b = record(2, a['record_hash'], price=101)
    path.write_bytes(line(a) + b' \n' + line(b))
    return path, a, b


def scan_commit(reader, path, **kwargs):
    batch = reader.scan(path, **kwargs)
    reader.commit(batch)
    return batch


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_cold_unchanged_append_exact(self):
        path, a, b = fixture(self.root)
        reader = VerifiedAuditReader()
        first = scan_commit(reader, path)
        self.assertEqual(first.records, (a, b))
        self.assertEqual(first.decoded_records, 2)
        self.assertEqual(first.cursor.prefix_sha256, hashlib.sha256(path.read_bytes()).hexdigest())
        import market_lab.hilega_verified_audit_reader_v2 as v2
        with patch.object(v2, '_decode', wraps=v2._decode) as decode, patch.object(
                tempfile, 'TemporaryFile', side_effect=AssertionError('temporary file used')):
            same = scan_commit(reader, path)
            self.assertEqual(same.mode, 'UNCHANGED')
            self.assertFalse(same.records)
            decode.assert_not_called()
            c = record(3, b['record_hash'], price=102)
            with path.open('ab') as f:
                f.write(line(c))
            tail = scan_commit(reader, path)
            self.assertEqual((tail.mode, tail.records), ('APPEND', (c,)))
            self.assertEqual(decode.call_count, 1)
            self.assertEqual(tail.verified_prefix_bytes, first.cursor.size)

    def test_reject_changed_prefix(self):
        for kind in ('tamper', 'whitespace', 'truncate', 'replace', 'valid_rewrite'):
            with self.subTest(kind=kind):
                path, a, b = fixture(self.root)
                reader = VerifiedAuditReader()
                old = scan_commit(reader, path).cursor
                raw = path.read_bytes()
                if kind == 'tamper':
                    before = path.stat()
                    path.write_bytes(raw.replace(b'100', b'999', 1))
                    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
                elif kind == 'whitespace':
                    path.write_bytes(raw.replace(b' \n', b'\t\n'))
                elif kind == 'truncate':
                    path.write_bytes(line(a))
                elif kind == 'replace':
                    replacement = self.root / 'replacement'
                    replacement.write_bytes(raw)
                    os.replace(replacement, path)
                else:
                    c = record(1, price=200, unicode='भारत')
                    d = record(2, c['record_hash'], price=201)
                    path.write_bytes(line(c) + b' \n' + line(d))
                    self.assertEqual(len(verified_snapshot(path)), 2)
                with self.assertRaises(JournalError):
                    reader.scan(path)
                self.assertEqual(reader.cursor, old)

    def test_bad_tail_is_atomic(self):
        for bad, reason in [
            (b'{}\n', 'SOURCE_CHAIN_INVALID'),
            (b'not json\n', 'SOURCE_RECORD_INVALID'),
            (b'{}', 'SOURCE_JOURNAL_INCOMPLETE'),
            (b'\xff\n', 'SOURCE_RECORD_INVALID'),
        ]:
            with self.subTest(reason=reason):
                path, _, b = fixture(self.root)
                reader = VerifiedAuditReader()
                old = scan_commit(reader, path).cursor
                raw = path.read_bytes()
                with path.open('ab') as f:
                    f.write(line(record(3, b['record_hash'])) + bad)
                with self.assertRaisesRegex(JournalError, reason):
                    reader.scan(path)
                self.assertEqual(reader.cursor, old)
                with self.assertRaisesRegex(JournalError, reason):
                    verified_snapshot(path)
                path.write_bytes(raw + line(record(3, b['record_hash'])))
                self.assertEqual(scan_commit(reader, path).decoded_records, 1)

    def test_ack_and_retry(self):
        path, _, _ = fixture(self.root)
        reader = VerifiedAuditReader()
        candidate = reader.scan(path)
        self.assertIsNone(reader.cursor)
        with self.assertRaisesRegex(RuntimeError, 'ACK_OR_DISCARD'):
            reader.scan(path)
        with self.assertRaisesRegex(RuntimeError, 'INVALID_PENDING'):
            reader.commit(None)
        reader.discard(candidate)
        retry = reader.scan(path)
        self.assertEqual(candidate, retry)
        reader.commit(retry)
        self.assertEqual(reader.cursor.sequence, 2)

    def test_blank_and_empty(self):
        path = self.root / 'j'
        path.touch()
        reader = VerifiedAuditReader()
        self.assertEqual(scan_commit(reader, path).cursor.sequence, 0)
        path.write_bytes(b' \n\n')
        self.assertEqual(scan_commit(reader, path).decoded_records, 0)

    def test_limit_and_streaming(self):
        path, _, _ = fixture(self.root)
        with self.assertRaisesRegex(JournalError, 'SOURCE_JOURNAL_TOO_LARGE'):
            verified_snapshot(path, max_bytes=10)
        with self.assertRaisesRegex(JournalError, 'SOURCE_RECORD_TOO_LARGE'):
            VerifiedAuditReader(max_record_bytes=10).scan(path)
        reader = VerifiedAuditReader()
        batch = scan_commit(reader, path, collect=False)
        self.assertEqual(batch.decoded_records, 2)
        self.assertFalse(batch.collected or batch.records)
        with self.assertRaisesRegex(RuntimeError, 'COLLECTION_MODE_CHANGED'):
            reader.scan(path)

    @unittest.skipUnless(os.environ.get('HILEGA_AUDIT_LARGE_TEST') == '1',
                         'optional >1 GiB test')
    def test_over_v1_one_gib_wall(self):
        path = self.root / 'large.jsonl'
        # Real >1 GiB of legal blank lines (not a sparse/NUL fixture);
        # bounds-test only, not a representative market workload.
        blank = b' ' * (1024 * 1024 - 1) + b'\n'
        first = record(1, event='qualification')
        with path.open('wb') as f:
            for _ in range(1024):
                f.write(blank)
            f.write(line(first))
        with self.assertRaisesRegex(JournalError, 'SOURCE_JOURNAL_TOO_LARGE'):
            verified_snapshot(path)
        reader = VerifiedAuditReader()
        initial = scan_commit(reader, path)
        self.assertEqual(initial.records, (first,))
        self.assertGreater(initial.cursor.size, 1024**3)
        second = record(2, first['record_hash'], event='append')
        with path.open('ab') as f:
            f.write(line(second))
        self.assertEqual(scan_commit(reader, path).records, (second,))

    def test_symlink_and_nonregular(self):
        path, _, _ = fixture(self.root)
        symlink = self.root / 'symlink'
        symlink.symlink_to(path)
        with self.assertRaises(OSError):
            VerifiedAuditReader().scan(symlink)
        fifo = self.root / 'fifo'
        os.mkfifo(fifo)
        with self.assertRaisesRegex(JournalError, 'SOURCE_NOT_REGULAR'):
            VerifiedAuditReader().scan(fifo)

    def test_noncooperative_mutation_during_scan(self):
        path, _, _ = fixture(self.root)
        import market_lab.hilega_verified_audit_reader_v2 as v2
        original = v2._decode
        def mutate(*args):
            with path.open('ab') as f:
                f.write(b'\n')
            return original(*args)
        reader = VerifiedAuditReader()
        with patch.object(v2, '_decode', side_effect=mutate):
            with self.assertRaisesRegex(JournalError, 'SOURCE_CHANGED_DURING_COPY'):
                reader.scan(path)
        self.assertIsNone(reader.cursor)


if __name__ == '__main__':
    unittest.main()
