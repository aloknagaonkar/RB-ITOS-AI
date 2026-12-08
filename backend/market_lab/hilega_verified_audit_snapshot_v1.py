"""Bounded locked byte snapshot, then full chain verification off the writer lock."""
import fcntl
import hashlib
import json
import os
import stat
import tempfile

MAX_SNAPSHOT_BYTES=1024*1024*1024
MAX_RECORD_BYTES=16*1024*1024

class JournalError(ValueError):pass

def verified_snapshot(path, *, max_bytes=MAX_SNAPSHOT_BYTES,
                      max_record_bytes=MAX_RECORD_BYTES, after_copy=None):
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
        records=[];previous=None
        while True:
            raw=snapshot.readline(max_record_bytes+1)
            if not raw:break
            if len(raw)>max_record_bytes:raise JournalError('SOURCE_RECORD_TOO_LARGE')
            if not raw.endswith(b'\n'):raise JournalError('SOURCE_JOURNAL_INCOMPLETE')
            if not raw.strip():continue
            try:row=json.loads(raw.decode('utf-8'))
            except (ValueError,UnicodeError):raise JournalError('SOURCE_RECORD_INVALID') from None
            if (not isinstance(row,dict) or type(row.get('sequence')) is not int
                or row['sequence']!=len(records)+1 or row.get('previous_hash')!=previous):
                raise JournalError('SOURCE_CHAIN_INVALID')
            core={k:v for k,v in row.items() if k!='record_hash'}
            hashed=hashlib.sha256(json.dumps(core,sort_keys=True,separators=(',',':'),ensure_ascii=False,default=str).encode()).hexdigest()
            if row.get('record_hash')!=hashed:raise JournalError('SOURCE_CHAIN_INVALID')
            previous=hashed;records.append(row)
        return records
