"""Read-only, current/previous IST session view of the independent forward watcher."""
import json
import math
import re
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

MODEL = "NIFTY_OIP002A_CEC_FORWARD_OBSERVATION_V1"
IDENTITY = "83e87febcad87cea0130dfd22e26598c39c5adc3ca579a4ad96389ec09b5d973"
VARIANTS = ("CEC-T60","CEC-TR40")
IST = ZoneInfo("Asia/Kolkata")

def view(root: Path, session_date=None, now=None):
    now = (now or datetime.now(IST)).astimezone(IST)
    day = session_date if session_date is not None else now.date().isoformat()
    if not isinstance(day,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",day) or date.fromisoformat(day)>now.date():
        raise ValueError("Invalid IST session date")
    historical = day != now.date().isoformat()
    base = dict(session=day,historical=historical,observation_only=True,broker_execution_enabled=False,
                available=False,full_session_verified=False,variants=list(VARIANTS),source="FORWARD_WATCHER")
    p = root / "data/live-observation/nifty-oi-cec-forward-v1" / f"session_{day}.json"
    try:
        if p.is_symlink() or p.parent.is_symlink(): return dict(base,status="INVALID_SOURCE")
        with p.open("rb") as f: raw=f.read(16*1024*1024+1)
        if len(raw)>16*1024*1024: return dict(base,status="SOURCE_TOO_LARGE")
        s=json.loads(raw,parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite")))
        if (s.get("model")!=MODEL or s.get("identity")!=IDENTITY or s.get("session")!=day
            or s.get("observation_only") is not True or s.get("broker_execution_enabled") is not False
            or s.get("recorded_live") is not True or s.get("full_session_verified") is not False
            or any(not isinstance(s.get(k),dict) or set(s[k])!=set(VARIANTS) for k in ("positions","trades","summary","unresolved"))
            or not isinstance(s.get("decisions"),dict) or not isinstance(s.get("gaps"),list)
            or any(not isinstance(s["unresolved"][v],list) or not isinstance(s["trades"][v],list) or not isinstance(s["summary"][v],dict)
                   or (s["positions"][v] is not None and not isinstance(s["positions"][v],dict)) for v in VARIANTS)
            or any(not isinstance(d,dict) or d.get("time")!=k or not k.startswith(day+"T") for k,d in s["decisions"].items())):
            return dict(base,status="INVALID_SOURCE")
        updated=datetime.fromisoformat(s["updated_at"])
        if updated.tzinfo is None or updated.astimezone(IST).date().isoformat()!=day:
            return dict(base,status="INVALID_SOURCE")
        age=(now-updated).total_seconds()
        if age<0 or not math.isfinite(age): return dict(base,status="INVALID_SOURCE")
        keys=("updated_at","started_at","restarts","last_poll_at","last_quote_received_at",
              "last_observation_id","positions","trades","unresolved","summary","decisions","pending","gaps","status")
        return dict(base,**{k:s.get(k) for k in keys},available=True,
                    stale=not historical and age>45,age_seconds=round(age,1))
    except FileNotFoundError: return dict(base,status="SESSION_NOT_RECORDED")
    except (OSError,ValueError,TypeError,KeyError,AttributeError): return dict(base,status="INVALID_SOURCE")
