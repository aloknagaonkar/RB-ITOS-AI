"""Read-only dated D15 shadow projection on the existing OI API."""
from datetime import date,datetime,timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import json

MODEL="NIFTY_OI_D15_FORWARD_V1"
POLICY="FCW_D15_2|LADDER|NONE"
IST=ZoneInfo("Asia/Kolkata")
ROOT=Path.home()/".local/state/nifty-oi-d15-forward-v1"
def view(session_date=None,*,root=ROOT,now=None):
    now=now or datetime.now(IST);today=now.astimezone(IST).date().isoformat();day=session_date or today
    if date.fromisoformat(day).isoformat()!=day or day>today:raise ValueError("INVALID_SESSION")
    def unavailable(reason):
        return dict(model=MODEL,policy=POLICY,session=day,status=reason,available=False,fresh=False,
                    observation_only=True,broker_execution_enabled=False,positions={},trades=[],decisions={},shifts=[])
    p=root/f"session_{day}.json"
    try:
        if p.is_symlink() or not p.is_file():return unavailable("NO_RECORDED_EVIDENCE")
        with p.open("rb") as f:raw=f.read(8*1024*1024+1)
        if len(raw)>8*1024*1024:return unavailable("PROJECTION_TOO_LARGE")
        s=json.loads(raw,parse_constant=lambda v:(_ for _ in ()).throw(ValueError("NONFINITE")))
        if (s["model"],s["policy"],s["session"],s["observation_only"],s["broker_execution_enabled"])!=(MODEL,POLICY,day,True,False):return unavailable("UNSAFE_STATE")
        led=s["ledger"];be=led.get("row_f_be30_shadow",{})
        if set(led["positions"])!={"E","F"}:return unavailable("INVALID_LEDGER")
        age=(now-datetime.fromisoformat(s["updated_at"])).total_seconds()
        qa=(now-datetime.fromisoformat(s["last_quote_received_at"])).total_seconds() if s["last_quote_received_at"] else None
        replay=session_date is not None
        last=next((d for _,d in sorted(s["decisions"].items(),reverse=True)),None)
        fresh=not replay and 0<=age<=15 and qa is not None and 0<=qa<=25 and s["status"]=="OBSERVING" and last is not None and last["status"]=="EVALUATED" and now<datetime.fromisoformat(last["time"])+timedelta(minutes=4)
        return dict(model=MODEL,policy=POLICY,session=day,status="HISTORICAL_RECORDED" if replay else "WORKER_STALE" if not 0<=age<=15 else s["status"],
                    available=True,fresh=fresh,observation_only=True,broker_execution_enabled=False,opening_base=s["opening_base"],basket=s["basket"],
                    positions={**led["positions"],"BE30":be.get("position")},trades=led["trades"]+be.get("trades",[]),decisions=s["decisions"],
                    latest=last,shifts=s["shifts"],gaps=s["gaps"],worker_age_seconds=round(age,2),quote_age_seconds=qa)
    except (OSError,ValueError,KeyError,TypeError,AttributeError):return unavailable("INVALID_PROJECTION")
