"""Content/order parity qualification, not a live execution replay."""
import os
from pathlib import Path
import tempfile
import unittest

from market_lab.hilega_verified_audit_snapshot_v1 import verified_snapshot
from market_lab.hilega_verified_audit_reader_v2 import VerifiedAuditReader
from test_hilega_verified_audit_reader_v2 import record, line, scan_commit


class ParityTests(unittest.TestCase):
    def test_repeated_append_order_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'journal'
            path.touch()
            reader = VerifiedAuditReader()
            combined = []
            previous = None
            for i in range(1, 101):
                row = record(i, previous, stage='DIRECTIONAL_DECISION',
                             event_id=f'e{i}', accepted_events=['ENTRY' if i % 2 else 'EXIT'])
                with path.open('ab') as f:
                    f.write(line(row))
                previous = row['record_hash']
                combined.extend(scan_commit(reader, path).records)
                self.assertEqual(combined, verified_snapshot(path))
                self.assertFalse(scan_commit(reader, path).records)
                if i == 50:
                    reader = VerifiedAuditReader()
                    self.assertEqual(list(scan_commit(reader, path).records), combined)

    @unittest.skipUnless(os.environ.get('HILEGA_AUDIT_FIXTURE'), 'private HILEGA_AUDIT_FIXTURE not supplied')
    def test_optional_private_snapshot(self):
        path = Path(os.environ['HILEGA_AUDIT_FIXTURE'])
        before = path.stat()
        expected = verified_snapshot(path)
        reader = VerifiedAuditReader()
        batch = scan_commit(reader, path)
        self.assertEqual(list(batch.records), expected)
        same = scan_commit(reader, path)
        self.assertEqual((same.mode, same.decoded_records), ('UNCHANGED', 0))
        self.assertEqual(same.cursor, batch.cursor)
        after = path.stat()
        self.assertEqual(
            (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns),
            (after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns))


if __name__ == '__main__':
    unittest.main()
