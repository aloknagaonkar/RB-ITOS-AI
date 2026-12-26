"""Run every archived E08 test against its recorded V1.4 graph.

This is a separate test process, never used for live V1.5 production imports.
The immutable stage and original early-entry assertions are not rewritten.
"""
import hashlib
import json
import os
import sys
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
RESEARCH=ROOT/'research/hilega-e08'
STAGE=RESEARCH/'primary_stage'

def main():
    pins=json.loads((RESEARCH/'PRIMARY_STAGE_HASHES.json').read_text())
    for name,digest in pins.items():
        path=STAGE/name
        if Path(name).name!=name or path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise RuntimeError('ARCHIVE_STAGE_PIN_MISMATCH:'+name)
    sys.path[:0]=[str(STAGE),str(ROOT/'backend'),str(ROOT),str(ROOT/'hilega_policy_live')]
    from market_lab import hilega_rsi_two_route_v1 as current
    from market_lab.hilega_rsi_two_route_v1 import engine
    from market_lab.hilega_rsi_two_route_v1.previous_v14 import VERSION
    from market_lab.hilega_rsi_two_route_v1.previous_v14.engine import Engine
    current.VERSION=VERSION
    engine.Engine=Engine
    from primary_stage_loader import load_primary_modules
    load_primary_modules(STAGE,pins)
    from market_lab import hilega_e08_independent_combined_v1 as M
    from market_lab.hilega_three_minute_v1 import hilega_combined_policy_v1 as G
    if M.Engine is not Engine or G.Engine is not Engine or M.VERSION!=VERSION or G.VERSION!=VERSION:
        raise RuntimeError('ARCHIVE_GRAPH_MISMATCH')
    os.environ["E08_TAP_PUBLISHER_TEST_FILE"]=str(STAGE/"publisher.py")
    suite=unittest.defaultTestLoader.discover(str(STAGE),pattern='test_*.py')
    result=unittest.TextTestRunner(verbosity=1).run(suite)
    if not result.wasSuccessful():raise SystemExit(1)
    print('V14_ARCHIVED_E08_REGRESSION_PASS',result.testsRun)

if __name__=='__main__':main()
