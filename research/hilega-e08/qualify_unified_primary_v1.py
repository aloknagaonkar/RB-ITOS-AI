"""Offline qualification of the pinned E08 primary policy
with the reconciled application audit components.
"""
import sys
import json
import inspect
import importlib
import importlib.util
from pathlib import Path

root = Path(__file__).resolve().parents[2]
research = root / "research/hilega-e08"
stage = research / "primary_stage"

sys.path.insert(0, str(root / "backend"))

def load_module(name, path):
    parent, _, leaf = name.rpartition(".")

    if parent:
        importlib.import_module(parent)

    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)

    sys.modules[name] = module
    spec.loader.exec_module(module)

    if parent:
        setattr(sys.modules[parent], leaf, module)

    return module

loader = load_module(
    "primary_stage_loader",
    stage / "primary_stage_loader.py"
)

pins = json.loads(
    (research / "PRIMARY_STAGE_HASHES.json").read_text()
)

loader.load_primary_modules(stage, pins)

from market_lab.hilega_three_minute_v1.hilega_combined_policy_v1 import NativeGate

assert "profile" in inspect.signature(
    NativeGate.accept_e08_candidate
).parameters

for name in (
    "hilega_e08_trade_audit_v1",
    "hilega_e08_shadow_api_v1",
):
    load_module(
        "market_lab." + name,
        root / "backend/market_lab" / (name + ".py")
    )

import pytest

result = pytest.main([
    "-q",
    "-p", "no:cacheprovider",
    str(research / "tests/test_trade_audit_view.py"),
    str(research / "tests/test_combined_live_view.py"),
    str(research / "tests/test_independent_combined_review.py"),
])

if result != 0:
    raise SystemExit(result)

print("E08_PRIMARY_STAGE_REGRESSION_PASS")
