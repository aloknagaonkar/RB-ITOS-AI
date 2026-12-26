"""Offline V2.1 lock and progress qualification, never uses the live writer.

Only benchmark-owned temporary copies are appended to. An optional private
stable --journal is read-only. Output contains aggregate metrics, not records.
A latency pass does NOT imply a sustained-append progress pass or live SLA.
"""
import argparse
from dataclasses import asdict
import fcntl
import hashlib
import json
import multiprocessing as mp
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

from hilega_audit_reader_benchmark_v1 import encode, generate, measure, signature
from market_lab.hilega_verified_audit_snapshot_v1 import verified_snapshot, JournalError
from market_lab.hilega_verified_audit_reader_v2_1 import VerifiedAuditReaderV21


def update_hash(digest, rows):
    for row in rows:
        digest.update(json.dumps(row, sort_keys=True, separators=(',', ':'),
                                 ensure_ascii=False, default=str).encode() + b'\n')


def parity(path, digest, cursor):
    rows = verified_snapshot(path)
    expected = hashlib.sha256()
    update_hash(expected, rows)
    if (expected.hexdigest() != digest.hexdigest()
            or len(rows) != cursor.sequence
            or (rows[-1]['record_hash'] if rows else None) != cursor.record_hash):
        raise AssertionError('FULL_RECORD_PARITY_FAILED')


def append(path, sequence, previous, count):
    with path.open('ab') as out:
        fcntl.flock(out, fcntl.LOCK_EX)
        try:
            for _ in range(count):
                sequence += 1
                raw, previous = encode(sequence, previous, 'qualification')
                out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        finally:
            fcntl.flock(out, fcntl.LOCK_UN)


def writer(path, sequence, previous, interval, stop, ready, pipe):
    waits = []
    try:
        with path.open('ab') as out:
            while not stop.is_set():
                sequence += 1
                raw, previous = encode(sequence, previous, 'concurrent-qualification')
                start = time.perf_counter_ns()
                fcntl.flock(out, fcntl.LOCK_EX)
                waits.append((time.perf_counter_ns() - start) / 1e6)
                try:
                    out.write(raw)
                    out.flush()
                    os.fsync(out.fileno())
                finally:
                    fcntl.flock(out, fcntl.LOCK_UN)
                ready.set()
                stop.wait(interval)
        pipe.send(dict(count=len(waits), max_ms=max(waits, default=0.0),
                       p95_ms=sorted(waits)[max(0, (95*len(waits)+99)//100-1)] if waits else 0.0))
    except BaseException as exc:
        pipe.send(dict(error=type(exc).__name__))
    finally:
        ready.set()
        pipe.close()


def consume(reader, path, digest):
    batch, metrics = measure(lambda: reader.scan(path))
    reader.commit(batch)
    metrics.update(asdict(reader.last_scan_metrics))
    metrics.update(mode=batch.mode, decoded_records=batch.decoded_records,
                   sequence=batch.cursor.sequence)
    update_hash(digest, batch.records)
    return metrics


def concurrent(path, reader, previous_cursor, digest, interval):
    ctx = mp.get_context('fork')
    stop, ready = ctx.Event(), ctx.Event()
    recv, send = ctx.Pipe(duplex=False)
    child = ctx.Process(target=writer,
                        args=(path, previous_cursor.sequence, previous_cursor.record_hash,
                              interval, stop, ready, send), daemon=True)
    child.start()
    send.close()
    old = reader.cursor
    try:
        if not ready.wait(10):
            raise RuntimeError('WRITER_START_TIMEOUT')
        try:
            scan = consume(reader, path, digest)
            status = 'ACCEPTED'
        except JournalError as exc:
            if str(exc) != 'SOURCE_UNSTABLE_RETRY_EXHAUSTED':
                raise
            if reader.cursor != old:
                raise AssertionError('CURSOR_ADVANCED_ON_FAILED_SCAN')
            scan = asdict(reader.last_scan_metrics)
            status = 'RETRY_EXHAUSTED_FAIL_CLOSED'
    finally:
        stop.set()
        child.join(15)
        if child.is_alive():
            child.terminate()
            child.join()
            raise RuntimeError('WRITER_STOP_TIMEOUT')
    if not recv.poll(5):
        raise RuntimeError('WRITER_REPORT_MISSING')
    stats = recv.recv()
    recv.close()
    if child.exitcode or 'error' in stats or stats['count'] < 2:
        raise RuntimeError('CONCURRENT_APPEND_NOT_EXERCISED: ' + str(stats))
    # Writer stopped; catch up or resume from the unchanged acknowledged cursor.
    catchup = consume(reader, path, digest)
    parity(path, digest, reader.cursor)
    return dict(status=status, scan=scan, writer=stats, catchup=catchup,
                full_record_parity=True, writer_latency_le_160ms=stats['max_ms'] <= 160)


def run(path, interval):
    # Baseline exact full content parity and quiescent performance.
    reader = VerifiedAuditReaderV21(max_attempts=2)
    digest = hashlib.sha256()
    cold = consume(reader, path, digest)
    parity(path, digest, reader.cursor)
    unchanged = consume(reader, path, digest)
    append(path, reader.cursor.sequence, reader.cursor.record_hash, 5)
    inc = consume(reader, path, digest)
    if unchanged['decoded_records'] or inc['decoded_records'] != 5:
        raise AssertionError('INCREMENTAL_DECODE_MISMATCH')
    parity(path, digest, reader.cursor)
    # Cold and warm dense appends are independent outcomes. Never accept a
    # changed boundary solely to improve the availability benchmark.
    fresh = VerifiedAuditReaderV21(max_attempts=2)
    cumulative = hashlib.sha256()
    stress_cold = concurrent(path, fresh, reader.cursor, cumulative, interval)
    stress_warm = concurrent(path, fresh, fresh.cursor, cumulative, interval)
    return dict(cold=cold, unchanged=unchanged, append=inc,
                concurrent_cold=stress_cold, concurrent_incremental=stress_warm,
                all_parity=True,
                writer_latency_target_met=all(
                    x['writer_latency_le_160ms'] for x in (stress_cold, stress_warm)),
                sustained_progress_qualified=all(
                    x['status'] == 'ACCEPTED' for x in (stress_cold, stress_warm)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument('--journal', type=Path, help='PRIVATE stable offline snapshot')
    choice.add_argument('--synthetic-bytes', type=int, default=339167094)
    parser.add_argument('--writer-interval-ms', type=float, default=50)
    parser.add_argument('--work-dir', type=Path)
    args = parser.parse_args()
    if args.synthetic_bytes < 1 or not 0 < args.writer_interval_ms <= 1000:
        parser.error('positive size and interval required')
    with tempfile.TemporaryDirectory(prefix='hilega-v21-lock-', dir=args.work_dir) as tmp:
        path = Path(tmp) / 'qualification.jsonl'
        tempfile.tempdir = tmp
        if args.journal:
            source = args.journal.resolve(strict=True)
            before = signature(source)
            shutil.copyfile(source, path)
            if signature(source) != before:
                raise RuntimeError('SOURCE_CHANGED_DURING_COPY')
            kind = 'PRIVATE_OFFLINE_SNAPSHOT'
        else:
            source = None
            generate(path, args.synthetic_bytes)
            kind = 'SYNTHETIC'
        size = path.stat().st_size
        report = run(path, args.writer_interval_ms / 1000)
        if source is not None and signature(source) != before:
            raise RuntimeError('SOURCE_CHANGED_DURING_QUALIFICATION')
        report.update(fixture_mode=kind, fixture_bytes=size,
                      writer_interval_ms=args.writer_interval_ms,
                      python=sys.version.split()[0])
        print(json.dumps(report, indent=2))
        if not report['writer_latency_target_met']:
            raise SystemExit(2)
        if not report['sustained_progress_qualified']:
            raise SystemExit(3)  # safety gate is NOT cleared despite parity/latency


if __name__ == '__main__':
    main()
