"""Read-only projection of persistent forward-shadow ledgers. No strategy or feed controls."""
from datetime import datetime, date, time, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from contextlib import closing
from collections import OrderedDict
import json
import math
import os
import sqlite3
import stat
import threading
import time as clock

IST = ZoneInfo("Asia/Kolkata")
LOT = 65
BE30 = "row_f_be30_shadow"
BE30_ROUTE = "Row F BE30"
ROUTES = ("Row E", "Row F", BE30_ROUTE, "HILEGA Normal", "HILEGA Old In-Zone", "HILEGA Route Unavailable")
VERSION = "rsi-two-route-1.5.0-3m-entry-window-symmetric-old"
PRIMARY = "HILEGA_LIVE_SHADOW_ROUTE_EXITS_PLUS_E08_20_20"
MAX_AGE = 120
_LOCK = threading.Lock()
_CACHE = OrderedDict()
_MFE = OrderedDict()

def iso(v):
    if not isinstance(v, str): return None
    try:
        t = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return t.astimezone(IST) if t.tzinfo else None
    except ValueError:
        return None

def num(v):
    if isinstance(v, bool) or not isinstance(v, (str, int, float)): return None
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (ValueError, OverflowError):
        return None

def fmt(v):
    return round(v, 2) if v is not None else None

def timeval(v):
    t = iso(v)
    return t.isoformat() if t else None

def fresh(v, now, age):
    t = iso(v)
    return t is not None and t.date() == now.date() and 0 <= (now-t).total_seconds() <= age

def delta(a, b, sign=1):
    return fmt(sign*(a-b)) if a is not None and b is not None else None

def read(path, limit=8*1024*1024):
    if path.is_symlink() or not path.is_file() or path.stat().st_size>limit:
        raise ValueError("SOURCE_UNAVAILABLE")
    with path.open("rb") as f:
        raw=f.read(limit+1)
    if len(raw)>limit: raise ValueError("SOURCE_TOO_LARGE")
    body=json.loads(raw)
    if not isinstance(body, dict): raise ValueError("SOURCE_INVALID")
    return body

def row_state(root, day):
    p=root/"data/live-observation/nifty-three-strike-oi"/f"row_f_shadow_{day}.json"
    if not p.exists(): return None
    s=read(p)
    if (s.get("model")!="NIFTY_ROW_F_FORWARD_SHADOW_V1" or s.get("session")!=day
        or s.get("broker_execution_enabled") is not False or s.get("observation_only") is not True
        or set(s["positions"])!={"E","F"} or not isinstance(s["trades"],list)):
        raise ValueError("ROW_STATE_INVALID")
    return s

def hilega_state(root, day, now):
    # Same fixed, private report bindings as the existing audit API.
    p=root/"config/hilega-e08-combined-live-view.json"
    cfg=read(p,4096) if p.exists() else {}
    if cfg.get("session")!=day:
        p=p.with_name(f"hilega-e08-combined-live-view-{day}.json")
        if not p.exists(): return None
        cfg=read(p,4096)
    if (cfg.get("session")!=day or cfg.get("profile")!="20/20"
        or cfg.get("model")!="HILEGA_E08_COMBINED_LIVE_VIEW_V1"):
        raise ValueError("HILEGA_POINTER_INVALID")
    report=Path(cfg["report_directory"])
    if (not report.is_absolute() or report.parent!=Path.home()
        or not report.name.startswith("e08-20-20-live-validation.")
        or any(p.is_symlink() for p in (report,*report.parents))):
        raise ValueError("HILEGA_REPORT_INVALID")
    st=report.stat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.getuid() or stat.S_IMODE(st.st_mode)&0o077:
        raise ValueError("HILEGA_REPORT_NOT_PRIVATE")
    s=read(report/"STATUS.json",4*1024*1024)
    if (s.get("session")!=day or s.get("observation_only") is not True
        or s.get("validation_only") is not True or s.get("broker_execution_enabled") is not False
        or s.get("native_owner_mutation") is not False):
        raise ValueError("HILEGA_STATUS_UNSAFE")
    m=s["models"]["combined-20-20"]
    if (m.get("execution_enabled") is not False or m.get("broker_orders_sent") is not False
        or m.get("trailing_enabled") is not True or m.get("session_date")!=day
        or m["e08_configuration"]["activation_points"]!=20
        or m["e08_configuration"]["trailing_distance_points"]!=20):
        raise ValueError("HILEGA_PROFILE_INVALID")
    if s.get("strategy_mode")!=PRIMARY or cfg.get("strategy_mode")!=PRIMARY:
        return None
    if s.get("strategy_version")!=VERSION:
        return None  # do not relabel v1.4 or pool it into v1.5
    if s.get("strategy_id")!="RSI_TWO_ROUTE_CONFIRMED_MIDPOINT" or s.get("primary_profile")!="20/20" or s.get("entry_policy_unchanged") is not True or s.get("legacy_exits_retained") is not True:
        raise ValueError("HILEGA_CONTRACT_INVALID")
    return s,m

def row_quote(snapshot, t):
    if snapshot.get("expiry")!=t["expiry"]: return None
    entries=[c for c in snapshot.get("catalog",[]) if c.get("strike")==t["strike"] and c.get("side")==t["side"]]
    if len(entries)!=1 or (t.get("contract_key") is not None and entries[0]["key"]!=t["contract_key"]): return None
    qs=[q for q in snapshot.get("quotes",[]) if q.get("key")==entries[0]["key"]]
    if len(qs)!=1: return None
    v=num(qs[0].get("ltp"))
    return v if v is not None and v>0 else None

def spot(snapshot):
    # Same PCR source semantics as the strategy, no provider fetch.
    raw=snapshot.get("raw",{}).get("chain",{}).get("data",[])
    vals={num(r.get("underlying_spot_price")) for r in raw if isinstance(r,dict)}
    v=next(iter(vals)) if len(vals)==1 and None not in vals else num(snapshot.get("spot"))
    return v if v is not None and v>0 else None

def snapshot_ok(s):
    return s.get("provider")=="upstox" and s.get("underlying")=="NSE_INDEX|Nifty 50"

def cached_option_marks(root, trades, now):
    """Use only already-subscribed exact contracts; never request a subscription."""
    path=root/"data/live-observation/hilega-strike-observation-v1/active-live-quotes.json"
    try:
        s=read(path,256*1024)
        if (s.get("observation_only") is not True or s.get("orders_enabled") is not False
            or s.get("stream_connected") is not True or not fresh(s.get("generated_at"),now,10)):
            return {}
        result={}
        for t in trades:
            leg=t.get("quadrants",{}).get("traded",{})
            key=leg.get("key")
            if t.get("contract_key") is not None and key!=t["contract_key"]: continue
            q=s["quotes"].get(key)
            if (not q or q.get("instrument_key")!=key or leg.get("strike")!=t["strike"]
                or leg.get("side")!=t["side"] or q.get("expiry")!=t["expiry"]
                or q.get("timestamp_basis")!="UPSTOX_FEED_MESSAGE_TIME"
                or not fresh(q.get("feed_timestamp"),now,10)
                or iso(q["feed_timestamp"])<iso(t["entry_at"])):
                continue
            value=num(q.get("ltp"))
            if value is not None and value>0:
                result[t["trade_id"]]=(value,q["feed_timestamp"])
        return result
    except (OSError,ValueError,KeyError,TypeError):return {}

def pcr_telemetry(root, day, trades, now):
    """One latest cached PCR row plus bounded incremental MFE scan per open trade.
    No full-table scans; historical views never read live prices.
    """
    if not trades or day!=now.date().isoformat() or not market_open(now): return {}
    db=root/"data/lab.db"
    if not db.is_file(): return {}
    result={}
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True,timeout=0.5)) as c:
        c.execute("PRAGMA query_only=ON")
        row=c.execute("SELECT id,snapshot FROM observations INDEXED BY ix_observations_session_date_id WHERE session_date=? ORDER BY id DESC LIMIT 1",(day,)).fetchone()
        if not row: return {}
        latest_id,raw=row
        latest=json.loads(raw)
        valid=snapshot_ok(latest) and fresh(latest.get("received_at"),now,MAX_AGE)
        for t in trades:
            key=(str(db),day,t["trade_id"])
            cursor,peak,complete=_MFE.get(key,(t["observation_id"],0.,True))
            # At most 64 rows per trade per cache cycle; a cold start may catch up.
            records=c.execute("SELECT id,snapshot FROM observations INDEXED BY ix_observations_session_date_id WHERE session_date=? AND id>? AND id<=? ORDER BY id LIMIT 64",(day,cursor,latest_id)).fetchall()
            for ident,body in records:
                x=json.loads(body);cursor=ident
                at=iso(x.get("received_at")); entry=iso(t["entry_at"])
                if not (snapshot_ok(x) and at and entry and entry<=at<=now): continue
                v=spot(x)
                if v is not None: peak=max(peak,(1 if t["side"]=="CE" else -1)*(v-float(t["entry_spot"])))
            _MFE[key]=(cursor,peak,cursor>=latest_id)
            _MFE.move_to_end(key)
            while len(_MFE)>32: _MFE.popitem(last=False)
            after_entry=valid and latest_id>=t["observation_id"] and iso(latest["received_at"])>=iso(t["entry_at"])
            result[t["trade_id"]]=dict(ltp=row_quote(latest,t) if after_entry else None,
                spot=spot(latest) if after_entry else None,at=latest.get("received_at") if after_entry else None,
                mfe=fmt(peak),mfe_complete=cursor>=latest_id)
    return result

def market_open(now):
    # No claim of live telemetry outside standard session or known weekend.
    return now.weekday()<5 and time(9,15)<=now.time()<time(15,30)

def base(t, day, route, basis, version, entry, entry_spot):
    side=t.get("side")
    if side not in ("CE","PE"): raise ValueError("INVALID_SIDE")
    if not isinstance(t.get("trade_id"),str) or not t["trade_id"].startswith(day): raise ValueError("TRADE_ID_DATE_MISMATCH")
    at=timeval(entry)
    if at and iso(at).date().isoformat()!=day: raise ValueError("ENTRY_DATE_MISMATCH")
    return dict(trade_id=t["trade_id"],session_date=day,strategy_route=route,strategy_version=version,
        pricing_basis=basis,side=side,contract="NIFTY 50 spot" if basis=="SPOT_MODEL" else f"NIFTY {t['strike']} {side} · {t['expiry']}",
        quadrant_badge=(t.get("quadrants",{}).get("traded",{}).get("quadrant") if basis=="OPTION_PREMIUM" else None),
        entry_time=at,entry_price=num(t.get("entry_ltp") if basis=="OPTION_PREMIUM" else t.get("entry_price")),
        entry_spot=num(entry_spot))

def completed(b, at, price, reason, points):
    if at and (not iso(at) or iso(at).date().isoformat()!=b["session_date"]): raise ValueError("EXIT_DATE_MISMATCH")
    price=num(price); points=num(points)
    # No invented prices for unpriced manual or missing-option exits.
    if price is None or b["entry_price"] is None: points=None
    return dict(b,status="COMPLETED",exit_time=at,exit_price=price,exit_reason=reason,
        points_earned=fmt(points),realized_pnl_inr=fmt(points*LOT) if points is not None else None)

def active(b, now, mark, live_spot, at, stop, target, peak, armed, mfe_complete, feed_status):
    sign=1 if b["side"]=="CE" else -1
    basis=b["pricing_basis"]
    p=delta(mark,b["entry_price"],1 if basis=="OPTION_PREMIUM" else sign)
    entry=iso(b["entry_time"])
    duration=(now-entry).total_seconds()/60 if entry and now>=entry and b["session_date"]==now.date().isoformat() else None
    return dict(b,status="OPEN",live_ltp=mark,live_spot=live_spot,feed_updated_at=timeval(at),
        feed_age_seconds=fmt((now-iso(at)).total_seconds()) if iso(at) else None,feed_status=feed_status,
        hold_duration_min=fmt(duration),sl_or_trail_level=stop,trail_armed=armed,target_level=target,
        distance_to_sl_pts=delta(live_spot,stop,sign),distance_to_target_pts=delta(target,live_spot,sign),
        peak_mfe_pts=peak,mfe_complete=mfe_complete,unrealized_points=p,unrealized_pnl_inr=fmt(p*LOT) if p is not None else None)

def be30_projection(root, day, now, s):
    """Read the independent persisted overlay, never infer entries from Row F."""
    if s is None or BE30 not in s:
        return [], [], "NO_RECORDED_SESSION" if s is None else "NOT_RECORDED", {}
    overlay=s[BE30]
    if (not isinstance(overlay,dict) or overlay.get("variant")!=BE30
        or overlay.get("observation_only") is not True or overlay.get("broker_execution_enabled") is not False
        or not isinstance(overlay.get("trades"),list) or not isinstance(overlay.get("decisions"),list)
        or "position" not in overlay):
        raise ValueError("BE30_STATE_INVALID")
    def bbase(t):
        if (not isinstance(t,dict) or t.get("variant")!=BE30
            or not isinstance(t.get("trade_id"),str) or not t["trade_id"].startswith(day+"-"+BE30+"-")
            or type(t.get("be_armed")) is not bool
            or not iso(t.get("entry_at")) or not iso(t.get("last_spot_at"))
            or (t["be_armed"] and not iso(t.get("be_armed_at")))
            or (not t["be_armed"] and t.get("be_armed_at") is not None)):
            raise ValueError("BE30_POSITION_INVALID")
        if t["be_armed"] and not iso(t["entry_at"])<=iso(t["be_armed_at"])<=iso(t["last_spot_at"]):
            raise ValueError("BE30_ARM_TIME_INVALID")
        b=base(t,day,BE30_ROUTE,"OPTION_PREMIUM","Row F BE30 forward shadow",t["entry_at"],t["entry_spot"])
        if any(num(t.get(k)) is None for k in ("entry_spot","entry_ltp","stop","target")):
            raise ValueError("BE30_PRICE_INVALID")
        return dict(b,be_armed=t["be_armed"],be_armed_at=timeval(t.get("be_armed_at")),
                    be_activation_points=30,be_observed_at=timeval(t.get("last_spot_at")))
    a=[];c=[]
    for t in overlay["trades"]:
        b=bbase(t)
        price=num(t.get("exit_ltp"))
        c.append(completed(b,timeval(t.get("exit_at")),price,t.get("exit_reason"),delta(price,b["entry_price"])))
    t=overlay["position"]
    if t is not None:
        b=bbase(t)
        if not any(x["trade_id"]==b["trade_id"] for x in c):
            try: marks=pcr_telemetry(root,day,[t],now)
            except (OSError,ValueError,KeyError,TypeError,sqlite3.Error): marks={}
            ws=cached_option_marks(root,[t],now) if day==now.date().isoformat() and market_open(now) else {}
            v=marks.get(t["trade_id"],{})
            quote=ws.get(t["trade_id"])
            mark,at=quote if quote else (v.get("ltp"),v.get("at"))
            if quote and v.get("at"): at=min(at,v["at"],key=iso)
            # The active stop is the persisted entry spot only once the engine arms.
            stop=b["entry_spot"] if t["be_armed"] else num(t["stop"])
            a.append(active(b,now,mark,v.get("spot"),at,stop,num(t["target"]),v.get("mfe"),t["be_armed"],v.get("mfe_complete",False),"FRESH_WS_OPTION_CACHE" if quote else "FRESH_PCR_CACHE" if mark is not None else "UNAVAILABLE_OR_HISTORICAL"))
    decision=overlay["decisions"][-1] if overlay["decisions"] else {}
    if not isinstance(decision,dict): raise ValueError("BE30_DECISION_INVALID")
    return a,c,"AVAILABLE",dict(last_decision=decision.get("status"),last_decision_at=timeval(decision.get("time")),
                               eligibility_reason=decision.get("eligibility_reason"))

def project(root, day, now):
    opened=[]; closed=[]; sources={}; s=None; be30_status={}
    try:
        s=row_state(root,day)
        sources["row_e_f"]="AVAILABLE" if s else "NO_RECORDED_SESSION"
        if s:
            row_open=[t for t in s["positions"].values() if t]
            try: marks=pcr_telemetry(root,day,row_open,now)
            except (OSError,ValueError,KeyError,TypeError,sqlite3.Error): marks={}
            ws=cached_option_marks(root,row_open,now) if day==now.date().isoformat() and market_open(now) else {}
            a=[];c=[]
            for t in row_open:
                if t.get("variant") not in ("E","F"): raise ValueError("INVALID_VARIANT")
                b=base(t,day,"Row "+t["variant"],"OPTION_PREMIUM","Row E/F forward shadow",t["entry_at"],t["entry_spot"])
                v=marks.get(t["trade_id"],{})
                quote=ws.get(t["trade_id"])
                mark,at=quote if quote else (v.get("ltp"),v.get("at"))
                if quote and v.get("at"): at=min(at,v["at"],key=iso)
                a.append(active(b,now,mark,v.get("spot"),at,num(t["stop"]),num(t["target"]),v.get("mfe"),None,v.get("mfe_complete",False),"FRESH_WS_OPTION_CACHE" if quote else "FRESH_PCR_CACHE" if mark is not None else "UNAVAILABLE_OR_HISTORICAL"))
            for t in s["trades"]:
                if t.get("variant") not in ("E","F"): raise ValueError("INVALID_VARIANT")
                b=base(t,day,"Row "+t["variant"],"OPTION_PREMIUM","Row E/F forward shadow",t["entry_at"],t["entry_spot"])
                price=num(t.get("exit_ltp"))
                c.append(completed(b,timeval(t.get("exit_at")),price,t.get("exit_reason"),delta(price,b["entry_price"])))
            opened+=a;closed+=c
    except (OSError,ValueError,KeyError,TypeError): sources["row_e_f"]="SOURCE_UNAVAILABLE"
    try:
        if sources["row_e_f"]=="SOURCE_UNAVAILABLE" and s is None: raise ValueError("ROW_STATE_INVALID")
        a,c,source,be30_status=be30_projection(root,day,now,s)
        sources["row_f_be30"]=source
        opened+=a;closed+=c
    except (OSError,ValueError,KeyError,TypeError,AttributeError): sources["row_f_be30"]="SOURCE_UNAVAILABLE"
    try:
        report=hilega_state(root,day,now)
        sources["hilega"]="AVAILABLE" if report else "NO_V1_5_RECORDED_SESSION"
        if report:
            s,m=report; a=[];c=[]
            def hbase(t):
                route={"Normal Route":"HILEGA Normal","Old Hilega in-zone":"HILEGA Old In-Zone"}.get(t.get("route_name"),"HILEGA Route Unavailable")
                return base(t,day,route,"SPOT_MODEL",VERSION,t.get("entry_time"),t.get("entry_price"))
            t=m.get("active_trade")
            if t:
                b=hbase(t);tr=m.get("trailing_state") or {}
                live=(day==now.date().isoformat() and market_open(now) and s.get("status")=="VALIDATING_ACTIVE_MODEL_EXITS"
                    and s.get("spot_ready") is True and fresh(s.get("timestamp"),now,10)
                    and fresh(tr.get("last_at"),now,10) and not m.get("trailing_block_reason")
                    and tr.get("position_id")==t["trade_id"])
                value=num(tr.get("current_spot")) if live else None
                peak=delta(num(tr.get("highest" if t["side"]=="CE" else "lowest")),b["entry_price"],1 if t["side"]=="CE" else -1)
                a.append(active(b,now,value,value,tr.get("last_at") if live else None,num(tr.get("trail")),None,max(0,peak) if peak is not None else None,tr.get("active"),False, "FRESH_E08_SPOT" if value is not None else "UNAVAILABLE_OR_HISTORICAL"))
            for t in m["trades"]:
                b=hbase(t)
                reasons=t.get("exit_reasons")
                c.append(completed(b,timeval(t.get("exit_time")),t.get("exit_price")," · ".join(reasons) if isinstance(reasons,list) else reasons,t.get("points")))
            for t in m.get("unpriced_exits",[]):
                c.append(completed(hbase(t),timeval(t.get("at")),None,t.get("reason"),None))
            opened+=a;closed+=c
    except (OSError,ValueError,KeyError,TypeError): sources["hilega"]="SOURCE_UNAVAILABLE"
    seen=set();unique=[]
    for t in closed:
        key=t["trade_id"]
        if key not in seen: unique.append(t);seen.add(key)
    closed=sorted(unique,key=lambda t:t["exit_time"] or "")
    opened=[t for t in opened if t["trade_id"] not in seen]
    return dict(session_date=day,observation_only=True,execution_enabled=False,lot_size=LOT,
        status="AVAILABLE" if all(v=="AVAILABLE" for k,v in sources.items() if k!="row_f_be30") and sources["row_f_be30"]!="SOURCE_UNAVAILABLE" else "PARTIAL_OR_NO_RECORDS",
        market_status="OPEN" if market_open(now) and day==now.date().isoformat() else "CLOSED",
        sources=sources,be30_status=be30_status,active_trades=opened,completed_trades=closed,daily_summary=summary(closed,opened))

def totals(rows,opened):
    points=[r["points_earned"] for r in rows if r["points_earned"] is not None]
    wins=sum(v>0 for v in points);losses=sum(v<0 for v in points)
    return dict(total_trades=len(rows),active_count=len(opened),wins=wins,losses=losses,breakeven=len(points)-wins-losses,
        unpriced_count=len(rows)-len(points),win_rate_pct=fmt(100*wins/len(points)) if points else None,
        total_points_earned=fmt(sum(points)) if points else None,net_pnl_inr=fmt(sum(points)*LOT) if points else None)

def summary(closed,opened):
    # Never add option premium points to modeled NIFTY spot points.
    overall=totals(closed,opened)
    # Mixed-price points and parallel variants must not be presented as portfolio P&L.
    overall["total_points_earned"]=None
    overall["net_pnl_inr"]=None
    return dict(overall,
        by_strategy={r:totals([t for t in closed if t["strategy_route"]==r],[t for t in opened if t["strategy_route"]==r]) for r in ROUTES},
        by_basis={b:totals([t for t in closed if t["pricing_basis"]==b],[t for t in opened if t["pricing_basis"]==b]) for b in ("OPTION_PREMIUM","SPOT_MODEL")})

def get_trades(root, session_date=None):
    now=datetime.now(timezone.utc).astimezone(IST)
    day=session_date or now.date().isoformat()
    if date.fromisoformat(day).isoformat()!=day or day>now.date().isoformat(): raise ValueError("INVALID_SESSION_DATE")
    key=(str(root),day)
    with _LOCK:
        t=clock.monotonic();previous=_CACHE.get(key)
        if previous and t-previous[0]<3: return previous[1]
        value=project(Path(root),day,now)
        _CACHE[key]=(t,value);_CACHE.move_to_end(key)
        while len(_CACHE)>16: _CACHE.popitem(last=False)
        return value
