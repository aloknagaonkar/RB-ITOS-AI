#!/usr/bin/env python3
"""Repair RSI 3m audit OHLC display only. Default: checks and preview; --install applies."""
import argparse
import ast
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from urllib.request import urlopen

TARGET = "backend/market_lab/hilega_directional_candle_ui_v1.py"
PACKAGE = "hilega-operational-lifecycle-tools-6cexrur_"
REFERENCE = "hilega-reference-service-stage-yup3_wr1/lifecycle_reference_service.py"
BEFORE = "            minute_bar = (payload.get(\"price_ema_frame\") if payload.get(\"policy_id\")==\"BULLISH_GAP2_FULL_WMA2\" else payload.get(\"minute_ohlcv\")) or {}\n            for field in (\"open\", \"high\", \"low\", \"volume\"):\n                if field in minute_bar:\n                    row[field] = minute_bar[field]"
AFTER = "            if (payload.get(\"strategy_id\") == \"HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT\"\n                    and payload.get(\"decision_interval_minutes\") == 3):\n                row.update(_recorded_rsi_display_bar(payload))\n            else:\n                minute_bar = (payload.get(\"price_ema_frame\") if payload.get(\"policy_id\")==\"BULLISH_GAP2_FULL_WMA2\" else payload.get(\"minute_ohlcv\")) or {}\n                for field in (\"open\", \"high\", \"low\", \"volume\"):\n                    if field in minute_bar:\n                        row[field] = minute_bar[field]"
HELPER = "def _recorded_rsi_display_bar(payload):\n    \"\"\"Read one completed strategy frame; never mix in the trailing minute.\"\"\"\n    import math\n    fields = (\"open\", \"high\", \"low\", \"close\", \"volume\")\n    missing = dict.fromkeys(fields)\n    frame = payload.get(\"price_ema_frame\")\n    if not isinstance(frame, dict):\n        return missing\n    values = [frame.get(key) for key in fields[:4]]\n    if any(isinstance(v, bool) or not isinstance(v, (int, float))\n           or not math.isfinite(v) or v <= 0 for v in values):\n        return missing\n    o, h, l, c = values\n    if not l <= min(o, c) <= max(o, c) <= h:\n        return missing\n    return {key: frame.get(key) for key in fields}\n\n\n"

def digest(raw):
    return hashlib.sha256(raw).hexdigest()

def regular(path):
    if path.is_symlink() or not path.is_file() or any(p.is_symlink() for p in path.absolute().parents):
        raise ValueError("REGULAR_FILE_REQUIRED:" + str(path))
    return path.read_bytes()

def run(command):
    result = subprocess.run(command, text=True, capture_output=True, timeout=60)
    if result.returncode:
        raise ValueError("CHECK_FAILED:" + " ".join(command) + "\n" + result.stdout + result.stderr)
    return result.stdout

def replace_anchor(raw, name, old, new):
    text = raw.decode()
    matches = list(re.finditer(r"(?m)^" + name + r" = (['\"])([a-f0-9]{64})\1$", text))
    if len(matches) != 1 or matches[0].group(2) != old:
        raise ValueError("INTEGRITY_ANCHOR_MISMATCH:" + name)
    match = matches[0]
    return (text[:match.start(2)] + new + text[match.end(2):]).encode()

def patched(source):
    if source.count(BEFORE) != 1 or source.count("def build_live_directional_candles(") != 1:
        raise ValueError("UI_SOURCE_SHAPE_CHANGED; no changes made")
    return source.replace(BEFORE, AFTER).replace(
        "def build_live_directional_candles(", HELPER + "def build_live_directional_candles(")

def selftest(source):
    tree = ast.parse(source)
    helper = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_recorded_rsi_display_bar")
    branches = [n for n in ast.walk(tree) if isinstance(n, ast.If)
                and "HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT" in ast.unparse(n.test)
                and "decision_interval_minutes" in ast.unparse(n.test)
                and "row.update(_recorded_rsi_display_bar(payload))" in ast.unparse(n)]
    if len(branches) != 1:
        raise ValueError("DISPLAY_BRANCH_NOT_UNIQUE")
    namespace = {}
    exec(compile(ast.Module(body=[helper], type_ignores=[]), "<display-helper>", "exec"), namespace)
    branch = compile(ast.Module(body=branches, type_ignores=[]), "<actual-display-branch>", "exec")
    frame = dict(open=26021.10, high=26022.30, low=25988.45, close=25997.65, volume=100)
    payload = dict(strategy_id="HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT",
                   decision_interval_minutes=3, policy_id="RSI_TWO_ROUTE_CONFIRMED_MIDPOINT",
                   price_ema_frame=frame, nifty_close=25997.65,
                   minute_ohlcv=dict(open=25997.95, high=26000, low=25990, close=25997.65, volume=9))
    original = copy.deepcopy(payload)
    row = dict(accepted_events="EXIT_TEST", owner_after="NONE", close=25997.65)
    namespace.update(payload=payload, row=row)
    exec(branch, namespace)
    assert all(row[k] == v for k, v in frame.items())
    assert payload == original and row["accepted_events"] == "EXIT_TEST" and row["owner_after"] == "NONE"
    for bad in (None, {}, dict(frame, high=1), dict(frame, open=True), dict(frame, low=float("nan"))):
        namespace.update(payload=dict(payload, price_ema_frame=bad), row=dict(frame))
        exec(branch, namespace)
        assert all(namespace["row"][k] is None for k in frame), "Missing frame must not fall back to 1m"
    for policy in ("BULLISH_GAP2_FULL_WMA2", "LEGACY_OTHER"):
        legacy = dict(payload, strategy_id="HILEGA_WMA_GAP_V2_LIVE_SHADOW",
                      decision_interval_minutes=5, policy_id=policy)
        namespace.update(payload=legacy, row=dict(close=123))
        exec(branch, namespace)
        selected = frame if policy == "BULLISH_GAP2_FULL_WMA2" else payload["minute_ohlcv"]
        assert all(namespace["row"][k] == selected[k] for k in ("open", "high", "low", "volume"))
        assert namespace["row"]["close"] == 123
    print("PASS: screenshot 09:51 regression; complete 3m OHLC; missing/invalid frame suppression; payload/events untouched; legacy selection preserved.")

def atomic(path, raw):
    mode = path.stat().st_mode & 0o777
    fd, temporary = tempfile.mkstemp(prefix=".ohlc-fix-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)

def verify(day):
    url = ("http://127.0.0.1:8123/api/live-shadow/hilega-directional-candles/live"
           "?audit_only=true" + ("&session_date=" + day if day else ""))
    with urlopen(url, timeout=30) as response:
        data = json.load(response)
    print("DISPLAY CHECK: decision time | 3m open | high | low | close")
    for row in data.get("rows", [])[-8:]:
        print(" | ".join(str(row.get(k)) for k in ("bar_timestamp", "open", "high", "low", "close")))
    return data

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--session-date")
    args = parser.parse_args()
    if args.session_date:
        datetime.strptime(args.session_date, "%Y-%m-%d")
    if args.verify:
        verify(args.session_date)
        return
    repo = Path.cwd().resolve()
    target = repo / TARGET
    old = regular(target)
    source = old.decode()
    if "def _recorded_rsi_display_bar(payload):" in source:
        selftest(source)
        print("ALREADY_PATCHED; no files written")
        verify(args.session_date)
        return
    new = patched(source)
    selftest(new)
    cli = repo / PACKAGE / "cli.py"
    manifest_path = repo / PACKAGE / "manifest.json"
    reference = repo / REFERENCE
    raw_manifest = regular(manifest_path)
    raw_cli = regular(cli)
    raw_reference = regular(reference)
    manifest = json.loads(raw_manifest)
    if manifest["runtime"].get(TARGET) != digest(old):
        raise ValueError("UI_FILE_DOES_NOT_MATCH_CURRENT_RUNTIME_PIN")
    # Validate the original complete chain before rebinding this one runtime file.
    run([sys.executable, "-B", str(cli), "check", "--repo", str(repo)])
    replace_anchor(raw_cli, "EXPECTED_MANIFEST", digest(raw_manifest), digest(raw_manifest))
    replace_anchor(raw_reference, "CLI_SHA", digest(raw_cli), digest(raw_cli))
    manifest["runtime"][TARGET] = digest(new.encode())
    next_manifest = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
    next_cli = replace_anchor(raw_cli, "EXPECTED_MANIFEST", digest(raw_manifest), digest(next_manifest))
    next_reference = replace_anchor(raw_reference, "CLI_SHA", digest(raw_cli), digest(next_cli))
    updates = {TARGET: new.encode(), PACKAGE + "/manifest.json": next_manifest,
               PACKAGE + "/cli.py": next_cli, REFERENCE: next_reference}
    originals = {name: regular(repo / name) for name in updates}
    for name, raw in updates.items():
        if name.endswith(".py"):
            ast.parse(raw, filename=name)
    print(json.dumps(dict(
        status="DISPLAY_FIX_CHECKS_PASSED",
        files={name: dict(before=digest(originals[name]), after=digest(raw))
               for name, raw in updates.items()},
        strategy_rules_changed=False, journal_rewritten=False,
        broker_requests_sent=False, installed=args.install), indent=2))
    if not args.install:
        print("Preview only. Use --install to apply.")
        return
    services = ["hilega-api.service", "hilega-lifecycle-reference.service"]
    active = [name for name in services if subprocess.run(
        ["systemctl", "--user", "is-active", "--quiet", name]).returncode == 0]
    if "hilega-api.service" not in active:
        raise ValueError("API_NOT_ACTIVE; no files changed")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    backup = repo / "data/recovery" / ("hilega-display-ohlc-" + stamp)
    backup.mkdir(parents=True, exist_ok=False)
    for name, raw in originals.items():
        path = backup / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    changed = []
    try:
        for name in updates:
            if regular(repo / name) != originals[name]:
                raise ValueError("SOURCE_CHANGED_DURING_PREPARATION:" + name)
        for name, raw in updates.items():
            atomic(repo / name, raw)
            changed.append(name)
        run([sys.executable, "-B", str(cli), "check", "--repo", str(repo)])
        for name in active:
            run(["systemctl", "--user", "restart", name])
        for name in active:
            run(["systemctl", "--user", "is-active", name])
    except Exception:
        for name in reversed(changed):
            atomic(repo / name, originals[name])
        for name in active:
            subprocess.run(["systemctl", "--user", "restart", name], timeout=60, check=False)
        print("ROLLED_BACK; original files restored. Backup:", backup)
        raise
    receipt = dict(status="DISPLAY_FIX_INSTALLED", backup=str(backup),
                   files={name: digest(raw) for name, raw in updates.items()},
                   restarted_services=active, strategy_rules_changed=False,
                   worker_restarted=False, journals_rewritten=False, broker_requests_sent=False)
    (backup / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt, indent=2))
    print("Refresh the existing live audit. Verify with this script --verify --session-date YYYY-MM-DD.")

if __name__ == "__main__":
    main()
