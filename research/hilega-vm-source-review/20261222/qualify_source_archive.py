"""Offline integrity check of the 2026-12-22 source archive.

Does not acquire data, load credentials, access broker APIs, start services,
or run the historical deployment scripts.
"""
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
MANIFEST = json.loads((HERE / "SOURCE_MANIFEST.json").read_text())
PKG = "hilega-operational-lifecycle-tools-6cexrur_"
REF = "hilega-reference-service-stage-yup3_wr1/lifecycle_reference_service.py"
SNAP = HERE / "lifecycle-binding-snapshot"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def constant(path, name):
    for node in ast.parse(path.read_bytes()).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(name)


def verify_source():
    assert MANIFEST["file_count"] == 34 == len(MANIFEST["sources"])
    for row in MANIFEST["sources"]:
        path = ROOT / row["published_path"]
        assert path.is_file() and not path.is_symlink()
        assert sha(path) == row["sha256"], row["published_path"]
        data = path.read_bytes()
        assert hashlib.sha1(
            b"blob " + str(len(data)).encode() + b"\0" + data
        ).hexdigest() == row["git_blob_sha"]
        if path.suffix == ".py":
            compile(data, str(path), "exec")
        else:
            json.loads(data)
    print("ALL_34_SOURCE_HASHES_AND_SYNTAX_PASS")


def verify_lifecycle():
    # Verifies the archived pins without replacing the active bindings.
    cli = SNAP / PKG / "cli.py"
    manifest_path = SNAP / PKG / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    assert sha(manifest_path) == constant(cli, "EXPECTED_MANIFEST")
    assert sha(cli) == constant(SNAP / REF, "CLI_SHA")
    assert manifest["order_actions_available"] is False
    assert manifest["production_execution_enabled"] is False
    for name, expected in manifest["modules"].items():
        assert sha(ROOT / PKG / name) == expected
    mismatch = sorted(name for name, expected in manifest["runtime"].items()
                      if sha(ROOT / name) != expected)
    launcher = SNAP / "scripts/hilega_production_simulator_bridge.py"
    assert "4d8bb0d8d38191e85d511177b1b69502179742def0c57c3969f722f19f664947" in launcher.read_text()
    with tempfile.TemporaryDirectory() as temp:
        pkg = Path(temp) / PKG
        shutil.copytree(ROOT / PKG, pkg)
        shutil.copy2(cli, pkg / "cli.py")
        shutil.copy2(manifest_path, pkg / "manifest.json")
        result = subprocess.run(
            [sys.executable, "-B", str(pkg / "cli.py"), "check", "--repo", str(ROOT)],
            capture_output=True, text=True, timeout=30,
        )
        body = json.loads(result.stdout)
        if mismatch:
            assert result.returncode == 2
            assert body["status"] == "PACKAGE_OR_RUNTIME_CHECK_FAILED"
        else:
            assert result.returncode == 0
            assert body["status"] == "PACKAGE_AND_RUNTIME_CHECK_PASS"
        assert body["production_execution_enabled"] is False
    print("LIFECYCLE_INTERNAL_HASH_CHAIN_PASS",
          json.dumps({"runtime_pins": len(manifest["runtime"]),
                      "matching": len(manifest["runtime"]) - len(mismatch),
                      "mismatches": mismatch, "active_binding_replaced": False,
                      "check_mismatch_blocks": bool(mismatch)}))


def verify_oi():
    # Run only the existing self-test; no source data or broker connection.
    result = subprocess.run(
        [sys.executable, "-B", str(ROOT / "run_oi_execution_parity_v8a.py"), "--self-test"],
        cwd=ROOT, capture_output=True, text=True, timeout=30, check=True,
    )
    assert "SELFTEST_PASS 17" in result.stdout
    print(result.stdout.strip())

    # Only selected pure functions and standard-library globals from these
    # scripts are executed, never their download or orchestration entrypoints.
    from datetime import datetime, timedelta
    from collections import Counter
    from zoneinfo import ZoneInfo
    import math
    namespace = dict(datetime=datetime, timedelta=timedelta, Counter=Counter,
                     IST=ZoneInfo("Asia/Kolkata"), math=math)
    for name, selected in (
        ("run_oi_multiday_download_v2.py", {"valid_number", "validate"}),
        ("run_oi_monthly_strike_planner_v2.py", {"atm50"}),
        ("run_oi_monthly_download_v22.py", {"expected", "stamp"}),
    ):
        tree = ast.parse((ROOT / name).read_bytes())
        nodes = [n for n in tree.body
                 if isinstance(n, ast.FunctionDef) and n.name in selected]
        assert len(nodes) == len(selected)
        exec(compile(ast.Module(body=nodes, type_ignores=[]), name, "exec"), namespace)
    assert namespace["atm50"](24025) == 24000
    assert namespace["atm50"](24026) == 24050
    assert len(namespace["expected"]("2026-12-21")) == 375
    assert namespace["stamp"]("2026-12-21T03:45:00+00:00").hour == 9
    valid = ["2026-12-21T15:29:00+05:30", 10, 12, 9, 11, 100, 200]
    bad = ["2026-12-21T15:28:00+05:30", 10, 8, 9, 11, 100, 200]
    daily, closing, invalid = namespace["validate"]([valid, valid, bad],
                                                    "2026-12-21", "2026-12-21")
    assert daily["2026-12-21"] == 1
    assert closing["2026-12-21"]["close"] == 11
    assert len(invalid) == 2
    print("OI_STRIKE_SESSION_CANDLE_SYNTHETIC_CHECKS_PASS")


if __name__ == "__main__":
    verify_source()
    verify_lifecycle()
    verify_oi()
