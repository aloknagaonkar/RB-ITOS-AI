"""Qualification-only append-safe bounded prefix verification.

A stable stat signature permits the V2.1 fast path. If the file grows, take an
independent RAM snapshot of the captured prefix under a bounded shared lock;
hash it outside that lock and compare against the off-lock parse. This is an
atomic prefix observation for cooperative journal writers, not a metadata-only
assumption of append-only behavior. No temporary disk files are created.

RAM and capture time are bounded, fail closed when exceeded. Individual read
syscalls/scheduling cannot be hard deadline guaranteed. No live integration.
"""
from contextlib import contextmanager
import hashlib
import hmac
import mmap
import os
import stat
import time

from .hilega_verified_audit_snapshot_v1 import JournalError
from .hilega_verified_audit_reader_v2 import Cursor, VerifiedBatch, _decode, _signature, _CHUNK
from .hilega_verified_audit_reader_v2_1 import VerifiedAuditReaderV21

_CAPTURE_CHUNK = 4 * 1024 * 1024


class VerifiedAuditReaderV22(VerifiedAuditReaderV21):
    """Accept a verified bounded prefix, leave later appends for next scan.

    max_capture_bytes is a memory guard for the growth path only. It is
    deliberately configurable; large or slow captures need separate qualification.
    The acknowledged cursor is not advanced until consumer commit().
    """

    def __init__(self, *, max_capture_bytes=512 * 1024**2,
                 capture_budget_ms=130, **kwargs):
        super().__init__(**kwargs)
        if type(max_capture_bytes) is not int or max_capture_bytes < 1:
            raise ValueError('positive max_capture_bytes required')
        if not 0 < capture_budget_ms <= 150:
            raise ValueError('capture budget must be in (0,150] ms')
        self._max_capture_bytes = max_capture_bytes
        self._capture_budget_ms = capture_budget_ms

    @contextmanager
    def _prefix_buffer(self, size):
        if size > self._max_capture_bytes:
            raise JournalError('SOURCE_PREFIX_CAPTURE_MEMORY_LIMIT')
        # Anonymous memory, not a temp file. Touch pages before taking the lock
        # to reduce page-fault/allocator work in the writer exclusion window.
        try:
            buf = mmap.mmap(-1, size)
        except (OSError, OverflowError, MemoryError):
            raise JournalError('SOURCE_PREFIX_CAPTURE_ALLOCATION_FAILED') from None
        try:
            for offset in range(0, size, mmap.PAGESIZE):
                buf[offset] = 0
            yield buf
        finally:
            buf.close()

    def _capture_prefix_digest(self, source, path, initial, guard, old, holds):
        size = initial.st_size
        if size == 0:
            # Empty prefix has the same digest for every extension.
            return hashlib.sha256().hexdigest()
        with self._prefix_buffer(size) as buf:
            with memoryview(buf) as view:
                with self._shared(source, holds):
                    start = time.perf_counter_ns()
                    before = self._named_stat(source, path)
                    self._check_anchor(before, guard, old)
                    if before.st_size < size:
                        raise JournalError('SOURCE_CHANGED_OR_TRUNCATED')
                    offset = 0
                    while offset < size:
                        if (time.perf_counter_ns() - start) / 1e6 > self._capture_budget_ms:
                            raise JournalError('SOURCE_PREFIX_CAPTURE_BUDGET_EXCEEDED')
                        end = min(offset + _CAPTURE_CHUNK, size)
                        with view[offset:end] as dest:
                            count = os.preadv(source.fileno(), [dest], offset)
                        if count <= 0:
                            raise JournalError('SOURCE_CHANGED_DURING_COPY')
                        offset += count
                    after = self._named_stat(source, path)
                    if _signature(before) != _signature(after):
                        raise JournalError('SOURCE_CHANGED_DURING_COPY')
                    if (time.perf_counter_ns() - start) / 1e6 > self._capture_budget_ms:
                        raise JournalError('SOURCE_PREFIX_CAPTURE_BUDGET_EXCEEDED')
                # Digest comparison outside writer exclusion window.
                return hashlib.sha256(view).hexdigest()

    def _one_attempt(self, path, old, collect, guard, holds):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise JournalError('SOURCE_NOT_REGULAR')
            with self._shared(source, holds):
                initial = self._named_stat(source, path)
                self._check_anchor(initial, guard, old)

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

            verified_digest = digest.hexdigest()
            cursor = Cursor(path, initial.st_dev, initial.st_ino, size,
                            verified_digest, sequence, previous)
            mode = 'COLD' if old is None else 'UNCHANGED' if size == prefix else 'APPEND'
            batch = VerifiedBatch(cursor, tuple(records), decoded, prefix,
                                  size - prefix, mode, bool(collect))
            with self._shared(source, holds):
                final = self._named_stat(source, path)
                self._check_anchor(final, guard, old)
                stable = _signature(initial) == _signature(final)
                if not stable and final.st_size <= size:
                    raise JournalError('SOURCE_CHANGED_DURING_COPY')
            if not stable:
                # Growth might hide a rewrite. Confirm ALL captured bytes from
                # an independent source observation, not just metadata/chain tip.
                captured_digest = self._capture_prefix_digest(
                    source, path, initial, guard, old, holds)
                if not hmac.compare_digest(captured_digest, verified_digest):
                    raise JournalError('SOURCE_PREFIX_REPLACED')
            # Linearization point is the final stable stat (unchanged case) or
            # atomic RAM prefix snapshot (growth case). Mutations after that
            # point are checked on the next scan, like V1 snapshot semantics.
            return batch
