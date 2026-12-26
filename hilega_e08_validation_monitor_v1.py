#!/usr/bin/env python3
"""Read-only E08 20/20 lifecycle monitor. No strategy/order/worker mutations."""
import argparse
import datetime as dt
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler
from zoneinfo import ZoneInfo

ROOT = "http://127.0.0.1:8123/api/live-shadow/hilega-rsi-two-route/e08/combined-live"
MODE = "HILEGA_LIVE_SHADOW_ROUTE_EXITS_PLUS_E08_20_20"
EXIT = "E08_SPOT_TRAILING"
IST = ZoneInfo("Asia/Kolkata")
UNIT = "hilega-e08-validation-monitor.service"
HOME = Path.home()
OUT = HOME / ".local/state/hilega-e08-validation"
INSTALL = HOME / ".local/share/hilega-e08-validation/monitor.py"
SERVICE = HOME / ".config/systemd/user" / UNIT
INTERVAL = 20
AUDIT_INTERVAL = 60
TOL = Decimal("0.001")
TRADE = re.compile(r"\d{4}-\d{2}-\d{2}-E08C-\d{3,6}")

class Invalid(ValueError):
    pass

def need(ok, reason):
    if not ok:
        raise Invalid(reason)

def now():
    return dt.datetime.now(IST)

def num(v):
    d = Decimal(str(v))
    need(d.is_finite(), "NONFINITE_POINT_VALUE")
    return d

def equal(a, b):
    return abs(num(a) - num(b)) <= TOL

def safe_mode(x):
    need(x.get("observation_only") is True and x.get("execution_enabled") is False,
         "OBSERVATION_MODE_NOT_CONFIRMED")

def profile(p):
    need(p.get("activation_points") == 20 and p.get("trailing_distance_points") == 20,
         "20_20_PROFILE_MISMATCH")

def identity(t, session):
    tid = t.get("trade_id")
    need(isinstance(tid, str) and TRADE.fullmatch(tid) and tid[:10] == session,
         "TRADE_ID_SESSION_MISMATCH")
    need(t.get("side") in ("CE", "PE"), "TRADE_SIDE_INVALID")
    return tid

def check_trail(side, ref, mfe, highest, lowest, stop, armed):
    """Validate reported arithmetic only, never invent a spot/reference."""
    ref, mfe, hi, lo = map(num, (ref, mfe, highest, lowest))
    need(hi >= ref >= lo, "REFERENCE_OUTSIDE_EXTREMES")
    need(equal(mfe, hi-ref if side=="CE" else ref-lo), "MFE_MISMATCH")
    if armed:
        need(mfe >= 20 and stop is not None, "ARMED_BEFORE_THRESHOLD_OR_NO_STOP")
        need(equal(stop, hi-20 if side=="CE" else lo+20), "TRAIL_DISTANCE_MISMATCH")
    else:
        need(mfe < 20 and stop is None, "ARMING_STATE_MISMATCH")

def active_snapshot(model, trade, previous):
    s = model.get("trailing_state")
    block = model.get("trailing_block_reason")
    if s is None:
        return dict(phase="BLOCKED" if block else "REFERENCE_NOT_CONFIRMED",
                    block_reason=block)
    need(s.get("position_id") == trade["trade_id"] and s.get("side") == trade["side"],
         "TRAIL_OWNER_MISMATCH")
    ref = s["entry_spot"]
    armed = s["active"]
    need(type(armed) is bool, "ARMED_FLAG_INVALID")
    check_trail(trade["side"], ref, s["mfe"], s["highest"], s["lowest"], s["trail"], armed)
    old = previous.get("live") or {}
    if old.get("reference_spot") is not None:
        need(equal(ref, old["reference_spot"]), "REFERENCE_CHANGED")
        if old.get("trailing_stop") is not None and s.get("trail") is not None:
            delta = num(s["trail"])-num(old["trailing_stop"])
            need(delta >= -TOL if trade["side"]=="CE" else delta <= TOL, "TRAIL_MOVED_BACKWARD")
    return dict(phase="BLOCKED" if block else "ARMED" if armed else "REFERENCE_CAPTURED",
                armed=armed, block_reason=block, reference_spot=ref,
                reference_at=s.get("entry_spot_at"),
                activation_level=str(num(ref)+(20 if trade["side"]=="CE" else -20)),
                current_spot=s.get("current_spot"), favourable_excursion=s["mfe"],
                highest=s["highest"], lowest=s["lowest"], trailing_stop=s["trail"],
                last_spot_at=s.get("last_at"), boundary_deferred=model.get("boundary_deferred"))

def verify_audit(a, trade):
    safe_mode(a)
    need(a.get("broker_orders_sent") is False and a.get("chain_verified") is True and
         a.get("status")=="TRADE_AUDIT_AVAILABLE", "AUDIT_CHAIN_NOT_CONFIRMED")
    need(a.get("trade_id")==trade["trade_id"] and a.get("side")==trade["side"],
         "AUDIT_OWNER_MISMATCH")
    profile(a["configuration"])
    s = a["state"]
    events = [x["event"] for x in a.get("timeline", [])]
    # A legacy exit or a continuity block is NOT an E08 validation failure.
    result = dict(phase=s["phase"], block_reason=s.get("block_reason"),
                  armed=s.get("armed"), reference_spot=s.get("reference_spot"),
                  reference_at=s.get("reference_at"), activation_level=s.get("activation_level"),
                  trailing_stop=s.get("trailing_stop"), favourable_excursion=s.get("favourable_excursion"),
                  modeled_exit_at=a.get("modeled_exit_at"), modeled_exit_price=a.get("modeled_exit_price"),
                  exit_reason=a.get("exit_reason"), chain_verified=True,
                  last_sequence=a.get("last_sequence"), timeline_events=events,
                  timeline_truncated=a.get("timeline_truncated", False),
                  e08_exit_verified=False)
    if s.get("reference_spot") is not None:
        check_trail(trade["side"], s["reference_spot"], s["favourable_excursion"],
                    s["highest"], s["lowest"], s["trailing_stop"], s["armed"])
        need(equal(s["activation_level"], num(s["reference_spot"])+(20 if trade["side"]=="CE" else -20)),
             "ACTIVATION_LEVEL_MISMATCH")
    if a.get("exit_reason")==EXIT:
        need(s["phase"]=="CLOSED" and s["armed"] is True and s.get("block_reason") is None and
             all(e in events for e in ("ENTRY","REFERENCE_CAPTURED","E08_ARMED","E08_MODELED_EXIT")),
             "EXIT_LIFECYCLE_EVIDENCE_INCOMPLETE")
        price, stop = num(a["modeled_exit_price"]), num(s["trailing_stop"])
        need(equal(price, s["current_spot"]), "EXIT_SPOT_MISMATCH")
        need(price<=stop+TOL if trade["side"]=="CE" else price>=stop-TOL, "EXIT_DID_NOT_CROSS_TRAIL")
        if trade.get("exit_price") is not None:
            need(equal(price, trade["exit_price"]), "EXIT_PRICE_DISAGREEMENT")
        need(bool(a.get("modeled_exit_at")), "EXIT_TIME_MISSING")
        result["e08_exit_verified"]=True
    return result

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise Invalid("HTTP_REDIRECT_REFUSED")

def get(path, **query):
    url = ROOT+path+("?" + urlencode(query) if query else "")
    opener = build_opener(ProxyHandler({}), NoRedirect())
    with opener.open(url, timeout=15) as r:
        raw = r.read(8*1024*1024+1)
    need(len(raw)<=8*1024*1024, "API_SIZE_LIMIT")
    return json.loads(raw)

def private_dir(p):
    p.mkdir(parents=True, exist_ok=True, mode=0o700)
    need(not p.is_symlink() and p.is_dir() and p.stat().st_uid==os.getuid() and p.stat().st_mode&0o077==0,
         "MONITOR_PRIVATE_DIRECTORY_REQUIRED")

def atomic(p, data, mode=0o600):
    need(not p.is_symlink(), "MONITOR_FILE_SYMLINK")
    fd, tmp = tempfile.mkstemp(prefix="."+p.name+".", dir=p.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def save(p, data):
    atomic(p, (json.dumps(data, indent=2, ensure_ascii=True)+"\n").encode())

class Monitor:
    def __init__(self, folder=OUT, api=get):
        self.folder = folder
        self.api = api
        private_dir(folder)
        p = folder/"STATUS.json"
        self.data = json.loads(p.read_text()) if p.is_file() and not p.is_symlink() else {}
        self.last_audit = 0

    def event(self, kind, **fields):
        row = dict(at=now().isoformat(), event=kind, **fields)
        fname = self.folder/("events-"+now().date().isoformat()+".jsonl")
        fd = os.open(fname, os.O_APPEND|os.O_CREAT|os.O_WRONLY|os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(json.dumps(row, separators=(",",":"))+"\n")
        print(json.dumps(row, separators=(",",":")), flush=True)

    def health(self, value, **fields):
        if self.data.get("health")!=value:
            self.event("MONITOR_HEALTH", health=value, **fields)
        if "reason" not in fields:
            self.data.pop("reason", None)
        self.data.update(health=value, **fields)

    def poll(self):
        t = now()
        today = t.date().isoformat()
        self.data["checked_at"] = t.isoformat()
        self.data["monitor"] = "HILEGA_E08_READ_ONLY_VALIDATION_V1"
        self.data["broker_execution_changed_by_monitor"] = False
        try:
            v = self.api("/status")
            safe_mode(v)
            expected = v.get("session")
            self.data.update(api_status=v.get("status"), api_session=expected,
                             live_status_timestamp=v.get("timestamp"), spot_ready=v.get("spot_ready"))
            if expected != today:
                self.data["active_trade_id"]=None
                self.health("WAITING_FOR_CURRENT_SESSION")
                return
            if self.data.get("session")!=expected:
                self.data.update(session=expected, trades={}, active_trade_id=None)
                self.event("NEW_SESSION", session=expected)
            state = v.get("status")
            if state == "WAITING_FOR_SESSION":
                self.health("WAITING_FOR_SESSION")
                return
            if state not in ("VALIDATING_ACTIVE_MODEL_EXITS","SESSION_REVIEW_COMPLETE"):
                self.health("STRATEGY_STATUS_UNAVAILABLE")
                return
            need(v.get("strategy_mode")==MODE and v.get("entry_policy_unchanged") is True and
                 v.get("legacy_exits_retained") is True, "PRIMARY_STRATEGY_CONTRACT_MISMATCH")
            m = v["selected"]
            need(m.get("execution_enabled") is False and m.get("broker_orders_sent") is False and
                 m.get("trailing_enabled") is True, "MODEL_EXECUTION_OR_TRAILING_CONTRACT_INVALID")
            profile(m["e08_configuration"])
            active = m.get("active_trade")
            if active:
                need(m.get("owner")=={"CE":"BULLISH","PE":"BEARISH"}.get(active.get("side")),
                     "PRIMARY_OWNER_SIDE_MISMATCH")
            else:
                need(m.get("owner")=="NONE","OWNER_WITHOUT_ACTIVE_TRADE")
            rows = self.data["trades"]
            self.data["active_trade_id"] = active["trade_id"] if active else None
            self.data["model_e08_exit_count"] = m.get("e08_exits")
            self.data["full_session_continuity_verified"] = v.get("full_session_verified")
            self.health("SESSION_COMPLETE" if state=="SESSION_REVIEW_COMPLETE" else
                        "FEED_READY" if v.get("spot_ready") is True else "FEED_NOT_READY")
            candidates = []
            if active:
                candidates.append((active, False))
            for tr in m.get("trades", []) + m.get("unpriced_exits", []):
                candidates.append((tr, True))
            for tr, closed in candidates:
                tid = identity(tr, expected)
                if tid not in rows:
                    rows[tid] = dict(trade_id=tid, side=tr["side"], entry_time=tr.get("entry_time"),
                                     entry_price=tr.get("entry_price"))
                    self.event("TRADE_DISCOVERED", trade_id=tid, side=tr["side"], closed=closed)
                r = rows[tid]
                need(r["side"]==tr["side"], "TRADE_SIDE_CHANGED")
                r["closed"] = closed
                if closed:
                    r["exit_reasons"] = tr.get("exit_reasons", [])
                    r["exit_price"] = tr.get("exit_price")
                    r["exit_time"] = tr.get("exit_time") or tr.get("at")
                else:
                    old = r.get("live") or {}
                    try:
                        s = active_snapshot(m, tr, r)
                    except Invalid as e:
                        r["validation_issue"] = str(e)
                        self.health("VALIDATION_REVIEW_REQUIRED")
                        continue
                    # Only record meaningful transitions, not every tick.
                    if any(old.get(k)!=s.get(k) for k in ("phase","reference_spot","trailing_stop","block_reason","boundary_deferred")):
                        self.event("TRAIL_STATE", trade_id=tid, side=tr["side"], **s)
                    r["live"] = s
                    r.pop("validation_issue", None)

            # The audit scans a verified ledger. Limit to ONE request/minute,
            # prioritizing modeled exits and new active entries, then history.
            if time.monotonic()-self.last_audit>=AUDIT_INTERVAL or self.last_audit==0:
                eligible=[]
                for tr, closed in candidates:
                    tid=tr["trade_id"];r=rows[tid];a=r.get("audit") or {}
                    age=time.time()-r.get("audit_attempt_epoch",0)
                    if age < AUDIT_INTERVAL:
                        continue
                    done = closed and r.get("audit_final")==True
                    active_done = not closed and (a.get("reference_spot") is not None or a.get("block_reason"))
                    # Audit a continuity fault if the status changed after the entry audit.
                    l=r.get("live") or {}
                    if not closed and l.get("block_reason") and a.get("block_reason")!=l.get("block_reason"):
                        active_done=False
                    if done or active_done:
                        continue
                    priority = 0 if closed and EXIT in (tr.get("exit_reasons") or []) else 1 if not closed else 2
                    eligible.append((priority, tid, tr, closed))
                if eligible:
                    _, tid, tr, closed=min(eligible,key=lambda x:(x[0],x[1]))
                    r=rows[tid];r["audit_attempt_epoch"]=time.time();self.last_audit=time.monotonic()
                    try:
                        a=verify_audit(self.api("/trade-audit",trade_id=tid),tr)
                        r["audit"]=a
                        r["audit_final"]=closed and a.get("phase") in ("CLOSED","ENDED_NO_FILL")
                        r.pop("audit_error",None)
                        r.pop("audit_validation_issue",None)
                        self.event("E08_EXIT_VERIFIED" if a["e08_exit_verified"] else "TRADE_AUDIT_VERIFIED",
                                   trade_id=tid, side=tr["side"], phase=a["phase"], block_reason=a["block_reason"],
                                   exit_reason=a["exit_reason"], reference_spot=a["reference_spot"],
                                   trailing_stop=a["trailing_stop"], modeled_exit_price=a["modeled_exit_price"])
                    except Exception as e:
                        r["audit_error"]=str(e) if isinstance(e,Invalid) else type(e).__name__
                        if isinstance(e,Invalid):
                            r["audit_validation_issue"]=str(e)
                        self.event("TRADE_AUDIT_RETRY",trade_id=tid,reason=r["audit_error"])
        except Exception as e:
            self.data["spot_ready"]=None
            self.health("MONITOR_REVIEW_REQUIRED" if isinstance(e,Invalid) else "API_UNAVAILABLE",
                        reason=str(e) if isinstance(e,Invalid) else type(e).__name__)
        finally:
            rows = self.data.get("trades", {})
            current = rows.get(self.data.get("active_trade_id"), {})
            live = current.get("live") or {}
            audit = current.get("audit") or {}
            self.data["current_validation"] = None if not current else dict(
                trade_id=current["trade_id"], side=current["side"],
                phase="BLOCKED" if live.get("block_reason") or audit.get("block_reason") else live.get("phase"),
                block_reason=live.get("block_reason") or audit.get("block_reason"),
                reference_spot=live.get("reference_spot") or audit.get("reference_spot"),
                activation_level=live.get("activation_level") or audit.get("activation_level"),
                trailing_stop=live.get("trailing_stop"),
                audit_chain_verified=audit.get("chain_verified",False),
                validation_issue=current.get("validation_issue"))
            self.data["verified_e08_exits"] = sum((r.get("audit") or {}).get("e08_exit_verified") is True for r in rows.values())
            self.data["review_required_trades"] = sorted(tid for tid,r in rows.items()
                if r.get("validation_issue") or r.get("audit_validation_issue"))
            self.data["closed_audits_pending"] = sum(r.get("closed") is True and r.get("audit_final") is not True for r in rows.values())
            self.data["verified_exit_sides"] = sorted({r["side"] for r in rows.values() if (r.get("audit") or {}).get("e08_exit_verified") is True})
            save(self.folder/"STATUS.json", self.data)

def unit_quote(s):
    return json.dumps(str(s).replace("%","%%"))

def install():
    need(os.getuid()!=0, "RUN_AS_VM_APPLICATION_USER_NOT_ROOT")
    private_dir(INSTALL.parent); private_dir(OUT)
    SERVICE.parent.mkdir(parents=True, exist_ok=True)
    source=Path(__file__).read_bytes()
    if INSTALL.exists():
        need(not INSTALL.is_symlink() and INSTALL.read_bytes()==source,"EXISTING_MONITOR_VERSION_DIFFERS")
    else:
        atomic(INSTALL, source)
    python=sys.executable
    unit=("[Unit]\nDescription=Hilega E08 read-only validation monitor\n"
          "After=hilega-api.service\n\n[Service]\nType=simple\n"
          f"ExecStart={unit_quote(python)} -I -B -u {unit_quote(INSTALL)} --watch\n"
          "Restart=on-failure\nRestartSec=15\nNice=15\nUMask=0077\n"
          "NoNewPrivileges=yes\n\n[Install]\nWantedBy=default.target\n").encode()
    if SERVICE.exists():
        need(not SERVICE.is_symlink() and SERVICE.read_bytes()==unit,"EXISTING_MONITOR_UNIT_DIFFERS")
    else:
        atomic(SERVICE, unit)
    env=dict(os.environ,XDG_RUNTIME_DIR=f"/run/user/{os.getuid()}",
             DBUS_SESSION_BUS_ADDRESS=f"unix:path=/run/user/{os.getuid()}/bus")
    for args in (["daemon-reload"],["enable","--now",UNIT],["is-active",UNIT]):
        subprocess.run(["systemctl","--user",*args],env=env,check=True,timeout=45)
    print("E08_MONITOR_INSTALLED", OUT/"STATUS.json", flush=True)

def run(watch):
    private_dir(OUT)
    fd=os.open(OUT/"monitor.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        monitor=Monitor()
        while True:
            monitor.poll()
            if not watch:
                print(json.dumps(monitor.data,indent=2))
                break
            time.sleep(INTERVAL)
    finally:
        os.close(fd)

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    g=p.add_mutually_exclusive_group(required=True)
    for flag in ("install","watch","once","status"):
        g.add_argument("--"+flag,action="store_true")
    a=p.parse_args()
    if a.install:install()
    elif a.status:
        print((OUT/"STATUS.json").read_text())
    else:run(a.watch)
if __name__=="__main__":
    main()
