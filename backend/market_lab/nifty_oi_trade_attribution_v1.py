"""Read-only entry attribution. Match recorded admission and original observation; no strategy writes."""
from contextlib import closing
from datetime import date, datetime
import json
import math
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

IST=ZoneInfo("Asia/Kolkata")
MODEL="NIFTY_OI_TRADE_ATTRIBUTION_V1"
def num(x):
    return type(x) in (float,int) and math.isfinite(x)
def close(a,b):
    return num(a) and num(b) and abs(a-b)<1e-6
def stamp(s):
    d=datetime.fromisoformat(s)
    if d.tzinfo is None:raise ValueError("naive time")
    return d.astimezone(IST)
def dayof(s):return stamp(s).date().isoformat()
def cleanwall(w):
    if not isinstance(w,dict) or not num(w.get("strike")):return None
    return {k:w.get(k) for k in ("strike","oi","change","status","role")}
def read_rows(root,day):
    for p in (root/"data"/f"nifty_three_strike_history_{day}.json",root/"data/nifty_three_strike_history.json"):
        if p.is_file() and not p.is_symlink():
            s=json.loads(p.read_text())
            if s.get("date")==day and isinstance(s.get("rows"),list):
                return sorted(s["rows"],key=lambda r:stamp(r["time"]))
    return []
def get_snapshot(root,day,ident):
    p=root/"data/lab.db"
    if not p.is_file() or p.is_symlink():return None
    with closing(sqlite3.connect(p.resolve().as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
        db.execute("PRAGMA query_only=ON")
        r=db.execute("SELECT recorded_at,snapshot FROM observations WHERE session_date=? AND id=?",(day,ident)).fetchone()
        return (stamp(r[0]),json.loads(r[1])) if r else None
def legacy_entry(root,day,p,d,rows,svc,variant):
    """Reconstruct retry from the same locked base/earlier rows; verify all price identities.
    If unavailable, use only direction + immutable original stop from the admitted
    reversal ledger as explicitly rule-derived context, not recorded wall OI.
    """
    ident=p["observation_id"];cut=stamp(d["time"]);entered=stamp(p["entry_at"])
    side=p["side"];bull=side=="CE"
    if side not in ("CE","PE") or type(ident) is not int or ident<=0 or p.get("variant")!=variant or dayof(p["entry_at"])!=day or cut.date().isoformat()!=day or not 0<=(entered-cut).total_seconds()<=60:return None
    if d.get("observation_id")!=ident or "eligibility_reason" not in d or d.get("eligibility_reason") is not None:return None
    admission=d.get("status") if variant=="row_f_be30_shadow" else d.get("statuses",{}).get(variant)
    if admission!="ENTRY_MODELED":return None
    if not all(num(p.get(k)) for k in ("entry_spot","entry_ltp","stop","target","strike")):return None
    body=p.get("body")
    if not isinstance(body,dict) or not num(body.get("open")) or not num(body.get("close")) or not (body["close"]>body["open"] if bull else body["close"]<body["open"]) or stamp(body["candle_end"])!=cut:return None
    level=p["stop"]+(20 if bull else -20)
    distance=abs(p["entry_spot"]-level)
    if not (0<=distance<=20 and (p["entry_spot"]>=level if bull else p["entry_spot"]<=level)):return None
    pattern="Farsh Bounce" if bull else "Chhat Rejection"
    out=dict(trade_id=p["trade_id"],session=day,observation_id=ident,entry_time=p["entry_at"],entry_spot=p["entry_spot"],entry_price=p["entry_ltp"],
        side=side,strike=p["strike"],expiry=p["expiry"],pattern=pattern,wall_type="FARSH" if bull else "CHHAT",wall_level=level,wall_distance=round(distance,4),
        source="RULE_DERIVED_FROM_RECORDED_ENTRY",signal_time=d["time"],body=body,quadrants=p.get("quadrants"),
        original_stop=p["stop"],target=p["target"],wall=None,signal=None,pcr=None,net_oi=None,
        admission="ENTRY_MODELED",reason="Recorded reversal admission + original 20-point wall stop; wall OI not independently recovered.")
    # An exact original row can be used, or reconstruct the retry using its own raw quote.
    slots=[r for r in rows if stamp(r["time"])==cut]
    if len(slots)!=1:return out
    original=slots[0]
    try:
        if original["observation_id"]==ident:
            row=original;source="MATCHED_ENTRY_SNAPSHOT"
        else:
            hit=get_snapshot(root,day,ident)
            if hit is None:return out
            rec,snap=hit
            if (snap.get("provider")!="upstox" or snap.get("underlying")!=svc.UNDERLYING or snap.get("expiry")!=p["expiry"] or original.get("expiry")!=p["expiry"] or stamp(snap["received_at"])!=entered or not entered<=rec or not 0<=(rec-cut).total_seconds()<=60):return out
            earlier=[r for r in rows if stamp(r["time"])<cut]
            if any(stamp(r["observed_at"])>entered for r in earlier):return out
            row=svc.make_row(snap,ident,entered,original["base"],earlier);source="RECONSTRUCTED_EXACT_RETRY"
        ri=row["recommendations"]["ITM"];wall=svc.wall_at(row,"support" if bull else "resistance")
        if (row["observation_id"]!=ident or stamp(row["observed_at"])!=entered or row["expiry"]!=p["expiry"] or not close(row["spot"],p["entry_spot"])
            or ri["side"]!=side or not all(close(ri[k],p[v]) for k,v in (("strike","strike"),("ltp","entry_ltp"),("stop","stop"),("target","target")))
            or ri["reason"].split(":")[0].strip()!=pattern or ri["action"]!=("BUY CALL (CE)" if bull else "BUY PUT (PE)") or not wall or not close(wall["strike"],level)):return out
        # The matched decision row provides original OI and Cricket; never use today's moving wall.
        out.update(source=source,wall=cleanwall(wall),signal=row.get("signal"),pcr=row.get("pcr"),net_oi=row.get("difference"),reason=ri["reason"],
            gates={k:row.get("market_commentary",{}).get(k) for k in ("gate_1_level","gate_2_signal","gate_3_oi_reaction")})
    except (KeyError,ValueError,TypeError,AttributeError,sqlite3.Error,OSError):pass
    return out

def forward_entry(day,p,d,v,cec):
    k="entry_observation_id" if cec else "observation_id";ident=p[k]
    expected="OIP-002A" if cec else "OIP-001";side="CE" if cec else "PE"
    if p.get("pattern")!=expected or p.get("modeled") is not True or p.get("side")!=side or type(ident) is not int or ident<=0:return None
    if cec and p.get("variant")!=v or not cec and p.get("model")!=v:return None
    if dayof(p["entry_time"])!=day or dayof(p["signal_time"])!=day or stamp(p["signal_time"])!=stamp(d["time"]) or d.get("observation_id")!=ident or d.get("admission",{}).get(v)!="ENTRY_MODELED":return None
    if not close(p["entry_spot"],d.get("spot")):return None
    wall=p.get("wall") if cec else p.get("context_wall_strike")
    if not num(wall) or wall<=0:return None
    wall_evidence=None
    if cec:
        w=cleanwall(d.get("wall"))
        if not w or not close(w["strike"],wall):return None
        wall_evidence=w
    else:
        ctx=d.get("quadrants",{}).get("PE",{})
        if not close(ctx.get("previous_wall_strike"),wall):return None
        wall_evidence=p.get("wall_evidence")
    return dict(trade_id=day+"-"+(v if cec else "OIP001")+"-"+str(ident),session=day,observation_id=ident,
        entry_time=p["entry_time"],entry_spot=p["entry_spot"],entry_price=p.get("entry_ltp"),side=side,strike=p["strike"],expiry=p["expiry"],
        pattern="Pre-Chhat Toota (CEC)" if cec else "Pre-Farsh Toota (FEC)",wall_type="CHHAT" if cec else "FARSH",wall_level=wall,
        wall_distance=round(abs(wall-p["entry_spot"]),4),source="RECORDED_ENTRY_DECISION",wall=wall_evidence,
        signal_time=d["time"],signal=d.get("signal"),pcr=d.get("pcr"),net_oi=d.get("net_oi"),body=d.get("body"),gates=d.get("gates"),
        quadrants=d.get("quadrants"),wall_persistence=d.get("wall_persistence"),flow_changes=d.get("flow_changes"),
        trigger_level=d.get("previous",{}).get("high") if cec else p.get("trigger_level"),
        trigger_kind="Prior candle high" if cec else "Prior candle low",original_stop=p["entry_spot"]-30 if cec else p.get("stop"),
        target=p["entry_spot"]+60 if cec and v=="CEC-T60" else None,admission="ENTRY_MODELED",reason=d.get("setups",{}).get(v,{}).get("reason"))

def view(root,session_date=None,now=None):
    from . import nifty_three_strike_oi_service_v1 as svc
    from . import nifty_oi_row_f_shadow_v1 as sh
    from .nifty_oi_fec_forward_ui_v1 import view as fec
    from .nifty_oi_cec_forward_ui_v1 import view as cec
    now=(now or datetime.now(IST)).astimezone(IST)
    day=session_date or now.date().isoformat()
    if date.fromisoformat(day).isoformat()!=day or date.fromisoformat(day)>now.date():raise ValueError("invalid session")
    out=dict(model=MODEL,session=day,observation_only=True,broker_execution_enabled=False,entries={})
    entries=out["entries"]
    def add(a):
        if a and a["trade_id"] not in entries:entries[a["trade_id"]]=a
    try:rows=read_rows(root,day)
    except (OSError,ValueError,TypeError,KeyError):rows=[]
    try:
        s=sh.read_state(day,root=root/"data/live-observation/nifty-three-strike-oi")
        if s and s.get("observation_only") is True:
            overlay=s.get("row_f_be30_shadow") or {}
            for v in ("E","F","row_f_be30_shadow"):
                isbe=v=="row_f_be30_shadow"
                ps=[p for p in (overlay.get("trades",[]) if isbe else s["trades"]) if p.get("variant")==v]
                p=overlay.get("position") if isbe else s["positions"].get(v)
                if p:ps.append(p)
                decisions=overlay.get("decisions",[]) if isbe else s["decisions"]
                for p in ps:
                    try:
                        if p["trade_id"]!=f"{day}-{v}-{p['observation_id']}":continue
                        ds=[d for d in decisions if d.get("observation_id")==p["observation_id"]]
                        if len(ds)==1:add(legacy_entry(root,day,p,ds[0],rows,svc,v))
                    except (ValueError,TypeError,KeyError,AttributeError):continue
    except (OSError,ValueError,TypeError,KeyError,AttributeError):pass
    for fn,iscec in ((fec,False),(cec,True)):
        try:
            s=fn(root,day,now)
            if not s.get("available") or s.get("observation_only") is not True or s.get("broker_execution_enabled") is not False:continue
            for v in s["variants"]:
                ps=list(s["trades"][v]);p=s["positions"][v]
                if p:ps.append(p)
                for p in ps:
                    try:
                        d=s["decisions"].get(p["signal_time"])
                        if d:add(forward_entry(day,p,d,v,iscec))
                    except (ValueError,TypeError,KeyError,AttributeError):continue
        except (OSError,ValueError,TypeError,KeyError,AttributeError):pass
    return out
