"""Mounted read-only adapter. Run simulation outside the sealed API module graph."""
from datetime import date
import json
from pathlib import Path
import subprocess
import sys
import threading

_BUSY=threading.BoundedSemaphore(1)
VERSION="rsi-two-route-1.5.0-3m-entry-window-symmetric-old"
MODEL="HILEGA_V15_E08_20_20_OHLC_SIMULATION_V1"

def simulation_response(root, session_date, price_path):
    from fastapi import HTTPException
    try:
        if date.fromisoformat(session_date).isoformat()!=session_date:
            raise ValueError()
    except ValueError:
        raise HTTPException(400,"DATE_MUST_BE_YYYY_MM_DD") from None
    if price_path not in ("OHLC","OLHC"):
        raise HTTPException(409,"INVALID_PRICE_PATH")
    if not _BUSY.acquire(blocking=False):
        raise HTTPException(429,"E08_OHLC_SIMULATION_BUSY")
    try:
        # Explicit installed file origin and isolated interpreter; no inherited
        # PYTHONPATH, broker credentials, or sealed sys.modules state.
        proc=subprocess.run([sys.executable,"-I","-B",str(Path(__file__).resolve()),
                             str(Path(root).resolve()),session_date,price_path],
                            cwd=root,env={"PATH":"/usr/bin:/bin","LANG":"C.UTF-8"},
                            capture_output=True,timeout=12,check=False)
        if proc.returncode!=0 or len(proc.stdout)>32*1024*1024:
            raise HTTPException(503,"E08_SIMULATION_WORKER_FAILED")
        body=json.loads(proc.stdout)
        if "error" in body:
            raise HTTPException(409,body["error"])
        if (body.get("strategy_version")!=VERSION or body.get("model")!=MODEL
                or body.get("session_date")!=session_date or body.get("price_path")!=price_path
                or body.get("profile")!="20/20" or body.get("status")!="COMPLETE"
                or body.get("recorded_live") is not False or body.get("observation_only") is not True
                or body.get("execution_enabled") is not False):
            raise HTTPException(503,"E08_SIMULATION_IDENTITY_MISMATCH")
        return body
    except subprocess.TimeoutExpired:
        raise HTTPException(503,"E08_SIMULATION_WORKER_TIMEOUT") from None
    except (OSError,ValueError,TypeError,AttributeError):
        raise HTTPException(503,"E08_SIMULATION_WORKER_FAILED") from None
    finally:
        _BUSY.release()

def main():
    root,day,path=sys.argv[1:]
    backend=Path(__file__).resolve().parents[1]
    sys.path.insert(0,str(backend))
    from market_lab.hilega_rsi_two_route_v1 import VERSION as engine_version
    from market_lab.hilega_rsi_two_route_v1 import e08_ohlc_replay as simulation
    if engine_version!=VERSION or Path(simulation.__file__).resolve().parent!=backend/"market_lab/hilega_rsi_two_route_v1":
        raise RuntimeError("E08_SIMULATION_ENGINE_ORIGIN_MISMATCH")
    try:
        body=simulation.simulate(Path(root),date.fromisoformat(day),path)
    except ValueError as exc:
        body={"error":str(exc)}
    print(json.dumps(body,allow_nan=False,separators=(",",":")))

if __name__=="__main__":
    main()
