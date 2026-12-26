"""Verify and qualify the archived primary stage; never access live state."""
import hashlib
import json
import os
from pathlib import Path
import sys
import unittest

if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2]
    review = root / "research/hilega-e08"
    stage = review / "primary_stage"
    pins = json.loads((review / "PRIMARY_STAGE_HASHES.json").read_text())
    if {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in stage.glob("*.py")} != pins:
        raise SystemExit("PRIMARY_STAGE_HASH_MISMATCH")
    for path, expected in json.loads(
            (review / "DEPLOYED_SOURCE_HASHES.json").read_text()).items():
        if hashlib.sha256((root / path).read_bytes()).hexdigest() != expected:
            raise SystemExit("DEPLOYED_SOURCE_HASH_MISMATCH:" + path)
    sys.path[:0] = [str(stage), str(root / "backend"), str(root),
                    str(root / "hilega_policy_live")]
    os.environ["E08_TAP_PUBLISHER_TEST_FILE"] = str(stage / "publisher.py")
    from primary_stage_loader import load_primary_modules
    load_primary_modules(stage, pins)
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.discover(str(stage), pattern="test_*.py"))
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 146 else 1)
