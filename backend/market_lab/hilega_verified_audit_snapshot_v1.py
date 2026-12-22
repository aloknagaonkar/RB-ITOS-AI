"""Bounded locked byte snapshot, then full chain verification off the writer lock."""
from contextlib import contextmanager
from contextvars import ContextVar
import fcntl
import gc
import hashlib
import json
import os
import pickle
import stat
import tempfile
import threading

MAX_SNAPSHOT_BYTES=1024*1024*1024
MAX_RECORD_BYTES=16*1024*1024

class JournalError(ValueError):pass


def _verified_rows(snapshot, max_record_bytes, *, count=0, previous=None):
    """One canonical validator for cold, append and uncached verification."""
    while True:
        raw=snapshot.readline(max_record_bytes+1)
        if not raw:break
        if len(raw)>max_record_bytes:raise JournalError('SOURCE_RECORD_TOO_LARGE')
        if not raw.endswith(b'\n'):raise JournalError('SOURCE_JOURNAL_INCOMPLETE')
        if not raw.strip():continue
        try:row=json.loads(raw.decode('utf-8'))
        except (ValueError,UnicodeError):raise JournalError('SOURCE_RECORD_INVALID') from None
        if (not isinstance(row,dict) or type(row.get('sequence')) is not int
            or row['sequence']!=count+1 or row.get('previous_hash')!=previous):
            raise JournalError('SOURCE_CHAIN_INVALID')
        core={k:v for k,v in row.items() if k!='record_hash'}
        hashed=hashlib.sha256(json.dumps(core,sort_keys=True,separators=(',',':'),ensure_ascii=False,default=str).encode()).hexdigest()
        if row.get('record_hash')!=hashed:raise JournalError('SOURCE_CHAIN_INVALID')
        count+=1;previous=hashed
        yield row


_CACHE = ContextVar('hilega_verified_audit_cache', default=None)

def verified_snapshot(path, *, max_bytes=MAX_SNAPSHOT_BYTES,
                      max_record_bytes=MAX_RECORD_BYTES, after_copy=None):
    cache=_CACHE.get()
    if (cache is not None and cache.matches(path, max_bytes, max_record_bytes)):
        return cache.read(after_copy=after_copy)
    with tempfile.TemporaryFile(mode='w+b') as snapshot:
        with open(path,'rb') as source:
            fcntl.flock(source,fcntl.LOCK_SH)
            try:
                if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                    raise JournalError('SOURCE_NOT_REGULAR')
                size=os.fstat(source.fileno()).st_size
                if size>max_bytes:raise JournalError('SOURCE_JOURNAL_TOO_LARGE')
                remaining=size
                while remaining:
                    block=source.read(min(1024*1024,remaining))
                    if not block:raise JournalError('SOURCE_CHANGED_DURING_COPY')
                    snapshot.write(block);remaining-=len(block)
            finally:fcntl.flock(source,fcntl.LOCK_UN)
        if after_copy is not None:after_copy()
        snapshot.seek(0)
        return list(_verified_rows(snapshot, max_record_bytes))


class VerifiedSnapshotCache:
    """Process-local, opt-in cache of exact verified bytes; never trust stat/mtime.

    Each call hashes ALL previously verified bytes under the cooperative shared
    writer lock. Only the captured new suffix needs JSON/hash-chain validation.
    Private serialized batches are generated exclusively from validated JSON
    records, never loaded from a file/network; fresh lists/dicts are returned
    on each read. No callers can accidentally mutate a prior cached record.
    A cold start always verifies the complete journal. No persistent checkpoint.
    """
    def __init__(self, path, *, max_bytes=MAX_SNAPSHOT_BYTES,
                 max_record_bytes=MAX_RECORD_BYTES, max_cache_bytes=MAX_SNAPSHOT_BYTES):
        self.path=os.path.abspath(path)
        self.max_bytes=max_bytes
        self.max_record_bytes=max_record_bytes
        self.max_cache_bytes=max_cache_bytes
        self._owner=(os.getpid(),threading.get_ident())
        self._identity=None
        self._size=0
        self._fingerprint=hashlib.sha256(b'').digest()
        self._last=None
        self._count=0
        self._batches=()
        self._cached_bytes=0
        self._invalid=False
        self.last_stats=None

    def matches(self,path,max_bytes,max_record_bytes):
        return (os.path.abspath(path)==self.path and max_bytes==self.max_bytes
                and max_record_bytes==self.max_record_bytes)

    @staticmethod
    def _identity_of(info):
        return info.st_dev,info.st_ino

    @staticmethod
    def _read_exact(source,count,digest,target=None):
        while count:
            block=source.read(min(1024*1024,count))
            if not block:raise JournalError('SOURCE_CHANGED_DURING_COPY')
            digest.update(block)
            if target is not None:target.write(block)
            count-=len(block)

    def _capture(self,suffix):
        with open(self.path,'rb') as source:
            fcntl.flock(source,fcntl.LOCK_SH)
            try:
                info=os.fstat(source.fileno())
                if not stat.S_ISREG(info.st_mode):raise JournalError('SOURCE_NOT_REGULAR')
                identity=self._identity_of(info);size=info.st_size
                if size>self.max_bytes:raise JournalError('SOURCE_JOURNAL_TOO_LARGE')
                if self._identity is not None and identity!=self._identity:
                    raise JournalError('SOURCE_IDENTITY_CHANGED')
                if size<self._size:raise JournalError('SOURCE_TRUNCATED')
                digest=hashlib.sha256()
                self._read_exact(source,self._size,digest)
                if digest.digest()!=self._fingerprint:
                    raise JournalError('SOURCE_PREFIX_REPLACED')
                self._read_exact(source,size-self._size,digest,suffix)
                after=os.fstat(source.fileno())
                if (self._identity_of(os.stat(self.path))!=identity
                    or (after.st_size,after.st_mtime_ns,after.st_ctime_ns)!=
                        (size,info.st_mtime_ns,info.st_ctime_ns)):
                    raise JournalError('SOURCE_CHANGED_DURING_COPY')
                return identity,size,digest.digest()
            finally:fcntl.flock(source,fcntl.LOCK_UN)

    def read(self, *, after_copy=None):
        if self._owner!=(os.getpid(),threading.get_ident()):
            raise JournalError('SOURCE_CACHE_OWNER_CHANGED')
        if self._invalid:raise JournalError('SOURCE_CACHE_REQUIRES_REVIEW')
        try:
            with tempfile.TemporaryFile(mode='w+b') as suffix:
                identity,size,fingerprint=self._capture(suffix)
                if after_copy is not None:after_copy()
                suffix.seek(0)
                new=list(_verified_rows(suffix,self.max_record_bytes,
                                        count=self._count,previous=self._last))
            # Materialize untouched historical records from private, immutable
            # process-owned bytes. Deserialization input is never user-supplied
            # pickle: it is produced below solely from canonical JSON objects.
            records=[]
            # JSON-derived objects are acyclic. Avoid repeated cycle-collector
            # traversals while reconstructing the large, fresh record graph.
            # This scope is synchronous and process-local; restore the exact
            # prior GC state even if reconstruction fails.
            gc_was_enabled=gc.isenabled()
            if gc_was_enabled:gc.disable()
            try:
                for batch in self._batches:records.extend(pickle.loads(batch))
            finally:
                if gc_was_enabled:gc.enable()
            if len(records)!=self._count:raise JournalError('SOURCE_CACHE_INVALID')
            batches=[];cached_bytes=self._cached_bytes
            for start in range(0,len(new),512):
                batch=pickle.dumps(new[start:start+512],protocol=pickle.HIGHEST_PROTOCOL)
                cached_bytes+=len(batch)
                if cached_bytes>self.max_cache_bytes:
                    raise JournalError('SOURCE_CACHE_TOO_LARGE')
                batches.append(batch)
            records.extend(new)
            stats=dict(previous_verified_bytes=self._size,bytes_hashed=size,
                       newly_verified_records=len(new),total_records=len(records),
                       cache_bytes=cached_bytes)
            # Publish cache state ONLY after the entire candidate succeeds.
            self._identity=identity;self._size=size;self._fingerprint=fingerprint
            if new:self._last=new[-1]['record_hash']
            self._count=len(records);self._batches+=tuple(batches)
            self._cached_bytes=cached_bytes;self.last_stats=stats
            return records
        except Exception:
            # No retry/fallback on an integrity failure inside a worker scope.
            # The existing source/worker exception path pauses/fails closed.
            self._invalid=True
            raise


@contextmanager
def verified_snapshot_cache(path, **limits):
    """Explicitly scope one cache to an approved source-worker polling loop.

    All other uses keep complete verification; different paths or bounds never
    inherit this cache. Exiting restores the previous context, and the caller
    must not persist or share a cache across worker/session leases.
    """
    cache=VerifiedSnapshotCache(path,**limits)
    token=_CACHE.set(cache)
    try:yield cache
    finally:_CACHE.reset(token)
