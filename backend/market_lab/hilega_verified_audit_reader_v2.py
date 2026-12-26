"""Qualification-only, read-only verified journal reader.

No worker integration. Each scan re-hashes EVERY previously accepted raw byte
under the journal's shared lock, including whitespace. Only new records are
decoded and chain-verified. A caller must acknowledge a batch AFTER durable
processing; discarding it leaves the accepted cursor unchanged.

Cold/append decoding occurs under the shared lock (unlike v1's off-lock
verification). Measure writer lock latency before any live integration.
"""
from dataclasses import dataclass
import fcntl
import hashlib
import hmac
import json
import os
import stat
from threading import Lock
from typing import Any

from .hilega_verified_audit_snapshot_v1 import JournalError, MAX_RECORD_BYTES

_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class Cursor:
    path: str
    device: int
    inode: int
    size: int
    prefix_sha256: str
    sequence: int
    record_hash: str | None


@dataclass(frozen=True)
class VerifiedBatch:
    cursor: Cursor
    records: tuple[dict[str, Any], ...]
    decoded_records: int
    verified_prefix_bytes: int
    new_bytes: int
    mode: str
    collected: bool


def _signature(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def _decode(raw, sequence, previous):
    if not raw.endswith(b'\n'):
        raise JournalError('SOURCE_JOURNAL_INCOMPLETE')
    if not raw.strip():
        return None
    try:
        row = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeError):
        raise JournalError('SOURCE_RECORD_INVALID') from None
    if (not isinstance(row, dict) or type(row.get('sequence')) is not int
            or row['sequence'] != sequence + 1 or row.get('previous_hash') != previous):
        raise JournalError('SOURCE_CHAIN_INVALID')
    core = {k: v for k, v in row.items() if k != 'record_hash'}
    hashed = hashlib.sha256(json.dumps(
        core, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
        default=str).encode()).hexdigest()
    if row.get('record_hash') != hashed:
        raise JournalError('SOURCE_CHAIN_INVALID')
    return row


class VerifiedAuditReader:
    """One independent, in-memory cursor; never trust metadata alone.

    collect=False is for verification/benchmarking ONLY: no records returned.
    The default collects the newly verified records; a cold scan may require
    substantial RAM. There is no total-byte cutoff; individual records remain
    bounded. No durable cursor is written or trusted across restarts.
    """

    def __init__(self, *, max_record_bytes=MAX_RECORD_BYTES):
        if type(max_record_bytes) is not int or max_record_bytes < 1:
            raise ValueError('max_record_bytes must be a positive integer')
        self._max_record_bytes = max_record_bytes
        self._cursor = None
        self._pending = None
        self._collection_mode = None
        self._lock = Lock()

    @property
    def cursor(self):
        return self._cursor

    def scan(self, path, *, collect=True):
        with self._lock:
            if self._pending is not None:
                raise RuntimeError('ACK_OR_DISCARD_PENDING_BATCH')
            if self._collection_mode is not None and self._collection_mode != bool(collect):
                raise RuntimeError('COLLECTION_MODE_CHANGED_RESTART_READER')
            batch = self._scan(path, collect=collect)
            self._pending = batch
            return batch

    def commit(self, batch):
        """Acknowledge a particular scan, after durable consumer processing."""
        with self._lock:
            if batch is not self._pending or batch is None:
                raise RuntimeError('INVALID_PENDING_BATCH')
            self._cursor = batch.cursor
            self._collection_mode = batch.collected
            self._pending = None

    def discard(self, batch):
        """Retry from the previous accepted position without consuming events."""
        with self._lock:
            if batch is not self._pending or batch is None:
                raise RuntimeError('INVALID_PENDING_BATCH')
            self._pending = None

    def _scan(self, path, *, collect):
        path = os.path.abspath(os.fspath(path))
        old = self._cursor
        if old is not None and old.path != path:
            raise JournalError('SOURCE_CHANGED_OR_TRUNCATED')
        # Nonblocking open avoids hanging on a FIFO before the regular-file check.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise JournalError('SOURCE_NOT_REGULAR')
            fcntl.flock(source, fcntl.LOCK_SH)
            try:
                initial = os.fstat(source.fileno())
                size = initial.st_size
                if old is not None and (
                    (initial.st_dev, initial.st_ino) != (old.device, old.inode)
                    or size < old.size
                ):
                    raise JournalError('SOURCE_CHANGED_OR_TRUNCATED')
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
                # A cooperative writer cannot mutate while we hold LOCK_SH.
                # Reject observed noncooperative metadata/path changes as well.
                final = os.fstat(source.fileno())
                try:
                    named = os.stat(path, follow_symlinks=False)
                except OSError:
                    raise JournalError('SOURCE_CHANGED_DURING_COPY') from None
                if (_signature(initial) != _signature(final)
                        or _signature(final) != _signature(named)):
                    raise JournalError('SOURCE_CHANGED_DURING_COPY')
                cursor = Cursor(path, initial.st_dev, initial.st_ino, size,
                                digest.hexdigest(), sequence, previous)
                mode = 'COLD' if old is None else 'UNCHANGED' if size == prefix else 'APPEND'
                return VerifiedBatch(cursor, tuple(records), decoded, prefix,
                                     size - prefix, mode, bool(collect))
            finally:
                fcntl.flock(source, fcntl.LOCK_UN)
