"""Load the reviewed observation-only dependency graph in this process.

The shared VM policy has a legacy 40/20 gate. The staged gate supports
explicit profiles and must be loaded before the combined model. Do not
install these modules into the repository or change the protected native
producer's imports.
"""
import hashlib
import importlib
import importlib.util
import inspect
from pathlib import Path
import sys

MODULES=(
    "hilega_e08_spot_trailing_v1",
    "hilega_e08_native_exit_candidate_v1",
    "hilega_three_minute_v1.hilega_combined_policy_v1",
    "hilega_e08_native_observation_v1",
    "hilega_e08_native_shadow_ledger_v1",
    "hilega_e08_independent_combined_v1",
    "hilega_e08_trade_audit_v1",
    "hilega_e08_shadow_api_v1",
)
MODULE_FILES=tuple(name.rsplit(".",1)[-1]+".py" for name in MODULES)


def load_primary_modules(stage,hashes):
    stage=Path(stage).resolve()
    # Validate the entire graph before loading its first module.
    for filename in MODULE_FILES:
        path=stage/filename
        if (filename not in hashes or not path.is_file() or path.is_symlink()
                or hashlib.sha256(path.read_bytes()).hexdigest()!=hashes[filename]):
            raise RuntimeError("STAGED_DEPENDENCY_PIN_MISMATCH:"+filename)
    for short in MODULES:
        name="market_lab."+short
        parent,leaf=name.rsplit(".",1)
        importlib.import_module(parent)
        path=stage/(leaf+".py")
        spec=importlib.util.spec_from_file_location(name,path)
        if spec is None or spec.loader is None:
            raise RuntimeError("STAGED_DEPENDENCY_LOADER_UNAVAILABLE:"+name)
        mod=importlib.util.module_from_spec(spec)
        sys.modules[name]=mod
        spec.loader.exec_module(mod)
        setattr(sys.modules[parent],leaf,mod)
        if Path(importlib.import_module(name).__file__).resolve()!=path:
            raise RuntimeError("STAGED_DEPENDENCY_ORIGIN_MISMATCH:"+name)
    gate=sys.modules["market_lab.hilega_three_minute_v1.hilega_combined_policy_v1"]
    model=sys.modules["market_lab.hilega_e08_independent_combined_v1"]
    parameter=inspect.signature(gate.NativeGate.accept_e08_candidate).parameters.get("profile")
    if parameter is None or parameter.default!="40/20" or model.NativeGate is not gate.NativeGate:
        raise RuntimeError("STAGED_PROFILE_GATE_CONTRACT_MISMATCH")
    print("STAGED_PROFILE_GATE_20_20_COMPATIBILITY_PASS",flush=True)
