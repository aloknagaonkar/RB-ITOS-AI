"""Qualification ONLY: optimistic off-lock verification of a stable boundary.

Two short, nonblocking shared-lock sections capture and revalidate file identity,
length, mtime and ctime. All byte reading, hashing, JSON decoding and record-chain
validation run outside the shared lock. A growth/change during scanning is never
silently accepted. Retry boundedly from the last ACKed cursor, then fail closed.
An endlessly changing journal can exhaust retries; no progress guarantee yet.

Assumes the local filesystem supplies meaningful file identity and stat metadata
and cooperative writers use the journal lock. No durable cursor, worker hooks,
broker calls or fallback that silently bypasses integrity checks.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import hmac
import os
import stat
import time

from .hilega_verified_audit_snapshot_v1 import JournalError, MAX_RECORD_BYTES
from .hilega_verified_audit_reader_v2 import (
    VerifiedAuditReader, VerifiedBatch, Cursor, _signature, _decode, _CHUNK,
)


class _Retry(Exception):
    pass


@dataclass(frozen=True)
class ScanMetrics:
    attempts: int = 0
    retries: int = 0
    shared_lock_sections: int = 0
    max_shared_hold_ms: float = 0.0
    cumulative_shared_hold_ms: float = 0.0
    wall_ms: float = 0.0
    accepted: bool = False


class VerifiedAuditReaderV21(VerifiedAuditReader):
    """Same scan/commit/discard contract as V2, with off-lock verification.

    Cold scans still parse all records; only the appended tail is decoded on a
    warm scan. Every previously accepted raw byte is hashed each attempt.
    max_attempts bounds retry work, not a hard wall deadline for disk reads.
    """
    def __init__(self, *, max_record_bytes=MAX_RECORD_BYTES, max_attempts=3,
                 lock_wait_ms=30, retry_delay_ms=10):
        super().__init__(max_record_bytes=max_record_bytes)
        if type(max_attempts) is not int or not 1 <= max_attempts <= 10:
            raise ValueError('max_attempts must be in [1,10]')
        if not 0 <= lock_wait_ms <= 1000 or not 0 <= retry_delay_ms <= 1000:
            raise ValueError('lock/retry delay outside bounds')
        self._max_attempts = max_attempts
        self._lock_wait_s = lock_wait_ms / 1000
        self._retry_delay_s = retry_delay_ms / 1000
        self.last_scan_metrics = ScanMetrics()

    @contextmanager
    def _shared(self, source, holds):
        deadline = time.monotonic() + self._lock_wait_s
        while True:
            try:
                fcntl.flock(source, fcntl.LOCK_SH | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise _Retry('SOURCE_SHARED_LOCK_BUSY') from None
                time.sleep(min(0.001, remaining))
        start = time.perf_counter_ns()
        try:
            yield
        finally:
            holds.append((time.perf_counter_ns() - start) / 1e6)
            fcntl.flock(source, fcntl.LOCK_UN)

    @staticmethod
    def _named_stat(source, path):
        result = os.fstat(source.fileno())
        try:
            named = os.stat(path, follow_symlinks=False)
        except OSError:
            raise JournalError('SOURCE_CHANGED_OR_TRUNCATED') from None
        if not stat.S_ISREG(result.st_mode) or not stat.S_ISREG(named.st_mode):
            raise JournalError('SOURCE_NOT_REGULAR')
        if _signature(named) != _signature(result):
            raise JournalError('SOURCE_CHANGED_OR_TRUNCATED')
        return result

    @staticmethod
    def _check_anchor(st, guard, old):
        identity = (st.st_dev, st.st_ino)
        if old is not None and (identity != (old.device, old.inode)
                                or st.st_size < old.size):
            raise JournalError('SOURCE_CHANGED_OR_TRUNCATED')
        if guard['identity'] is not None and (
            identity != guard['identity'] or st.st_size < guard['size']
        ):
            raise JournalError('SOURCE_CHANGED_OR_TRUNCATED')
        if (guard['identity'] is not None and st.st_size == guard['size']
                and _signature(st) != guard['signature']):
            raise JournalError('SOURCE_CHANGED_DURING_COPY')
        guard['identity'], guard['size'] = identity, st.st_size
        guard['signature'] = _signature(st)

    def _scan(self, path, *, collect):
        path = os.path.abspath(os.fspath(path))
        old = self._cursor
        if old is not None and old.path != path:
            raise JournalError('SOURCE_CHANGED_OR_TRUNCATED')
        holds = []
        guard = {'identity': None, 'size': 0, 'signature': None}
        attempts = 0
        accepted = False
        started = time.perf_counter_ns()
        try:
            for attempts in range(1, self._max_attempts + 1):
                try:
                    batch = self._one_attempt(path, old, collect, guard, holds)
                except _Retry as exc:
                    if attempts == self._max_attempts:
                        raise JournalError('SOURCE_UNSTABLE_RETRY_EXHAUSTED') from exc
                    time.sleep(self._retry_delay_s)
                else:
                    accepted = True
                    return batch
            raise AssertionError('unreachable')
        finally:
            self.last_scan_metrics = ScanMetrics(
                attempts, max(0, attempts - 1), len(holds),
                max(holds, default=0.0), sum(holds),
                (time.perf_counter_ns() - started) / 1e6, accepted)

    def _one_attempt(self, path, old, collect, guard, holds):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise JournalError('SOURCE_NOT_REGULAR')
            with self._shared(source, holds):
                initial = self._named_stat(source, path)
                self._check_anchor(initial, guard, old)
            # No journal lock here. Read at most the captured end offset.
            size = initial.st_size
            prefix = old.size if old else 0
            digest = hashlib.sha256()
            remaining = prefix
            while remaining:
                block = source.read(min(_CHUNK, remaining))
                if not block:
                    raise JournalError('SOURCE_CHANGED_DURING_COPY')
                digest.update(block)
                remaining -= len(block)
            if old is not None and not hmac.compare_digest(
                    digest.hexdigest(), old.prefix_sha256):
                raise JournalError('SOURCE_PREFIX_REPLACED')
            sequence = old.sequence if old else 0
            previous = old.record_hash if old else None
            records = []
            decoded = 0
            remaining = size - prefix
            while remaining:
                raw = source.readline(min(self._max_record_bytes + 1, remaining))
                if not raw:
                    raise JournalError('SOURCE_CHANGED_DURING_COPY')
                if len(raw) > self._max_record_bytes:
                    raise JournalError('SOURCE_RECORD_TOO_LARGE')
                remaining -= len(raw)
                digest.update(raw)
                row = _decode(raw, sequence, previous)
                if row is not None:
                    sequence += 1
                    previous = row['record_hash']
                    decoded += 1
                    if collect:
                        records.append(row)
            # Prepare payload/digest OUTSIDE lock (tuple conversion can be big).
            cursor = Cursor(path, initial.st_dev, initial.st_ino, size,
                            digest.hexdigest(), sequence, previous)
            mode = 'COLD' if old is None else 'UNCHANGED' if size == prefix else 'APPEND'
            batch = VerifiedBatch(cursor, tuple(records), decoded, prefix,
                                  size - prefix, mode, bool(collect))
            with self._shared(source, holds):
                final = self._named_stat(source, path)
                self._check_anchor(final, guard, old)
                if _signature(initial) != _signature(final):
                    if final.st_size > size:
                        # Growth alone isn't proof of append-only integrity.
                        # Retry the whole bounded read; never return stale data.
                        raise _Retry('SOURCE_GREW_DURING_SCAN')
                    raise JournalError('SOURCE_CHANGED_DURING_COPY')
            return batch
