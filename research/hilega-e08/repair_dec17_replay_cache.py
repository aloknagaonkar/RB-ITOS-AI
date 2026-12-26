#!/usr/bin/env python3
"""Restore only the missing Dec 17 replay candle input from qualified evidence."""
import argparse
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.request import urlopen
from urllib.error import HTTPError

DAY = date(2026, 12, 17)
PROOF = dict(bytes=53841158,
             sha256="bdaacb006e429d2f93e640877e5154a958a59715d2d5f6d6d77cd4b7013dcc69",
             verified_records=5464,
             final_record_hash="5c1b316729c473510437d0bf3139eb7e8fcf8db4f4e044a4cc5ee392c7994f99")
LEDGER_HASH = "0bb463f2de46ebe298a6b2fee925e259cd91645b3ee9da76f99895bed2a58cb8"
VALIDATOR = "e08-20-20-live-validation.thfmolrj"

def require(ok, message):
    if not ok:
        raise RuntimeError(message)

def safe(path):
    require(path.is_absolute() and not any(x.is_symlink() for x in (path, *path.parents)),
            "UNSAFE_PATH:" + str(path))

def read(path, limit=4*1024*1024):
    safe(path)
    require(path.is_file() and path.stat().st_size <= limit, "REQUIRED_FILE_MISSING_OR_TOO_LARGE:" + str(path))
    raw = path.read_bytes()
    require(len(raw) <= limit, "FILE_TOO_LARGE")
    return raw

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def install_new(path, raw):
    safe(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    safe(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".qualified-dec17-", delete=False) as f:
        tmp = Path(f.name)
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    try:
        # Publish atomically without overwriting any existing cache.
        os.link(tmp, path)
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        tmp.unlink(missing_ok=True)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()
    os.umask(0o077)
    home = Path.home()
    repo = home / "RB-ITOS-AI"
    safe(repo)
    require(home.name == "aloknagaonkar46" and os.getuid() != 0 and Path.cwd().resolve() == repo,
            "RUN_AS_VM_REPO_USER_FROM_RB-ITOS-AI")
    sys.path.insert(0, str(repo / "backend"))
    from market_lab.hilega_rsi_two_route_v1.calendar import read_session, required_sessions
    from market_lab.hilega_rsi_two_route_v1.data import load, ROOTS
    from market_lab.hilega_rsi_two_route_v1.native_replay import build_session
    from market_lab.hilega_v2_replay_presentation_v1 import project_session
    require(ROOTS[0] == "data/historical-evidence/hilega-rsi-two-route-v1/inputs",
            "REPLAY_CACHE_ROOT_CHANGED")
    report = home / VALIDATOR
    source = report / "warmup-private" / (str(DAY) + ".json")
    proof = json.loads(read(report / "WARMUP_RECOVERY.json"))
    raw = read(source)
    body = json.loads(raw)
    require(proof["status"] == "PRIVATE_WARMUP_RECOVERY_PASS" and
            proof["session"] == str(DAY) and proof["minutes"] == 375 and proof["completed_boundaries"] == 125 and
            proof["previous_qualification"] == LEDGER_HASH and proof["source_sha256"] == PROOF["sha256"] and
            proof["cache_sha256"] == sha(raw) and body["source_evidence"] == PROOF and
            proof["existing_cache_modified"] is False,
            "RECOVERED_EVIDENCE_PROOF_MISMATCH")
    candles = read_session(source, DAY)
    require(sha(read(source)) == proof["cache_sha256"] and len(candles) == 375,
            "RECOVERED_CANDLES_CHANGED")
    print("QUALIFIED_DEC17_CANDLES_VERIFIED:", len(candles), flush=True)
    warm, missing = [], []
    for day in required_sessions(DAY):
        try:
            warm.append((str(day), load(repo, day)))
        except ValueError as e:
            missing.append(str(e))
    require(not missing, "ADDITIONAL_WARMUP_INPUTS_MISSING:" + ", ".join(missing))
    print("REPLAY_WARMUP_VERIFIED:", len(warm), "sessions", flush=True)
    result = project_session(build_session(str(DAY), candles, warm,
                {"input_basis":"QUALIFIED COMPLETED LIVE CANDLES","warmup_sessions":20}))
    require(result["session_date"] == str(DAY) and result["execution_enabled"] is False and
            result["observation_only"] is True and len(result["audit"]) == 125,
            "OFFLINE_REPLAY_FAILED")
    print("OFFLINE_CURRENT_STRATEGY_REPLAY_PASS:", len(result["audit"]), "boundaries", flush=True)
    target = repo / ROOTS[0] / (str(DAY) + ".json")
    safe(target)
    if target.exists():
        require(read_session(target, DAY) == candles, "EXISTING_REPLAY_CACHE_DIFFERS_NO_OVERWRITE")
        print("QUALIFIED_REPLAY_INPUT_ALREADY_PRESENT", flush=True)
    elif args.apply:
        install_new(target, raw)
        print("VERIFIED_REPLAY_INPUT_INSTALLED:", target, flush=True)
    else:
        print("DRY_RUN_PASS: use --apply to publish the verified replay input", flush=True)
        return
    require(load(repo, DAY) == candles, "INSTALLED_REPLAY_INPUT_MISMATCH")
    try:
        with urlopen("http://127.0.0.1:8123/api/live-shadow/hilega-rsi-two-route/current-session?session_date=2026-12-17", timeout=60) as response:
            view = json.load(response)
    except HTTPError as e:
        raise RuntimeError("REPLAY_HTTP_" + str(e.code) + ":" + e.read(2048).decode(errors="replace")) from None
    require(view["session_date"] == str(DAY) and view["recorded_live"] is False and
            view["execution_enabled"] is False and view["observation_only"] is True and
            view["replay_kind"] == "CURRENT_STRATEGY_REPLAY" and len(view["audit"]) == 125,
            "HTTP_REPLAY_VERIFICATION_FAILED")
    print(json.dumps(dict(status="DEC17_CURRENT_STRATEGY_REPLAY_REPAIR_PASS",
         candles=375, warmup_sessions=20, replay_boundaries=125,
         replay_trades=len(view["trades"]), broker_execution_enabled=False,
         services_restarted=False, original_recorded_live_evidence_changed=False,
         e08_tick_replay_verified=False), indent=2), flush=True)

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("REPLAY_REPAIR_STOPPED:", str(e), flush=True)
        sys.exit(1)
