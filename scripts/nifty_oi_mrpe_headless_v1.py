"""Run frozen MRPE worker with file projection only, no listening socket."""
import argparse
import fcntl
import hashlib
from pathlib import Path
from contextlib import closing
import sys
import threading
import nifty_oi_mrpe_forward_v1 as worker

class Projection(dict):
    def __init__(self,root):
        super().__init__();self.root=root
    def __setitem__(self,key,value):
        if key!="state" or value.get("model")!=worker.MODEL or value.get("observation_only") is not True or value.get("broker_execution_enabled") is not False:
            raise ValueError("UNSAFE_PROJECTION")
        day=worker.stamp(value["updated_at"]).astimezone(worker.IST).date().isoformat()
        if day!=value["session"]:raise ValueError("SESSION_PROJECTION_MISMATCH")
        worker.atomic(self.root/f"status_{day}.json",value)
        super().__setitem__(key,value)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo",type=Path,required=True);p.add_argument("--state-dir",type=Path,required=True);p.add_argument("--check",action="store_true")
    a=p.parse_args();repo=a.repo.resolve();root=a.state_dir.resolve()
    if root==repo or repo in root.parents:raise ValueError("STATE_DIR_MUST_BE_OUTSIDE_REPO")
    sys.path.insert(0,str(repo/"backend"))
    import research_nifty_oi_fec_cec_independent_v1 as common
    import replay_nifty_row_g8_research_v1 as g
    from qualify_nifty_oi_confirmation_timing_v1 import read_observations
    from market_lab import nifty_three_strike_oi_service_v1 as svc,nifty_oi_row_f_shadow_v1 as sh,nifty_oi_quadrant_v1 as q
    for mod in (svc,sh,q):
        src=Path(mod.__file__)
        if hashlib.sha256(src.read_bytes()).hexdigest()!=common.PINS[src.name]:raise ValueError("RUNTIME_PIN_MISMATCH:"+src.name)
    with closing(common.connect(repo/"data/lab.db")) as db:
        if db.execute("PRAGMA query_only").fetchone()[0]!=1:raise ValueError("DATABASE_NOT_QUERY_ONLY")
        db.execute("SELECT id,recorded_at,snapshot,session_date FROM observations LIMIT 0")
    folder=Path(__file__).resolve().parent
    identity=hashlib.sha256(b"".join(x.read_bytes() for x in sorted(folder.glob("*.py")))).hexdigest()
    print("MRPE_HEADLESS_READ_ONLY_RUNTIME_PINS_PASS",identity,flush=True)
    if a.check:return
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (root/"worker.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        worker.run_loop(repo,root,identity,svc,sh,q,common,g,read_observations,Projection(root),threading.Lock())
if __name__=="__main__":main()
