"""Bounded, incremental UI-only journal index and lazy record views.

No changes to authoritative audit verification or strategy readers. Like the
original cache this assumes cooperative append-only journal writers; it is not
a cryptographic integrity verifier.
"""
from .hilega_active_strategy_v1 import effective_strategy
from collections import Counter, OrderedDict
from dataclasses import dataclass
from datetime import date
import json
import os
import stat
import threading
import time
from pathlib import Path
from fastapi import HTTPException

MAX_LINE = 16 * 1024 * 1024
MAX_INDEX_ROWS = 250_000
MAX_REGISTRY = 3
MAX_CACHE_BYTES = 6 * 1024 * 1024  # encoded size proxy, not heap size
MAX_CACHE_ENTRIES = 8
STATE_STAGES = frozenset(("DIRECTIONAL_DECISION", "DIRECTIONAL_LIVE_BOOTSTRAP", "DIRECTIONAL_SESSION_CUTOFF"))
TRADE_STAGES = frozenset(f"{side}_OPTION_SHADOW_{kind}" for side in ("BULLISH","BEARISH")
                         for kind in ("START","ENTRY_RETRY","UPDATE","EXIT","EXIT_RETRY","RECOVERY"))
RELEASE_STAGES = frozenset(("BULLISH_OPTION_MANUAL_RELEASE","BEARISH_OPTION_MANUAL_RELEASE"))

def _first_day(*values):
    for value in values:
        if isinstance(value,str) and len(value)>=10:
            return value[:10]
    return None

def _valid_day(value):
    if not isinstance(value,str) or len(value)<10:return None
    head=value[:10]
    try:return date.fromisoformat(head).isoformat() if len(head)==10 else None
    except ValueError:return None

@dataclass(frozen=True,slots=True)
class Ref:
    offset:int
    size:int
    stage:str
    directional:str|None
    milega:str|None
    candle:str|None
    any_dates:tuple
    latest_candle:str|None
    minute:str|None
    three_minute:str|None
    version:str|None

def metadata(row,offset,size):
    if not isinstance(row,dict):raise ValueError("INVALID_UI_JOURNAL_ROW")
    p=row.get("payload") or {}
    if not isinstance(p,dict):raise ValueError("INVALID_UI_JOURNAL_PAYLOAD")
    stage=row.get("stage")
    if stage is not None and not isinstance(stage,str):raise ValueError("INVALID_UI_STAGE")
    directional=_first_day(p.get("session_date"),p.get("bar_timestamp"),p.get("signal_bar"),row.get("checkpoint"),row.get("event_time"))
    milega=next((str(x)[:10] for x in (row.get("checkpoint"),row.get("event_time"),row.get("bar_timestamp"),row.get("signal_bar"),p.get("checkpoint"),p.get("event_time"),p.get("bar_timestamp"),p.get("signal_bar")) if len(str(x or ""))>=10 and str(x)[4:5]=="-" and str(x)[7:8]=="-"),None)
    # _timestamp returns the first string, including invalid strings.
    ts=next((x for x in (p.get("bar_timestamp"),p.get("signal_bar"),row.get("checkpoint")) if isinstance(x,str)),None)
    candle=_valid_day(ts)
    dates=tuple(sorted({d for x in (p.get("decision_timestamp"),p.get("bar_timestamp"),row.get("checkpoint"),p.get("completed_at")) if (d:=_valid_day(x))}))
    latest=max((d for d in (candle,_valid_day(p.get("last_completed_bar")),_valid_day(p.get("cutoff_timestamp"))) if d),default=None)
    return Ref(offset,size,stage,directional,milega,candle,dates,latest,_first_day(p.get("minute_timestamp")),
               _valid_day(p.get("decision_timestamp")) if p.get("decision_interval_minutes")==3 else None,
               p.get("strategy_version") if stage in ("DIRECTIONAL_DECISION","DIRECTIONAL_MANUAL_EXIT_RESET") else None)

def _signature(s):return (s.st_dev,s.st_ino)
def _stamp(s):return (s.st_mtime_ns,s.st_ctime_ns)

class JournalCache:
    def __init__(self,path,start=True):
        self.path=Path(path);self.lock=threading.RLock()
        self.refs=[];self.offset=0;self.identity=None;self.stamp=None;self.anchor=b""
        self.ready=False;self.error=None;self.revision=0;self.bytes_read=0
        self.dashboard=None;self.dashboard_revision=-1;self.dashboard_scan_revision=-1;self.want_dashboard=False
        self.trade_refs={};self.release_refs=[];self.decoded=OrderedDict();self.cached_bytes=0
        self.closed=threading.Event()
        if start:
            threading.Thread(target=self.run,daemon=True,name='hilega-ui-journal-index').start()

    def _reset(self):
        self.refs=[];self.offset=0;self.identity=None;self.stamp=None;self.anchor=b""
        self.ready=False;self.revision+=1
        self.dashboard=None;self.dashboard_revision=-1;self.dashboard_scan_revision=-1
        self.trade_refs={};self.release_refs=[];self.decoded.clear();self.cached_bytes=0

    def _open(self):
        f=os.fdopen(os.open(self.path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb")
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            f.close();raise ValueError("UI_JOURNAL_NOT_REGULAR")
        return f

    def _check(self,f,s):
        if self.identity is not None:
            if _signature(s)!=self.identity or s.st_size<self.offset:
                raise ValueError("UI_JOURNAL_REPLACED_OR_TRUNCATED")
            if s.st_size==self.offset and self.stamp!=_stamp(s):raise ValueError("UI_JOURNAL_REWRITTEN")
            if self.anchor:
                f.seek(self.offset-len(self.anchor))
                if f.read(len(self.anchor))!=self.anchor:raise ValueError("UI_JOURNAL_BOUNDARY_CHANGED")

    def _check_after(self,f,s,end):
        after=os.fstat(f.fileno());named=self.path.lstat()
        if _signature(named)!=_signature(s) or _signature(after)!=_signature(s) or after.st_size<end:
            raise ValueError("UI_JOURNAL_CHANGED_DURING_READ")
        if after.st_size==s.st_size and _stamp(after)!=_stamp(s):
            raise ValueError("UI_JOURNAL_REWRITTEN_DURING_READ")

    def _trade(self,row,ref):
        stage=ref.stage
        if stage in RELEASE_STAGES:
            self.release_refs.append(ref);return
        if stage not in TRADE_STAGES:return
        p=row.get("payload") or {}
        signal=p.get("signal_bar")
        if not signal:return
        group=self.trade_refs.setdefault((stage.split("_",1)[0],signal,p.get("strategy_version") or "LEGACY_UNVERSIONED"),{})
        group.setdefault("first",ref)  # preserve stable tie ordering in the original projector
        kind=stage.split("_OPTION_SHADOW_",1)[1];status=p.get("status")
        if status=="ACTIVE" and kind in ("START","ENTRY_RETRY","UPDATE"):
            group.setdefault("entry",ref);group["active"]=ref
        if status=="CLOSED":
            if kind=="RECOVERY":group["recovery"]=ref
            if kind in ("EXIT","EXIT_RETRY","RECOVERY"):group["closed"]=ref
        if status=="PENDING_EXACT_EXIT" and kind in ("EXIT","EXIT_RETRY"):group["pending"]=ref
        if status not in ("ACTIVE","CLOSED","PENDING_EXACT_EXIT"):group["failure"]=ref

    def refresh(self):
        with self.lock:
            try:
                f=self._open()
            except FileNotFoundError:
                if self.identity is not None: 
                    self._reset();self.error="UI_JOURNAL_REMOVED";return
                self.ready=True;self.error=None;return
            try:
                with f:
                    s=os.fstat(f.fileno());self._check(f,s)
                    f.seek(self.offset);start=self.offset;batch=[]
                    while f.tell()<s.st_size and f.tell()-start<8*1024*1024:
                        pos=f.tell()
                        raw=f.readline(min(MAX_LINE+1,s.st_size-pos))
                        if len(raw)>MAX_LINE:raise ValueError("UI_RECORD_TOO_LARGE")
                        if not raw or not raw.endswith(b"\n"):
                            f.seek(pos);break
                        if raw.strip():
                            row=json.loads(raw)
                            ref=metadata(row,pos,len(raw));batch.append(ref);self._trade(row,ref)
                        self.bytes_read+=len(raw)
                    end=f.tell();self._check_after(f,s,end)
                    if len(self.refs)+len(batch)>MAX_INDEX_ROWS:raise ValueError("UI_INDEX_LIMIT")
                    f.seek(max(0,end-4096));self.anchor=f.read(min(4096,end))
                    self.identity=_signature(s);self.stamp=_stamp(s)
                    self.refs.extend(batch);self.offset=end
                    if batch:self.revision+=1
                    # Never expose an incomplete cold snapshot; preserve the last
                    # complete prefix during a cooperative partial append.
                    self.ready=end>=s.st_size or self.ready
                    self.error=None
            except Exception as exc:
                self._reset();self.error=type(exc).__name__
                raise

    def _unavailable(self,code):
        return HTTPException(503,dict(code=code,error=self.error,read_bytes=self.offset),headers={'Retry-After':'2'})

    def snapshot(self):
        if not self.ready or self.error:raise self._unavailable("UI_AUDIT_CACHE_WARMING_OR_ERROR")
        if self.identity is not None:
            try:
                with self._open() as f:self._check(f,os.fstat(f.fileno()))
            except Exception as exc:
                self._reset();self.error=type(exc).__name__
                raise self._unavailable("UI_AUDIT_CACHE_WARMING_OR_ERROR") from None
        return self.refs  # callers hold lock; never expose to API clients

    def _load(self,refs):
        refs=tuple(refs)
        if not refs:return []
        # Recheck identity even on cache hits. No exclusive/shared writer lock.
        try:
            with self._open() as f:
                s=os.fstat(f.fileno());self._check(f,s)
                existing=self.decoded.get(refs)
                if existing is not None:
                    self.decoded.move_to_end(refs);self._check_after(f,s,self.offset)
                    return list(existing[0])
                rows=[];size=0
                for ref in refs:
                    f.seek(ref.offset);raw=f.read(ref.size)
                    if len(raw)!=ref.size or not raw.endswith(b"\n"):raise ValueError("UI_RECORD_CHANGED")
                    row=json.loads(raw)
                    if metadata(row,ref.offset,ref.size)!=ref:raise ValueError("UI_RECORD_METADATA_CHANGED")
                    rows.append(row);size+=ref.size
                self._check_after(f,s,self.offset)
                if size<=MAX_CACHE_BYTES:
                    while self.decoded and (self.cached_bytes+size>MAX_CACHE_BYTES or len(self.decoded)>=MAX_CACHE_ENTRIES):
                        _,(_,n)=self.decoded.popitem(last=False);self.cached_bytes-=n
                    self.decoded[refs]=(rows,size);self.cached_bytes+=size
                return list(rows)
        except Exception as exc:
            self._reset();self.error=type(exc).__name__
            raise self._unavailable("UI_AUDIT_CACHE_WARMING_OR_ERROR") from None

    def select(self,*,stages=None,day=None,field="directional",days=None,limit=None):
        with self.lock:
            refs=self.snapshot()
            allowed=set(days) if days is not None else ({day} if day is not None else None)
            selected=[r for r in refs if (stages is None or r.stage in stages) and
                      (allowed is None or (bool(allowed.intersection(r.any_dates)) if field=="any_dates" else getattr(r,field) in allowed))]
            if limit is not None:selected=selected[-limit:]
            return self._load(selected)

    def read(self):return self.select()
    def read_recent(self,keep=2):
        with self.lock:
            refs=self.snapshot()
            days=sorted({r.milega for r in refs if r.milega},reverse=True)[:keep]
            return self._load([r for r in refs if not days or r.milega in days])

    def latest_candle_session(self):
        with self.lock:return max((r.latest_candle for r in self.snapshot() if r.latest_candle),default=None)

    def has_three_minute(self,day,selected_version):
        with self.lock:
            return any(r.three_minute==day and
                       (selected_version is None or r.stage not in ("DIRECTIONAL_DECISION","DIRECTIONAL_MANUAL_EXIT_RESET") or r.version==selected_version)
                       for r in self.snapshot())

    def status_bundle(self,today,worker_session):
        with self.lock:
            refs=self.snapshot()
            saved=next((r for r in reversed(refs) if r.stage in STATE_STAGES),None)
            session=worker_session or (saved.directional if saved else None)
            selected=[r for r in refs if r.stage in STATE_STAGES and r.directional==today
                      or r is saved
                      or (session is not None and r.directional==session) and
                      (r.stage in STATE_STAGES or r.stage in TRADE_STAGES or r.stage in RELEASE_STAGES
                       or "_OPTION_SHADOW_" in (r.stage or ""))
                      or (session is None and
                          (r.stage=="DIRECTIONAL_LIVE_BOOTSTRAP" or (r.stage or "").endswith("_OPTION_SHADOW_BOOTSTRAP_RESTORE")))]
            return self._load(selected),dict(Counter(r.stage for r in refs))

    def refresh_dashboard(self):
        with self.lock:
            if not self.want_dashboard or not self.ready or self.error or self.dashboard_scan_revision==self.revision:return
            refs=tuple(sorted(set(self.release_refs).union(*(set(g.values()) for g in self.trade_refs.values())),key=lambda r:r.offset))
            if self.dashboard is not None and self.dashboard_revision==refs:
                self.dashboard_scan_revision=self.revision;return
            from .hilega_directional_trade_dashboard_v1 import project_directional_shadow_dashboard
            value=project_directional_shadow_dashboard(self._load(refs))
            self.dashboard=value;self.dashboard_revision=refs;self.dashboard_scan_revision=self.revision

    def read_dashboard(self):
        with self.lock:
            self.want_dashboard=True
            if not self.ready or self.error or self.dashboard is None:
                raise self._unavailable("UI_TRADE_CACHE_WARMING_OR_ERROR")
            # Ensure replacement/truncation cannot return a stale projection.
            if self.identity is not None:
                try:
                    with self._open() as f:self._check(f,os.fstat(f.fileno()))
                except Exception as exc:
                    self._reset();self.error=type(exc).__name__
                    raise self._unavailable("UI_TRADE_CACHE_WARMING_OR_ERROR") from None
            return self.dashboard

    def run(self):
        while not self.closed.is_set():
            try:self.refresh();self.refresh_dashboard()
            except Exception as exc:
                with self.lock:self.error=type(exc).__name__
            self.closed.wait(.25 if self.ready else .1)

_registry=OrderedDict();_lock=threading.Lock()
def entry(path):
    key=str(Path(path).absolute())
    with _lock:
        if key not in _registry:
            # Do not grow one worker and decoded cache per arbitrary historical path.
            if len(_registry)>=MAX_REGISTRY:
                _,old=_registry.popitem(last=False);old.closed.set()
            _registry[key]=JournalCache(key)
        _registry.move_to_end(key)
        return _registry[key]
def read_rows(path):return entry(path).read()
def read_selected(path,**kwargs):return entry(path).select(**kwargs)
def read_dashboard(path):
    value=entry(path).read_dashboard()
    if effective_strategy(os.getenv("LIVE_SHADOW_STRATEGY", "")).strip().upper()=="HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT":
        from datetime import datetime
        from .domain import IST
        from .hilega_combined_policy_v1 import VERSION
        from .hilega_three_minute_v1.lifecycle_view import current_view
        return current_view(value,datetime.now(IST).date().isoformat(),VERSION)
    return value
