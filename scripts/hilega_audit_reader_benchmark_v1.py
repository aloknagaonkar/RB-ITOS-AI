"""Offline qualification. Never point this at a live journal or upload fixtures.
Compares original v1 and isolated v2 on private temporary COPIES. JSON output
contains aggregate metrics only, no journal contents. Linux/Python stdlib.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import resource
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

from market_lab.hilega_verified_audit_snapshot_v1 import verified_snapshot
from market_lab.hilega_verified_audit_reader_v2 import VerifiedAuditReader


def encode(sequence, previous, padding):
    row = dict(sequence=sequence, previous_hash=previous,
               stage='SYNTHETIC_QUALIFICATION', status='PROCESSED',
               payload={'padding': padding})
    row['record_hash'] = hashlib.sha256(json.dumps(
        row, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
        default=str).encode()).hexdigest()
    return (json.dumps(row, sort_keys=True) + '\n').encode(), row['record_hash']


def generate(path, target):
    previous = None
    sequence = 0
    size = 0
    with path.open('xb') as f:
        while size < target:
            raw, previous = encode(sequence + 1, previous, 'x' * 8192)
            f.write(raw)
            size += len(raw)
            sequence += 1
    return sequence


def rss():
    for line in Path('/proc/self/status').read_text().splitlines():
        if line.startswith('VmRSS:'):
            return int(line.split()[1]) / 1024
    return None


def write_bytes():
    for line in Path('/proc/self/io').read_text().splitlines():
        if line.startswith('write_bytes:'):
            return int(line.split()[1])
    return None


def measure(fn):
    w0 = write_bytes()
    c0 = time.process_time()
    t0 = time.perf_counter()
    value = fn()
    sec = time.perf_counter() - t0
    cpu = time.process_time() - c0
    w1 = write_bytes()
    return value, dict(wall_seconds=round(sec, 6), cpu_seconds=round(cpu, 6),
                       rss_after_mib=rss(),
                       peak_rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
                       accounted_write_bytes=None if w0 is None or w1 is None else w1 - w0)


def worker(path, version, append_count):
    tempfile.tempdir = str(path.parent)
    reader = VerifiedAuditReader() if version == 'v2' else None
    metrics = {}
    def run(label):
        def call():
            if reader is None:
                return verified_snapshot(path)
            batch = reader.scan(path)
            reader.commit(batch)
            return batch
        value, result = measure(call)
        if reader is None:
            sequence = len(value)
            previous = value[-1]['record_hash'] if value else None
            decoded = len(value)
        else:
            sequence = value.cursor.sequence
            previous = value.cursor.record_hash
            decoded = value.decoded_records
        # Canonical result digest, outside metrics. This independently checks
        # full contents at cold and appended output, not just final record hash.
        rows = value if reader is None else value.records
        h = hashlib.sha256()
        for row in rows:
            h.update(json.dumps(row, sort_keys=True, separators=(',', ':'),
                                ensure_ascii=False, default=str).encode() + b'\n')
        result.update(sequence=sequence, last_record_hash=previous,
                      decoded_records=decoded, result_sha256=h.hexdigest())
        metrics[label] = result
        return sequence, previous
    seq, previous = run('cold')
    run('unchanged')
    with path.open('ab') as f:
        for _ in range(append_count):
            seq += 1
            raw, previous = encode(seq, previous, 'appended-qualification')
            f.write(raw)
    run('append')
    return metrics


def signature(path):
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def main():
    p = argparse.ArgumentParser(description=__doc__)
    choice = p.add_mutually_exclusive_group()
    choice.add_argument('--journal', type=Path, help='PRIVATE stable offline snapshot, read only')
    choice.add_argument('--synthetic-bytes', type=int, default=339167094)
    p.add_argument('--append-count', type=int, default=5)
    p.add_argument('--work-dir', type=Path, help='existing directory for private temporary benchmark copies')
    args = p.parse_args()
    if args.append_count < 1 or args.synthetic_bytes < 1:
        p.error('positive sizes required')
    with tempfile.TemporaryDirectory(prefix='hilega-bench-', dir=args.work_dir) as tmp:
        root = Path(tmp)
        if args.journal:
            source = args.journal.resolve(strict=True)
            # Never append to the supplied source; only benchmark-owned copies.
            sig = signature(source)
            base = root / 'base.jsonl'
            shutil.copyfile(source, base)
            if signature(source) != sig:
                raise RuntimeError('PRIVATE_SNAPSHOT_CHANGED_DURING_COPY')
            mode = 'PRIVATE_OFFLINE_SNAPSHOT'
        else:
            source = None
            base = root / 'base.jsonl'
            generate(base, args.synthetic_bytes)
            mode = 'SYNTHETIC'
        results = dict(fixture_mode=mode, fixture_bytes=base.stat().st_size,
                       appended_records=args.append_count,
                       python=sys.version.split()[0],
                       memory_note='RSS after scan; peak RSS is cumulative per version process, including cold scan',
                       write_note='Linux accounted write_bytes, not permanent disk growth')
        for version in ('v1', 'v2'):
            candidate = root / (version + '.jsonl')
            shutil.copyfile(base, candidate)
            child_code = (
                "import json,runpy,sys;from pathlib import Path;"
                "ns=runpy.run_path(sys.argv[1]);"
                "print(json.dumps(ns['worker'](Path(sys.argv[2]),sys.argv[3],int(sys.argv[4]))))"
            )
            proc = subprocess.run([sys.executable, '-B', '-c', child_code,
                                   str(Path(__file__).resolve()), str(candidate),
                                   version, str(args.append_count)],
                                  check=True, capture_output=True, text=True)
            results[version] = json.loads(proc.stdout)
            candidate.unlink()
        if source is not None and signature(source) != sig:
            raise RuntimeError('PRIVATE_SNAPSHOT_CHANGED_DURING_BENCHMARK')
        for label in ('cold', 'unchanged', 'append'):
            a, b = results['v1'][label], results['v2'][label]
            if (a['sequence'], a['last_record_hash']) != (b['sequence'], b['last_record_hash']):
                raise AssertionError('CHAIN_TIP_MISMATCH')
        if results['v1']['cold']['result_sha256'] != results['v2']['cold']['result_sha256']:
            raise AssertionError('COLD_CONTENT_MISMATCH')
        # Check the appended suffix against a separate authoritative reconstruction.
        reader = VerifiedAuditReader()
        first = reader.scan(base, collect=False)
        reader.commit(first)
        seq, previous = first.cursor.sequence, first.cursor.record_hash
        expected = hashlib.sha256()
        for _ in range(args.append_count):
            seq += 1
            raw, previous = encode(seq, previous, 'appended-qualification')
            row = json.loads(raw)
            expected.update(json.dumps(row, sort_keys=True, separators=(',', ':'),
                                       ensure_ascii=False, default=str).encode() + b'\n')
        if results['v2']['append']['result_sha256'] != expected.hexdigest():
            raise AssertionError('TAIL_CONTENT_MISMATCH')
        if results['v2']['unchanged']['decoded_records'] != 0:
            raise AssertionError('UNCHANGED_DECODED_RECORDS')
        results['parity'] = 'CHAIN_TIPS_COLD_CONTENT_AND_GENERATED_TAIL_MATCH'
        print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
