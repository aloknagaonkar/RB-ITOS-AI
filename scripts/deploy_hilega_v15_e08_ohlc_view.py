"""Pinned, rollback-capable V1.5 E08 historical simulation deploy. Restart API only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from datetime import datetime
from urllib.request import build_opener, ProxyHandler
from urllib.error import HTTPError, URLError

API="hilega-api.service"
ROUTES=("/api/health","/api/config-schema","/api/state?history_limit=1",
        "/api/live-shadow/hilega-pcr/context?horizon=300",
        "/api/live-shadow/hilega-directional/status?fast=true",
        "/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status",
        "/api/nifty-three-strike-oi/data","/api/nifty-three-strike-oi/backtest-ledger")
PINS = {'frontend/src/hilegaHistoricalReplay.tsx': 'd6e7b7e8a08b6a2f362511222139b93fe213d6b417d92a829630c161b39eb022', 'backend/market_lab/hilega_rsi_two_route_v1/e08_ohlc_replay.py': None, 'frontend/src/hilegaV15Simulation.tsx': None, 'backend/market_lab/nifty_three_strike_oi_api_v1.py': 'e29f61ea7c4aa16ce1b4ac9660a22f5c5e33eb53471d02dcc5b136852d10ebdc', 'backend/market_lab/hilega_v15_e08_ohlc_api_v1.py': None}
CANDIDATE = {'frontend/src/hilegaHistoricalReplay.tsx': '5a0995632c7ed8c918b024b6389228d0aa6aa4f37f2ab11f40ce914a8975d26b', 'backend/market_lab/hilega_rsi_two_route_v1/e08_ohlc_replay.py': '8f9d67dc55d2824430ba33643bcc16648b138515c731c90e8da7bf220f0f76dc', 'frontend/src/hilegaV15Simulation.tsx': '4cc5ecfbd0cd0befe9032a7eb7a4e3f972835243fb2acd2b8408613cc59f7dbc', 'backend/market_lab/nifty_three_strike_oi_api_v1.py': 'e8c02e9f126aac0d4588f4f7ecd3490b75dd3412d7efccaa98ded437ababaaec', 'backend/market_lab/hilega_v15_e08_ohlc_api_v1.py': '7aa01064d54c86f1ab763afa5a9b8f83e386b1d4921d63ed179e10054001d963'}

def need(v,msg):
    if not v:raise RuntimeError(msg)

def sha(p):
    need(p.is_file() and not p.is_symlink(),"NOT_REGULAR:"+str(p))
    return hashlib.sha256(p.read_bytes()).hexdigest()

def ctl(*args):
    return subprocess.check_output(["systemctl","--user",*args],text=True,timeout=60).strip()

def identity(u):
    return ctl("show",u,"-p","ActiveState,MainPID,InvocationID,NRestarts","--value")

def protected():
    units=ctl("list-units","--type=service","--state=running","--no-legend","--plain").splitlines()
    names={line.split()[0] for line in units if line.strip() and line.split()[0]!=API}
    names.update(("hilega-e08-lifecycle-v1.service","hilega-e08-validation-monitor.service","nifty-three-strike-oi-worker.service"))
    return {u:identity(u) for u in sorted(names) if u.startswith(("hilega-","nifty-"))}

def get(path):
    opener=build_opener(ProxyHandler({}))
    for delay in (0,2,4,8,8,8,8,8):
        if delay:time.sleep(delay)
        try:
            with opener.open("http://127.0.0.1:8123"+path,timeout=15) as r:
                data=r.read()
                print("ROUTE_HTTP_200",path,flush=True)
                return data
        except HTTPError as e:
            if e.code not in (429,502,503,504):
                raise RuntimeError(f"ROUTE_HTTP_{e.code} {path}: {e.read(1000).decode(errors='replace')}") from e
        except (URLError,TimeoutError):pass
        print("ROUTE_RETRY",path,flush=True)
    raise RuntimeError("API_ROUTE_NOT_READY:"+path)


SIM="/api/live-shadow/hilega-rsi-two-route/e08/ohlc-simulation?session_date=2026-12-22&price_path="
def smoke(repo,new=False):
    for path in ROUTES:
        raw=get(path)
        if path=="/api/health":need(json.loads(raw)=={"status":"ok","execution":"not_enabled"},"EXECUTION_GUARD")
    for path in ("/api/nifty-three-strike-oi/trades","/api/live-shadow/hilega-rsi-two-route/trades"):
        need(json.loads(get(path)).get("execution_enabled") is False,"MONITOR_EXECUTION_GUARD")
    if new:
        for path in ("OHLC","OLHC"):
            result=json.loads(get(SIM+path))
            need(result.get("model")=="HILEGA_V15_E08_20_20_OHLC_SIMULATION_V1" and
                 result.get("price_path")==path and result.get("profile")=="20/20" and
                 result.get("session_date")=="2026-12-22" and result.get("status")=="COMPLETE" and
                 result.get("observation_only") is True and result.get("recorded_live") is False and
                 result.get("execution_enabled") is False and len(result["audit"])==125,"SIMULATION_SCHEMA")
            print("SIMULATION_SMOKE_PASS",path,result["summary"]["trades"],flush=True)

def atomic(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix="."+dst.name+".",dir=dst.parent);os.close(fd)
    try:shutil.copy2(src,tmp);os.replace(tmp,dst)
    finally:Path(tmp).unlink(missing_ok=True)


def pins(repo,package):
    for rel,h in PINS.items():
        live=repo/rel
        if h is None:need(not live.exists() and not live.is_symlink(),"NEW_FILE_EXISTS:"+rel)
        else:need(sha(live)==h,"LIVE_SOURCE_HASH_MISMATCH:"+rel)
        need(sha(package/rel)==CANDIDATE[rel],"CANDIDATE_HASH_MISMATCH:"+rel)
    need(sha(package/"scripts/qualify_hilega_combined_v1_5.py")=="6c7bf494424c6c7428dfc773d816345cf862d58e6128122bfa296e051414304a","QUALIFIED_RUNNER_HASH_MISMATCH")
    # Preserve deployed strategy, E08 lifecycle and previous replay versions.
    return engine_snapshot(repo)

def engine_snapshot(repo):
    current={}
    rel="backend/market_lab/hilega_rsi_two_route_v1/api.py"
    current[rel]=sha(repo/rel)
    need(current[rel]=="137487ced88d00bc2eafcfef8a120dbade6137db334e28969cf55838eab42826","HILEGA_ROUTE_BASELINE_CHANGED")
    for rel,allowed in ENGINE_PINS.items():
        h=sha(repo/rel)
        need(h in allowed,"ENGINE_PIN_MISMATCH:"+rel+" actual="+h)
        current[rel]=h
    return current

# Exact candidate and published-install variants; only verified EOF blank-line differences.
ENGINE_PINS = {'backend/market_lab/hilega_rsi_two_route_v1/entry_filters.py': ('b985228d8e0b6fddab375502674daa491b49853e38f73e3606b8e870698e320d', 'fb9d820b3846ba0de027a438cca33684c8eb7f959818d4256f795d741789e57a'), 'backend/market_lab/hilega_rsi_two_route_v1/reference.py': ('0160798e98560281a453a4a837d8b2fae6719cfc63d414e3487b6c4520646f76', '0b42caf05cb560f8d1748196cd1df4d13022e9f0f328a96545f2570df5738904'), 'backend/market_lab/hilega_rsi_two_route_v1/data.py': ('20edc1d4556da74203d14e4d379a499e0d34e387247bc4608e28625a3db48815',), 'backend/market_lab/hilega_rsi_two_route_v1/entry_routes.py': ('6ea50a87f541c66132ae530ead2e070c8113c7a504848b26d329e2540b80008c', 'c86eacb6b5c33558a8f27b7000d2c9fcc7f9326fc987369493f530e3ac723a8f'), 'backend/market_lab/hilega_rsi_two_route_v1/zone_clearance.py': ('866d6a4d8bfd06150a5968bde519ecc451422e58704accb5b995c965a2eb75ef', '996acd4a5d8a9aad10255eae8d8375f4cdc8a05918cce1229f9139259f999a9c'), 'backend/market_lab/hilega_rsi_two_route_v1/calendar.py': ('423ea2347fbefec8d0ac0728275945930eddba868c17439889c56b931ab73782', '4a7d9a2253be20039eadd1496f7050c2340faa4a4d143df98df103dbc0d6d446'), 'backend/market_lab/hilega_rsi_two_route_v1/policy.py': ('96e46f62b76068c7cbf272019b408d3280f229e963f688687a007421564ec1f7',), 'backend/market_lab/hilega_rsi_two_route_v1/engine.py': ('a94981b3c833ca0fa242f639597c3f28a0edbb98d7d629ca4cee6431bef2c2ac',), 'backend/market_lab/hilega_rsi_two_route_v1/engine_core.py': ('c9222707f75c5e8685e030d06b71f3ce59c72a161f0d324c8e51a7f6afa1cfaa',), 'backend/market_lab/hilega_rsi_two_route_v1/live.py': ('0484b4d65b0a4fd541e4fbe12262672e057588f4a2fbe4764c5e54bf6787a22d', '605ce58b78cba609f1df8c55583b0f0ba3ec9758488f739f505165f13834eeaf'), 'backend/market_lab/hilega_rsi_two_route_v1/old_policy_302.py': ('592284d3eabba207cfa9c8d5ad455c2ebd0111b95bc98410a1ec39b0a77a8535',), 'backend/market_lab/hilega_rsi_two_route_v1/combined_base.py': ('2367bb7894f9b085e6296946ed70600746a0d3fad9b5a24a2f2c34d54bf5348a',), 'backend/market_lab/hilega_rsi_two_route_v1/native_replay.py': ('7792dfb63410ce09815b93cdf1c4b7cfa5dcdecb965b827cef792c5496780446', 'd05d53bf208a37970c93d5db2cea094e9f75e2e8e40dc3a8dc6c4812b294bcbb'), 'backend/market_lab/hilega_rsi_two_route_v1/native_inputs.py': ('cacbb7046726edb98696e977f998aca3756fc41099e5e3c4c3b5746931190518',), 'backend/market_lab/hilega_rsi_two_route_v1/__init__.py': ('fc05e49f9d887de5e4bdb3ae135aa48b339e299c9aba20540409576aa3ad650d',), 'backend/market_lab/hilega_rsi_two_route_v1/owned_exit.py': ('402fdac98ab36d3a540a36ee2f0b90d6ae2fccd60b25eccad43afa4061f95333', '7275b335a4f47b28f1b68ed6a81a1c7c9874858f0193d9274971bdaff60ef366')}
def main():
    p=argparse.ArgumentParser();p.add_argument("--repo",type=Path,required=True);p.add_argument("--package",type=Path,required=True);p.add_argument("--apply",action="store_true")
    a=p.parse_args();repo=a.repo.resolve();package=a.package.resolve();os.umask(0o077)
    engine_before=pins(repo,package);print("EXACT_SOURCE_PINS_PASS",flush=True)
    smoke(repo)
    before=protected();api_before=identity(API)
    backup=Path(tempfile.mkdtemp(prefix="hilega-v15-e08-replay-backup-"+datetime.now().strftime("%Y%m%d-%H%M%S")+"-",dir=Path.home()))
    for rel,h in PINS.items():
        if h is not None:
            (backup/rel).parent.mkdir(parents=True,exist_ok=True);shutil.copy2(repo/rel,backup/rel)
    shutil.copytree(repo/"frontend/dist",backup/"frontend/dist")
    (backup/"manifest.json").write_text(json.dumps({"baseline":PINS,"protected":before,"api":api_before,"engine_sha256":engine_before}))
    print("BACKUP_DIRECTORY:",backup,flush=True)
    with tempfile.TemporaryDirectory(prefix="hilega-v15-e08-replay-stage-") as temp:
        stage=Path(temp);front=stage/"frontend"
        shutil.copytree(repo/"frontend",front,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo"))
        shutil.copytree(repo/"backend",stage/"backend",ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
        for rel in PINS:
            dst=stage/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(package/rel,dst)
        tests=stage/"tests";tests.mkdir()
        (stage/"scripts").mkdir()
        shutil.copy2(package/"scripts/qualify_hilega_combined_v1_5.py",stage/"scripts")
        shutil.copy2(package/"tests/test_hilega_v15_e08_ohlc_view.py",tests)
        env=dict(os.environ,HILEGA_REPLAY_QUAL_REPO=str(repo))
        subprocess.run([str(repo/".venv/bin/python"),"-I","-B","-u",str(tests/"test_hilega_v15_e08_ohlc_view.py")],cwd=stage,env=env,check=True)
        subprocess.run(["npm","ci","--no-audit","--no-fund"],cwd=front,check=True)
        subprocess.run(["npm","run","build"],cwd=front,check=True)
        dist=front/"dist";need((dist/"index.html").is_file(),"BUILD_INDEX_MISSING")
        print("STAGED_FRONTEND_BUILD_AND_TESTS_PASS",flush=True)
        if not a.apply:return
        need(pins(repo,package)==engine_before,"ENGINE_CHANGED_DURING_QUALIFICATION");need(protected()==before and identity(API)==api_before,"SERVICE_CHANGED_DURING_QUALIFICATION")
        live_dist=repo/"frontend/dist"
        need(sha(live_dist/"index.html")==sha(backup/"frontend/dist/index.html"),"LIVE_INDEX_CHANGED")
        assets=[x for x in dist.rglob("*") if x.is_file() and x!=dist/"index.html"]
        for x in assets:
            dst=live_dist/x.relative_to(dist)
            if dst.exists():need(sha(dst)==sha(x),"ASSET_COLLISION:"+str(dst))
        restarted=False
        try:
            for x in assets:
                dst=live_dist/x.relative_to(dist)
                if not dst.exists():atomic(x,dst)
            for rel in PINS:atomic(package/rel,repo/rel)
            # Keep old index available until new API routes are serving.
            restarted=True
            ctl("restart",API)
            smoke(repo,True)
            atomic(dist/"index.html",live_dist/"index.html")
            smoke(repo,True)
            need(protected()==before,"PROTECTED_SERVICE_CHANGED")
            need(engine_snapshot(repo)==engine_before,"ENGINE_CHANGED")
            for rel,h in CANDIDATE.items():need(sha(repo/rel)==h,"POST_HASH_MISMATCH:"+rel)
        except BaseException:
            for rel,h in PINS.items():
                if h is None:(repo/rel).unlink(missing_ok=True)
                else:atomic(backup/rel,repo/rel)
            atomic(backup/"frontend/dist/index.html",live_dist/"index.html")
            if restarted:
                ctl("reset-failed",API);ctl("restart",API)
            smoke(repo)
            print("ROLLBACK_PASS",flush=True);raise
    print("DEPLOYMENT_PASS",json.dumps(dict(backup=str(backup),restarted_only=API,protected_services_unchanged=True,
        existing_assets_retained=True,observation_only=True,profile="20/20",files=CANDIDATE)),flush=True)

if __name__=="__main__":main()
