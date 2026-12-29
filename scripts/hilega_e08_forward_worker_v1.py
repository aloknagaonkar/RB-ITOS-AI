"""Explicitly authorized same-day observation recovery, separate from the preopen worker."""
import argparse
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import sys
from urllib.request import urlopen
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
VERSION = "rsi-two-route-1.5.0-3m-entry-window-symmetric-old"

def need(ok, reason):
    if not ok:
        raise RuntimeError(reason)

def stamp(s):
    t = datetime.fromisoformat(s)
    need(t.tzinfo is not None, "TIMEZONE_REQUIRED")
    return t.astimezone(IST)

def native_flat(s, day, boundary):
    c = s.get("current") or {}
    if not (s.get("execution_enabled") is False and s.get("current_session_ready") is True
            and s.get("current_session_date") == day and s.get("strategy_version") == VERSION
            and c.get("session_date") == day and c.get("state_available") is True
            and c.get("trade_owner") == "NONE"):
        return False
    try:
        return stamp(c["last_completed_bar"]) + timedelta(minutes=3) >= boundary - timedelta(minutes=3)
    except (KeyError, TypeError, ValueError, RuntimeError):
        return False

class ForwardGate:
    """Never admit prefix events, even if the source acquired them recently."""
    def __init__(self, day, started, approval, read_native):
        self.day, self.started = day, started
        self.approval, self.read_native = approval, read_native
        self.opened = None
        self.recovered = 0
        self.state = "RECOVERING_PREFIX"

    def apply(self, event, ready, now):
        e = dict(event)
        boundary, acquired = stamp(e["boundary"]), stamp(e["acquired_at"])
        if self.opened is None:
            approved = self.approval()
            self.state = "WAITING_FOR_PUBLICATION" if approved is None else "WAITING_FOR_FRESH_SPOT_AND_NATIVE_FLAT"
            if (approved is not None and approved >= self.started and approved <= now
                    and ready and not e["recovered"] and boundary > approved and acquired >= approved):
                try:
                    flat = native_flat(self.read_native(), self.day, boundary)
                except Exception:
                    flat = False
                if flat:
                    # The boundary that qualifies the gate is context only.
                    self.opened = now
                    self.state = "FORWARD_ENTRIES_ENABLED"
        if self.opened is None or boundary <= self.opened or acquired < self.opened:
            e.update(recovered=True, feed_ready=False)
            self.recovered += 1
        return e

    def status(self):
        return dict(mode="FORWARD_ONLY_PARTIAL_SESSION", state=self.state,
                    started_at=self.started.isoformat(),
                    entries_enabled_after=self.opened.isoformat() if self.opened else None,
                    recovery_boundaries=self.recovered, full_session_verified=False)

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--plan", type=Path, required=True)
    a = p.parse_args()
    report = a.plan.parent.resolve()
    plan = json.loads(a.plan.read_text())
    repo = Path(plan["repo"]).resolve()
    capture = Path(plan["capture"]).resolve()
    day = plan["session"]
    now = datetime.now(IST)
    need(now.date().isoformat() == day and 9*60+15 <= now.hour*60+now.minute < 15*60+30,
         "CURRENT_MARKET_SESSION_REQUIRED")
    need(plan.get("forward_only") is True and plan.get("strategy_mode") ==
         "HILEGA_LIVE_SHADOW_ROUTE_EXITS_PLUS_E08_20_20", "FORWARD_PLAN_REQUIRED")
    need(not (report/"STATUS.json").exists() and not (report/"combined-20-20").exists(),
         "NEW_SHADOW_LEDGER_REQUIRED")
    for name, digest in plan["stage_hashes"].items():
        path = report/name
        need(Path(name).name == name and path.is_file() and not path.is_symlink()
             and hashlib.sha256(path.read_bytes()).hexdigest() == digest, "STAGE_PIN_MISMATCH")
    seed_raw = (report/"warmup.json").read_bytes()
    need(hashlib.sha256(seed_raw).hexdigest() == plan["seed_hash"], "WARMUP_PIN")
    seed = json.loads(seed_raw)
    need(len(seed) == 2500, "WARMUP_COVERAGE_REQUIRED")
    health = json.loads((capture/"capture-status.json").read_text())
    need(health["session"] == day and health["capture_only"] is True
         and health["observation_only"] is True and health["execution_enabled"] is False
         and health["broker_orders_sent"] is False and health["invalid_frames"] == 0
         and health["status"] == "CAPTURING", "CAPTURE_SAFETY")
    need((repo/"config/hilega-e08-independent-feed.enabled").read_bytes() ==
         ("E08_INDEPENDENT_SPOT_CAPTURE_ONLY_V1\n"+day+"\n").encode(), "CAPTURE_MARKER_MISMATCH")
    sys.path[:0] = [str(report), str(repo/"backend"), str(repo)]
    from primary_stage_loader import load_primary_modules
    load_primary_modules(report, plan["stage_hashes"])
    import live_profile_validation as validation
    from market_lab.hilega_e08_native_exit_candidate_v1 import BOUNDARY_DEFER_V2

    def approval():
        path = report/"FORWARD_APPROVAL.json"
        if not path.exists():
            return None
        need(not path.is_symlink(), "APPROVAL_LINK")
        data = json.loads(path.read_text())
        need(data.get("session") == day and data.get("observation_only") is True, "APPROVAL_SAFETY")
        return stamp(data["published_at"])

    def native():
        with urlopen("http://127.0.0.1:8123/api/live-shadow/hilega-directional/status?fast=true", timeout=2) as r:
            return json.load(r)

    gate = ForwardGate(day, datetime.now(IST), approval, native)
    original_candles = validation.Candles
    original_save = validation.save
    class ForwardCandles(original_candles):
        def ingest(self, row, at, ready):
            return [gate.apply(e, ready, at) for e in super().ingest(row, at, ready)]
    def save(path, body):
        body = dict(body, forward_recovery=gate.status())
        if "models" in body:
            body["models"]["combined-20-20"]["forward_recovery"] = gate.status()
        return original_save(path, body)
    validation.Candles = ForwardCandles
    validation.save = save
    validation.live(repo, report, day, capture, seed, boundary_policy=BOUNDARY_DEFER_V2, primary=True)

if __name__ == "__main__":
    main()
