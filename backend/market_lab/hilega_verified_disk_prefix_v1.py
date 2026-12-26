"""Opt-in raw-prefix verification for the sealed worker's disk-backed sequence.

No persistent cache, no broker imports, no journal/cursor writes. The existing
snapshot factory remains the owner of each independently closeable sequence.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import threading

_SCOPE=ContextVar("hilega_verified_disk_prefix_cache",default=None)


class VerifiedDiskPrefix:
    """Verify every captured historical byte, canonically verify only appends.

    The prefix checkpoint is private to one pathname/process/thread/worker
    scope. Each call builds a new instance of the *installed* snapshot class
    using precisely its original raw record bytes. No live caller can mutate
    the cached history and no per-poll close can invalidate the checkpoint.
    """
    def __init__(self,path):
        self.path=str(Path(path).absolute())
        self.owner=(os.getpid(),threading.get_ident())
        self.identity=None
        self.size=0
        self.count=0
        self.tail=None
        self.digest=hashlib.sha256(b"").digest()
        self.limits=None
        self.invalid=False
        self.last_stats=None

    def read(self,snapshot_factory,blocked,*,max_bytes,max_record_bytes,max_count):
        if self.owner!=(os.getpid(),threading.get_ident()):
            raise blocked("SOURCE_CACHE_OWNER_CHANGED")
        if self.invalid:
            raise blocked("SOURCE_CACHE_REQUIRES_REVIEW")
        limits=(max_bytes,max_record_bytes,max_count)
        if self.limits is not None and limits!=self.limits:
            self.invalid=True
            raise blocked("SOURCE_CACHE_LIMITS_CHANGED")
        snapshot=snapshot_factory()
        try:
            with Path(self.path).open("rb") as source:
                fcntl.flock(source,fcntl.LOCK_SH)
                try:
                    initial=os.fstat(source.fileno())
                    identity=(initial.st_dev,initial.st_ino)
                    if not stat.S_ISREG(initial.st_mode):
                        raise blocked("SOURCE_CHANGED_OR_TRUNCATED")
                    if initial.st_size>max_bytes:
                        raise blocked("SOURCE_SNAPSHOT_RESOURCE_LIMIT")
                    if (self.identity is not None and identity!=self.identity) or initial.st_size<self.size:
                        raise blocked("SOURCE_CHANGED_OR_TRUNCATED")
                    digest=hashlib.sha256()
                    prefix_count=0
                    remaining=self.size
                    # Reconstruct the fresh private disk sequence from the
                    # exact old prefix, but do not reparse/rehash JSON objects.
                    # It is NEVER exposed unless the full prefix digest agrees.
                    while remaining:
                        raw=self._readline(source,remaining,max_record_bytes,blocked)
                        remaining-=len(raw);digest.update(raw)
                        if not raw.decode("utf-8").strip():
                            continue
                        if prefix_count>=max_count:
                            raise blocked("SOURCE_RECORD_COUNT_LIMIT")
                        prefix_count+=1
                        snapshot._append(raw)
                    if digest.digest()!=self.digest or prefix_count!=self.count:
                        raise blocked("SOURCE_CHAIN_INVALID")
                    remaining=initial.st_size-self.size
                    sequence=self.count
                    previous=self.tail
                    # Same validation/error behavior as the installed reader.
                    while remaining:
                        raw=self._readline(source,remaining,max_record_bytes,blocked)
                        remaining-=len(raw);digest.update(raw)
                        text=raw.decode("utf-8")
                        if not text.strip():
                            continue
                        if sequence>=max_count:
                            raise blocked("SOURCE_RECORD_COUNT_LIMIT")
                        row=json.loads(text)
                        sequence+=1
                        if not isinstance(row,dict) or row.get("sequence")!=sequence or row.get("previous_hash")!=previous:
                            raise blocked("SOURCE_CHAIN_INVALID")
                        core={k:v for k,v in row.items() if k!="record_hash"}
                        hashed=hashlib.sha256(json.dumps(core,sort_keys=True,separators=(",",":"),ensure_ascii=False,default=str).encode()).hexdigest()
                        if row.get("record_hash")!=hashed:
                            raise blocked("SOURCE_CHAIN_INVALID")
                        previous=hashed
                        snapshot._append(raw)
                    final=os.fstat(source.fileno())
                    current=Path(self.path).stat()
                    # Cooperating writers cannot append during the shared lock.
                    # Reject even noncooperating changes observed during capture.
                    if ((current.st_dev,current.st_ino)!=identity or
                        (final.st_size,final.st_mtime_ns,final.st_ctime_ns)!=
                        (initial.st_size,initial.st_mtime_ns,initial.st_ctime_ns)):
                        raise blocked("SOURCE_CHANGED_OR_TRUNCATED")
                finally:
                    fcntl.flock(source,fcntl.LOCK_UN)
            snapshot._data.flush()
            snapshot._index.flush()
            stats=dict(bytes_hashed=initial.st_size,previous_verified_bytes=self.size,
                       newly_verified_records=sequence-self.count,total_records=sequence)
            # Commit only after all validation and snapshot writes succeeded.
            self.identity=identity;self.size=initial.st_size;self.count=sequence
            self.tail=previous;self.digest=digest.digest();self.limits=limits
            self.last_stats=stats
            return snapshot
        except BaseException:
            self.invalid=True
            snapshot.close()
            raise

    @staticmethod
    def _readline(source,remaining,limit,blocked):
        raw=source.readline(min(remaining,limit+1))
        if not raw:
            raise blocked("SOURCE_CHANGED_OR_TRUNCATED")
        if len(raw)>limit:
            raise blocked("SOURCE_RECORD_TOO_LARGE")
        if not raw.endswith(b"\n"):
            raise blocked("SOURCE_JOURNAL_INCOMPLETE")
        return raw


@contextmanager
def verified_disk_prefix_cache(path):
    """Scope to one existing source-worker lease; never arm/restart anything."""
    cache=VerifiedDiskPrefix(path)
    token=_SCOPE.set(cache)
    try:
        yield cache
    finally:
        _SCOPE.reset(token)


def cached_disk_snapshot(path,snapshot_factory,blocked,*,max_bytes,max_record_bytes,max_count):
    """None means use the unchanged installed reader outside the exact scope."""
    cache=_SCOPE.get()
    if cache is None or cache.path!=str(Path(path).absolute()):
        return None
    return cache.read(snapshot_factory,blocked,max_bytes=max_bytes,
                      max_record_bytes=max_record_bytes,max_count=max_count)
