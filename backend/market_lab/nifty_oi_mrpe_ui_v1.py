"""Read-only MRPE projection for the existing OI API; no worker imports or writes."""
from datetime import date,datetime
from pathlib import Path
import json
from zoneinfo import ZoneInfo

MODEL="NIFTY_MRPE_FORWARD_V1"
IST=ZoneInfo("Asia/Kolkata")
ROOT=Path.home()/".local/state/nifty-oi-mrpe-v1"
MAX_BYTES=8*1024*1024

def stamp(v):
    t=datetime.fromisoformat(v)
    if t.utcoffset() is None:raise ValueError("NAIVE_TIMESTAMP")
    return t

def view(session_date=None,*,root=ROOT,now=None):
    now=now or datetime.now(IST);today=now.astimezone(IST).date().isoformat()
    day=today if session_date is None else session_date
    if date.fromisoformat(day).isoformat()!=day or day>today:raise ValueError("INVALID_SESSION")
    def unavailable(reason):
        return dict(model=MODEL,session=day,status=reason,available=False,fresh=False,regime="UNAVAILABLE",
            observation_only=True,broker_execution_enabled=False,patterns=[],positions={},trades={},decisions={})
    p=root/f"status_{day}.json"
    try:
        if p.is_symlink() or not p.is_file():return unavailable("NO_RECORDED_EVIDENCE")
        with p.open("rb") as f:raw=f.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:return unavailable("PROJECTION_TOO_LARGE")
        s=json.loads(raw,parse_constant=lambda _: (_ for _ in ()).throw(ValueError("NONFINITE")))
        if (s.get("model"),s.get("session"),s.get("observation_only"),s.get("broker_execution_enabled"))!=(MODEL,day,True,False):
            return unavailable("UNSAFE_OR_WRONG_SESSION")
        if not isinstance(s.get("patterns"),list) or not isinstance(s.get("positions"),dict) or not isinstance(s.get("trades"),dict):return unavailable("INVALID_PROJECTION")
        age=(now-stamp(s["updated_at"])).total_seconds()
        quote_age=(now-stamp(s["last_quote_received_at"])).total_seconds() if s.get("last_quote_received_at") else None
        historical=session_date is not None or day!=today
        fresh=not historical and 0<=age<=15 and quote_age is not None and 0<=quote_age<=25 and s.get("fresh") is True
        if not fresh:
            if historical:s["status"]="HISTORICAL_RECORDED"
            elif not 0<=age<=15:s["status"]="WORKER_STALE"
            elif s.get("fresh") is True:s["status"]="QUOTE_STALE"
            s["regime"]="UNAVAILABLE"
            s["patterns"]=[dict(x,active=False,stage=0,state="HISTORICAL_RECORDED" if historical else "EVIDENCE_UNAVAILABLE",
                attempts=[dict(a,status="RECORDED_ONLY" if a.get("status")=="ACTIVE" else a.get("status")) for a in x.get("attempts",[])]) for x in s["patterns"]]
        s.update(available=True,fresh=fresh,historical=historical,worker_age_seconds=round(age,2),quote_age_seconds=round(quote_age,2) if quote_age is not None else None)
        return s
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return unavailable("INVALID_PROJECTION")
