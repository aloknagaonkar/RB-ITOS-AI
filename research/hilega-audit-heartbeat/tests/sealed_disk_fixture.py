"""Synthetic disk sequence plus the observed verifier/poll interface.

The small disk class is a fixture, NOT the undisclosed installed class.
Exact installed class definitions are qualified by benchmark_sealed_disk.py
after checking the real manifest and all file fingerprints.
"""
FIXTURE = r'''
from contextlib import contextmanager
from collections.abc import Sequence
from contextvars import ContextVar as _PollContextVar
from datetime import datetime
from pathlib import Path
import fcntl,hashlib,json,os,operator,struct,tempfile
SOURCE_SNAPSHOT_MAX_BYTES = 2 * 1024 * 1024 * 1024
SOURCE_RECORD_MAX_BYTES = 8 * 1024 * 1024
SOURCE_RECORD_MAX_COUNT = 1_000_000
_POLL_SNAPSHOT = _PollContextVar('hilega_verified_poll_snapshot', default=None)

class _VerifiedSourceRecords(Sequence):
    def __init__(self):
        self._data=tempfile.TemporaryFile()
        self._index=tempfile.TemporaryFile()
        self._count=0
    def _append(self,raw):
        self._index.write(struct.pack(">QQ",self._data.tell(),len(raw)))
        self._data.write(raw)
        self._count+=1
    def __len__(self):
        return self._count
    def __getitem__(self,item):
        if isinstance(item,slice):
            return [self[i] for i in range(*item.indices(self._count))]
        i=operator.index(item)
        if i<0:i+=self._count
        if not 0<=i<self._count:raise IndexError(i)
        self._index.seek(i*16)
        at,size=struct.unpack(">QQ",self._index.read(16))
        self._data.seek(at)
        return json.loads(self._data.read(size))
    def close(self):
        self._data.close()
        self._index.close()

def _read_verified_records(path):
    """Validate the complete locked source prefix before exposing any records.

    Returns a disk-backed sequence, never a partially verified generator. Does
    not modify source files, cursors, databases, strategy or execution policy.
    """
    path = Path(path)
    snapshot = _VerifiedSourceRecords()
    try:
        with path.open('rb') as source:
            fcntl.flock(source, fcntl.LOCK_SH)
            try:
                initial = os.fstat(source.fileno())
                if initial.st_size > SOURCE_SNAPSHOT_MAX_BYTES:
                    raise Blocked('SOURCE_SNAPSHOT_RESOURCE_LIMIT')
                remaining = initial.st_size
                previous = None
                sequence = 0
                while remaining:
                    raw = source.readline(min(remaining, SOURCE_RECORD_MAX_BYTES + 1))
                    if not raw:
                        raise Blocked('SOURCE_CHANGED_OR_TRUNCATED')
                    remaining -= len(raw)
                    if len(raw) > SOURCE_RECORD_MAX_BYTES:
                        raise Blocked('SOURCE_RECORD_TOO_LARGE')
                    if not raw.endswith(b'\n'):
                        raise Blocked('SOURCE_JOURNAL_INCOMPLETE')
                    text = raw.decode('utf-8')
                    if not text.strip():
                        continue
                    if sequence >= SOURCE_RECORD_MAX_COUNT:
                        raise Blocked('SOURCE_RECORD_COUNT_LIMIT')
                    row = json.loads(text)
                    sequence += 1
                    if not isinstance(row, dict) or row.get('sequence') != sequence or row.get('previous_hash') != previous:
                        raise Blocked('SOURCE_CHAIN_INVALID')
                    core = {k: v for k, v in row.items() if k != 'record_hash'}
                    hashed = hashlib.sha256(json.dumps(core, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str).encode()).hexdigest()
                    if row.get('record_hash') != hashed:
                        raise Blocked('SOURCE_CHAIN_INVALID')
                    previous = hashed
                    snapshot._append(raw)
                final = os.fstat(source.fileno())
                current = path.stat()
                if final.st_size < initial.st_size or (current.st_dev, current.st_ino) != (initial.st_dev, initial.st_ino):
                    raise Blocked('SOURCE_CHANGED_OR_TRUNCATED')
            finally:
                fcntl.flock(source, fcntl.LOCK_UN)
        snapshot._data.flush()
        snapshot._index.flush()
        return snapshot
    except BaseException:
        snapshot.close()
        raise

@contextmanager
def verified_poll_scope(path):
    identity = str(Path(path).absolute())
    current = _POLL_SNAPSHOT.get()
    if current is not None and current[0] == identity:
        yield current[1]
        return
    snapshot = _read_verified_records(path)
    token = _POLL_SNAPSHOT.set((identity, snapshot))
    try:
        yield snapshot
    finally:
        _POLL_SNAPSHOT.reset(token)
        snapshot.close()

def verified_records(path):
    current = _POLL_SNAPSHOT.get()
    if current is not None and current[0] == str(Path(path).absolute()):
        return current[1]
    return _read_verified_records(path)
'''
