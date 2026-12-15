"""Reviewed observation-only E08 release. No broker transports or trade controls."""
import argparse,fcntl,hashlib,json,os,shutil,subprocess,tempfile,time
from pathlib import Path
from urllib.request import urlopen
BASE="a94e52eba8dbdca2f49d552eee38218d6f0d5267^"
CANDIDATE="6611dbcd27a4fc2d92cdf193a332632fe3872f43"
API="hilega-api.service"
PUB="hilega-policy-observer.service"
COMP="hilega-lifecycle-reference.service"
CHANGED=["backend/market_lab/hilega_rsi_two_route_v1/api.py","hilega_policy_live/publisher.py","frontend/src/hilegaMilegaShadow.tsx"]
ADDED=["backend/market_lab/hilega_e08_spot_trailing_v1.py","backend/market_lab/hilega_e08_native_observation_v1.py","backend/market_lab/hilega_e08_publisher_adapter_v1.py","backend/market_lab/hilega_e08_shadow_api_v1.py","frontend/src/hilegaE08Workspace.tsx"]
FLAG="HILEGA_E08_SHADOW_ENABLED"
def sha(b):return hashlib.sha256(b).hexdigest()
def ctl(*a):return subprocess.check_output(["systemctl","--user",*a],text=True,timeout=90).strip()
def get(path,timeout=10):
    with urlopen("http://127.0.0.1:8123"+path,timeout=timeout) as r:return json.load(r)
def status(timeout=30):return get("/api/live-shadow/hilega-directional/status?fast=true",timeout)
def git(repo,rev,path):return subprocess.check_output(["git","show",rev+":"+path],cwd=repo)
def write(p,data,mode=0o644):
    p.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=p.parent,delete=False) as f:
        t=Path(f.name);f.write(data);f.flush();os.fsync(f.fileno())
    try:t.chmod(mode);os.replace(t,p)
    finally:t.unlink(missing_ok=True)
def snapshot(p):
    return (p.read_bytes(),p.stat().st_mode&0o777) if p.is_file() else None
def unchanged(p,old):return snapshot(p)==old
def flat(s,allow_active_shadow=False):
    if s.get("observation_only") is not True or s.get("execution_enabled") is not False or s.get("paper_order_enabled") is not False:
        raise ValueError("NATIVE_EXECUTION_MODE_CHANGED")
    c=s.get("current",{})
    if c.get("state_available") is not True or s.get("current_session_ready") is not True:
        raise ValueError("NATIVE_STATE_NOT_READY")
    owner=c.get("trade_owner")
    if owner=="NONE":return
    if not allow_active_shadow or owner not in ("BULLISH","BEARISH"):
        raise ValueError("NATIVE_OWNER_NOT_VERIFIED_FLAT")
    print("ACTIVE_SHADOW_OWNER_PRESERVED:",owner,"; E08 applies only to fresh entries",flush=True)

def tree(d):
    return {str(p.relative_to(d)):sha(p.read_bytes()) for p in d.rglob("*") if p.is_file()}
def stage_frontend(repo,stage,review):
    # Earlier UI releases deployed dist from a separate worktree and retained
    # the exact modified workspace source in their recovery receipts.
    live=tree(repo/"frontend/dist")
    candidates=[]
    for receipt in sorted((repo/"data/recovery").glob("hilega-sandbox-direct-buy-*/receipt.json"),reverse=True):
        try:
            data=json.loads(receipt.read_text())
            original=receipt.parent/"built-from/frontend/src/hilegaProductionWorkspace.tsx"
            source=Path(data.get("frontend_source") or repo/"frontend").resolve()
            if original.is_file() and source.is_dir() and source.is_relative_to(Path.home()):
                candidates.append((source,original,receipt))
        except (ValueError,OSError,TypeError):continue
    candidates.append((repo/"frontend",None,None))
    front=None
    for index,(source,override,receipt) in enumerate(candidates[:8]):
        attempt=stage/("frontend-baseline-"+str(index))
        shutil.copytree(source,attempt,ignore=shutil.ignore_patterns("node_modules","dist",".git","*.tsbuildinfo",".env*"))
        if override:write(attempt/"src/hilegaProductionWorkspace.tsx",override.read_bytes())
        print("CHECKING_FRONTEND_BASELINE:",source,"RECEIPT:",receipt,flush=True)
        try:
            subprocess.run(["npm","ci","--no-audit","--no-fund"],cwd=attempt,check=True,timeout=180)
            subprocess.run(["npm","run","build"],cwd=attempt,check=True,timeout=180)
        except subprocess.SubprocessError:
            print("BASELINE_BUILD_FAILED",flush=True);continue
        baseline=tree(attempt/"dist")
        mismatch=[k for k,v in baseline.items() if live.get(k)!=v]
        if mismatch:
            print("BASELINE_MISMATCH:",mismatch[:5],flush=True);continue
        front=attempt
        print("FRONTEND_BASELINE_REPRODUCED:",source,flush=True)
        break
    if front is None:raise ValueError("DEPLOYED_FRONTEND_SOURCE_NOT_REPRODUCED")
    # Preserve all unrelated deployed UI source. Merge only the reviewed E08
    # edit against the exact source just rebuilt.
    rel="frontend/src/hilegaMilegaShadow.tsx"
    target=front/"src/hilegaMilegaShadow.tsx"
    ancestor=git(review,BASE,rel);updated=git(review,CANDIDATE,rel)
    if target.read_bytes()!=ancestor:
        ours=stage/"merge-ours";old=stage/"merge-base";theirs=stage/"merge-theirs"
        write(ours,target.read_bytes());write(old,ancestor);write(theirs,updated)
        merged=subprocess.run(["git","merge-file","-p",str(ours),str(old),str(theirs)],capture_output=True)
        if merged.returncode:raise ValueError("E08_FRONTEND_SOURCE_MERGE_CONFLICT")
        updated=merged.stdout
    write(target,updated)
    component=front/"src/hilegaE08Workspace.tsx"
    if component.exists():raise ValueError("E08_COMPONENT_ALREADY_EXISTS")
    write(component,git(review,CANDIDATE,"frontend/src/hilegaE08Workspace.tsx"))
    subprocess.run(["npm","run","build"],cwd=front,check=True,timeout=180)
    # Save the staged UI source as the verified basis for future rebuilds.
    (stage/"frontend-source-used.txt").write_text(str(source)+"\n")
    return front

def companion(repo,files):
    pid=int(ctl("show",COMP,"-p","MainPID","--value"))
    if pid<=0:raise ValueError("REFERENCE_SERVICE_NOT_RUNNING")
    proc=Path("/proc")/str(pid)
    args=[os.fsdecode(i) for i in (proc/"cmdline").read_bytes().split(b"\0") if i]
    if (proc/"cwd").resolve()!=repo or args.count("--package")!=1 or args.count("--watch")!=1:
        raise ValueError("REFERENCE_INVOCATION_UNRECOGNIZED")
    package=(repo/args[args.index("--package")+1]).resolve(strict=True)
    manifest=package/"manifest.json";cli=package/"cli.py";launcher=package.parent/"lifecycle_reference_service.py"
    if str(launcher) not in args:raise ValueError("REFERENCE_LAUNCHER_MISMATCH")
    before=manifest.read_bytes();m=json.loads(before)
    for group,root in (("runtime",repo),("modules",package)):
        for name,expected in m[group].items():
            p=(root/name).resolve(strict=True)
            if not p.is_relative_to(root) or sha(p.read_bytes())!=expected:raise ValueError("EXISTING_PIN_MISMATCH:"+name)
    touched=[]
    for path,(_,new) in files.items():
        if path.is_relative_to(repo):
            key=str(path.relative_to(repo))
            if key in m["runtime"]:
                m["runtime"][key]=sha(new);touched.append(key)
    if not touched:return None
    if m.get("production_execution_enabled") is not False or m.get("order_actions_available") is not False:
        raise ValueError("COMPANION_AUTHORITY_CHANGED")
    def repin(blob,old,new):
        if blob.count(old.encode())!=1:raise ValueError("UNRECOGNIZED_HASH_BINDING")
        return blob.replace(old.encode(),new.encode(),1)
    after=(json.dumps(m,indent=2,sort_keys=True)+"\n").encode()
    c=cli.read_bytes();l=launcher.read_bytes();cn=repin(c,sha(before),sha(after));ln=repin(l,sha(c),sha(cn))
    compile(cn,str(cli),"exec");compile(ln,str(launcher),"exec")
    for p,b in ((manifest,after),(cli,cn),(launcher,ln)):files[p]=(snapshot(p),b)
    check=list(args);check[check.index("--watch")]="--check";check[0]=str(repo/".venv/bin/python")
    return check
def reuse_frontend(repo,stage,review,prior):
    prior=prior.resolve(strict=True)
    if prior.parent!=repo/"data/recovery" or not prior.name.startswith("e08-observation-"):
        raise ValueError("INVALID_PRIOR_STAGE")
    receipt=json.loads((prior/"receipt.json").read_text())
    # Check all old files are restored, and every saved candidate is intact.
    for i,(name,row) in enumerate(receipt.items()):
        target=Path(name)
        if not target.is_absolute():raise ValueError("INVALID_RECEIPT_PATH")
        old=snapshot(target)
        if (sha(old[0]) if old else None)!=row["before"]:
            raise ValueError("PRIOR_ROLLBACK_SOURCE_CHANGED:"+name)
        if sha((prior/"candidate"/str(i)).read_bytes())!=row["after"]:
            raise ValueError("PRIOR_CANDIDATE_CHANGED:"+name)
    candidates=[]
    for front in prior.glob("frontend-baseline-*"):
        if not (front/"dist/index.html").is_file():continue
        assets=tree(front/"dist")
        if not assets or any(receipt.get(str(repo/"frontend/dist"/name),{}).get("after")!=digest for name,digest in assets.items()):continue
        if (front/"src/hilegaE08Workspace.tsx").read_bytes()!=git(review,CANDIDATE,"frontend/src/hilegaE08Workspace.tsx"):continue
        rel="frontend/src/hilegaMilegaShadow.tsx"
        if sha((front/"src/hilegaMilegaShadow.tsx").read_bytes())!=receipt[str(repo/rel)]["after"]:continue
        candidates.append(front)
    if len(candidates)!=1:raise ValueError("PRIOR_FRONTEND_NOT_UNIQUE")
    front=candidates[0]
    (stage/"frontend-source-used.txt").write_text(str(front)+"\n")
    print("VERIFIED_STAGED_FRONTEND_REUSED:",front,flush=True)
    return front

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--install",action="store_true");ap.add_argument("--reuse-stage",type=Path);ap.add_argument("--allow-active-shadow",action="store_true");a=ap.parse_args()
    repo=Path.home()/"RB-ITOS-AI";review=Path.home()/"RB-ITOS-AI-e08-research"
    repo=repo.resolve(strict=True);review=review.resolve(strict=True)
    os.chdir(repo);root=repo/"data/recovery";root.mkdir(parents=True,exist_ok=True)
    with (root/"e08-observation-install.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        before=status();flat(before,a.allow_active_shadow)
        for u in (API,PUB,COMP):
            if ctl("is-active",u)!="active":raise ValueError("SERVICE_NOT_ACTIVE:"+u)
        stage=Path(tempfile.mkdtemp(prefix="e08-observation-",dir=root));print("STAGE:",stage,flush=True)
        files={}
        for rel in CHANGED+ADDED:
            p=repo/rel;old=snapshot(p);new=git(review,CANDIDATE,rel)
            if rel in CHANGED and (old is None or old[0]!=git(review,BASE,rel)):raise ValueError("SOURCE_DIVERGED:"+rel)
            if rel in ADDED and old is not None:raise ValueError("NEW_FILE_ALREADY_EXISTS:"+rel)
            if rel.endswith(".py"):compile(new,rel,"exec")
            files[p]=(old,new)
        front=reuse_frontend(repo,stage,review,a.reuse_stage) if a.reuse_stage else stage_frontend(repo,stage,review)
        p=repo/"frontend/src/hilegaMilegaShadow.tsx"
        files[p]=(files[p][0],(front/"src/hilegaMilegaShadow.tsx").read_bytes())
        # Add new hashed assets before switching index; retain old assets for existing tabs.
        for p in sorted((front/"dist").rglob("*")):
            if p.is_file():
                target=repo/"frontend/dist"/p.relative_to(front/"dist")
                files[target]=(snapshot(target),p.read_bytes())
        # The main app registers selected native replay endpoints, not the
        # entire native router. Register only E08 before the static UI mount.
        root_api=repo/"backend/market_lab/api.py"
        old=snapshot(root_api)
        anchor=b'    dist = Path("frontend/dist")'
        hook=(b'    from .hilega_e08_shadow_api_v1 import router as _e08_observation_router\n'
              b'    app.include_router(_e08_observation_router, prefix="/api/live-shadow/hilega-rsi-two-route")\n'
              b'    app.openapi_schema=None\n')
        if old is None or old[0].count(anchor)!=1 or b'_e08_observation_router' in old[0]:
            raise ValueError("MAIN_API_E08_REGISTRATION_ANCHOR_MISMATCH")
        if b'    app.mount("/", StaticFiles' not in old[0]:
            raise ValueError("MAIN_API_STATIC_MOUNT_NOT_RECOGNIZED")
        updated=old[0].replace(anchor,hook+anchor,1)
        compile(updated,str(root_api),"exec")
        files[root_api]=(old,updated)
        print("MAIN_API_E08_ROUTES_STAGED",flush=True)
        # Supervisor may reconstruct child environment. Use a dedicated,
        # default-off marker shared by both observation processes instead.
        flag_path=repo/"config/hilega-e08-observation.enabled"
        if flag_path.exists():raise ValueError("E08_MARKER_ALREADY_EXISTS")
        files[flag_path]=(None,b"E08_OBSERVATION_ONLY_V1\n")
        for rel,anchor,replacement in (
            ("backend/market_lab/hilega_e08_shadow_api_v1.py",
             b'return os.getenv("HILEGA_E08_SHADOW_ENABLED","0")=="1"',
             b'return (Path(__file__).resolve().parents[2]/"config/hilega-e08-observation.enabled").is_file() and (Path(__file__).resolve().parents[2]/"config/hilega-e08-observation.enabled").read_bytes()==b"E08_OBSERVATION_ONLY_V1\\n"'),
            ("hilega_policy_live/publisher.py",
             b"if os.getenv('HILEGA_E08_SHADOW_ENABLED','0') == '1':",
             b"if (ROOT/'config/hilega-e08-observation.enabled').is_file() and (ROOT/'config/hilega-e08-observation.enabled').read_bytes()==b'E08_OBSERVATION_ONLY_V1\\n':")
        ):
            target=repo/rel
            original,candidate=files[target]
            if candidate.count(anchor)!=1:raise ValueError("E08_FLAG_ANCHOR_MISMATCH:"+rel)
            candidate=candidate.replace(anchor,replacement,1)
            compile(candidate,rel,"exec")
            files[target]=(original,candidate)
        print("E08_OBSERVATION_MARKER_STAGED",flush=True)
        check=companion(repo,files)
        # Save exact original bytes and candidate before touching live.
        receipt={}
        for i,(p,(old,new)) in enumerate(files.items()):
            dest=stage/"backup"/str(i)
            if old is not None:write(dest,old[0],old[1])
            write(stage/"candidate"/str(i),new)
            receipt[str(p)]=dict(backup=str(dest) if old is not None else None,before=sha(old[0]) if old else None,after=sha(new))
        write(stage/"receipt.json",json.dumps(receipt,indent=2).encode(),0o600)
        print("E08_RELEASE_STAGED",flush=True)
        if not a.install:return
        # No real-order controls are exposed by this tool. Operator must have
        # confirmed no external active/pending/in-flight orders before install.
        flat(status(),a.allow_active_shadow)
        if any(not unchanged(p,old) for p,(old,_) in files.items()):raise ValueError("LIVE_SOURCE_OR_DIST_CHANGED")
        units=[PUB,API]+([COMP] if check else [])
        changed=[];stopped=False
        try:
            stopped=True;ctl("stop",*units)
            for p,(old,new) in sorted(files.items(),key=lambda x:x[0].name=="index.html"):
                if not unchanged(p,old):raise ValueError("INPUT_CHANGED:"+str(p))
                write(p,new,old[1] if old else 0o644);changed.append(p)
            if check:
                evidence=json.loads(subprocess.check_output(check,cwd=repo,text=True,timeout=90))
                if evidence.get("status")!="SERVICE_STARTUP_CHECK_PASS" or evidence.get("database_opened") is not False or evidence.get("token_loaded") is not False:raise ValueError("COMPANION_STARTUP_CHECK_FAILED")
            ctl("daemon-reload");ctl("start",*reversed(units))
            print("SERVICES_STARTED: verifying E08 and native API; please allow up to 180 seconds",flush=True)
            deadline=time.monotonic()+180
            i=0
            while time.monotonic()<deadline:
                i+=1
                print("VERIFY_ATTEMPT:",i,flush=True)
                try:
                    e=get("/api/live-shadow/hilega-rsi-two-route/e08/status",timeout=8)
                    print("E08_API:",e.get("enabled"),e.get("status"),flush=True)
                    schema=get("/openapi.json",timeout=15)
                    expected={"/api/live-shadow/hilega-rsi-two-route/e08/status","/api/live-shadow/hilega-rsi-two-route/e08/replay"}
                    if not expected.issubset(schema.get("paths",{})):raise ValueError("MAIN_API_E08_ROUTES_MISSING")
                    d=status(timeout=15)
                    print("NATIVE_API:",d.get("strategy_version"),d.get("current_session_ready"),flush=True)
                    if all(ctl("is-active",u)=="active" for u in units) and d["strategy_version"]==before["strategy_version"] and all(d.get(k)==before.get(k) for k in ("observation_only","execution_enabled","paper_order_enabled")) and d.get("current_session_ready") is True and e.get("enabled") is True and e.get("execution_enabled") is False and e.get("observation_only") is True:
                        with urlopen("http://127.0.0.1:8123/",timeout=10) as r:served=r.read()
                        if served==(front/"dist/index.html").read_bytes():break
                except Exception as exc:print("VERIFY_RETRY:",type(exc).__name__, "HTTP_CODE:",getattr(exc,"code",None),flush=True)
                time.sleep(2)
            else:raise RuntimeError("POST_INSTALL_VERIFICATION_FAILED")
        except BaseException:
            if stopped:
                print("ROLLBACK_STARTED: wait for original services to restart",flush=True)
                ctl("stop",*units)
                for p in reversed(changed):
                    old,_=files[p]
                    if old is None:p.unlink(missing_ok=True)
                    else:write(p,old[0],old[1])
                ctl("daemon-reload");ctl("start",*reversed(units))
                print("E08_RELEASE_ROLLED_BACK:",stage,flush=True)
            raise
        print(json.dumps(dict(status="E08_OBSERVATION_RELEASE_INSTALLED",backup=str(stage),broker_execution_changed=False,live_shadow_strategy=before["strategy_version"],e08_status=e.get("status"),publisher_feed_certification="PENDING_FIRST_FRESH_OBSERVATION"),indent=2))
if __name__=="__main__":main()
