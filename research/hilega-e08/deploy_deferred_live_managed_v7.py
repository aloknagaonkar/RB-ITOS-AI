#!/usr/bin/env python3
"""One-time late premarket E08 V2 cutover for 2026-12-21.
Only if flat, paused, and still before the scheduled warmup.

Dec20: install the qualified code and native matched-shadow V2 marker while
flat, preserve the expired capture and historical combined view, and schedule
Dec21 premarket activation. Dec21: verify installed bindings, roll over the
approved closed source only if required and start the isolated new session.
Never arm the broker controller or mutate native strategy ownership.
"""
import argparse,base64,fcntl,hashlib,importlib,importlib.util,json,os,shlex,shutil,sqlite3,stat,subprocess,sys,tempfile,time,types
from datetime import date,datetime,timedelta,time as clock,timezone
from pathlib import Path
from urllib.request import urlopen
from zoneinfo import ZoneInfo
# Embedded payload assembled from reviewed local source.
DAY="2026-12-21";PREVIOUS="2026-12-18";NIGHT="2026-12-20";IST=ZoneInfo("Asia/Kolkata")
BASE="56438e223590eb4a468b9c290a0af62d8978194a"
TARGET="cb276e62194e846a0c0245abda439b89c4c9094f";TREE="01226c8d912f17295f26ca0f79679da90806cd26"
POLICY="DEFER_AND_RECHECK_FRESH_SPOT_V2"
OLD_REPORT="e08-20-20-live-validation.thfmolrj"
QUAL_RESULT="e08-deferred-exit-qualification.jedk6i0d"
QUAL_SHA="9f31b0b5f9e607c2efb96f094283b7253af3fde5260af717b120969af19d03eb"
OLD_CAPTURE="e08-independent-feed-cutover.w5ptfwkh"
ACTIVATION_UNIT="hilega-e08-deferred-activation-20261221";STATE_NAME=".hilega-e08-deferred-activation-20261221"
API="hilega-api.service";COMP="hilega-lifecycle-reference.service";SOURCE="hilega-production-source-worker.service"
PUB="hilega-policy-observer.service";NATIVE="hilega-observation-analytics.service"
CAPTURE_UNIT="hilega-e08-independent-feed-capture-20261221.service"
VALIDATOR_UNIT="hilega-e08-profile-validation-20261221.service"
BASE_URL="/api/live-shadow/hilega-rsi-two-route/e08"
MARKER="config/hilega-e08-native-shadow.enabled"
PROFILE="config/hilega-e08-validation-profile.enabled"
CAPTURE_MARKER="config/hilega-e08-independent-feed.enabled"
POLICY_MARKER="config/hilega-e08-native-boundary-policy.enabled"
POINTER="config/hilega-e08-combined-live-view.json"
ARCHIVE="config/hilega-e08-combined-live-view-2026-12-18.json"
POLICY_BODY=("E08_NATIVE_BOUNDARY_POLICY_V2\n"+POLICY+"\n").encode()
MODULES=("hilega_e08_spot_trailing_v1","hilega_e08_native_exit_candidate_v1",
         "hilega_three_minute_v1.hilega_combined_policy_v1","hilega_e08_native_observation_v1",
         "hilega_e08_native_shadow_ledger_v1","hilega_e08_independent_combined_v1",
         "hilega_e08_trade_audit_v1","hilega_e08_shadow_api_v1")
def need(ok,reason):
    if not ok:raise RuntimeError(reason)
def sha(raw):return hashlib.sha256(raw).hexdigest()
def module(name,raw):
    m=types.ModuleType(name);m.__package__=name.rpartition(".")[0];sys.modules[name]=m
    exec(compile(raw,"<"+name+">","exec"),m.__dict__)
    if m.__package__:setattr(importlib.import_module(m.__package__),name.rsplit(".",1)[-1],m)
    return m

def late_gate(deadline,reason,now=None):
    now=now or datetime.now(IST)
    need(now.date().isoformat()==DAY and now.time()<deadline,reason)

def window(night=False,now=None):
    now=now or datetime.now(IST)
    if night:
        need(now.date().isoformat()==NIGHT and now.time()>=clock(15,40),"RUN_NIGHT_INSTALL_ON_2026_12_20_AFTER_1540_IST")
    else:
        late_gate(clock(8,40),"LATE_PREMARKET_WINDOW_ENDED_0840_IST",now)

def private_directory(B,path,home,prefix):
    B.safe_path(path);st=path.stat()
    need(path.parent==home and path.name.startswith(prefix) and stat.S_ISDIR(st.st_mode) and st.st_uid==os.getuid()
         and stat.S_IMODE(st.st_mode)&0o077==0,"PRIVATE_DEPLOYMENT_DIRECTORY_REQUIRED")
    return path

def read_receipt(B,home,repo):
    state=private_directory(B,home/STATE_NAME,home,STATE_NAME)
    r=json.loads(B.read(state/"INSTALL.json"))
    need(r["phase"]=="E08_CODE_DEPLOYMENT_PASS" and r["session"]==DAY and r["policy"]==POLICY
         and r["broker_execution_enabled"] is False and r["controller_mode"]=="PAUSED" and r["capture_initialized"] is False
         and r["qualification_sha256"]==QUAL_SHA and r["launcher_sha256"]==sha(B.read(state/"launcher.py"))
         and r["launcher_sha256"]==sha(Path(__file__).read_bytes()),"NIGHT_INSTALL_RECEIPT_CHANGED")
    report=private_directory(B,Path(r["report_directory"]),home,"e08-deferred-live-cutover.")
    tx=json.loads(B.read(report/"TRANSACTION.json"))
    need(tx==r,"NIGHT_TRANSACTION_MISMATCH")
    ref=json.loads(B.read(report/"REFERENCE-SUCCESSOR.json"))
    need(sha(B.read(report/"REFERENCE-SUCCESSOR.json"))==r["reference_receipt_sha256"],"REFERENCE_RECEIPT_CHANGED")
    successor=private_directory(B,Path(ref["successor_launcher"]).parent,home,"hilega-lifecycle-e08-successor.")
    for path,key in ((successor/"lifecycle_reference_service.py","launcher_sha256"),(successor/"package/cli.py","cli_sha256"),(successor/"package/manifest.json","manifest_sha256")):
        need(sha(B.read(path))==ref[key],"STAGED_REFERENCE_CHANGED")
    for rel,digest in r["installed_files"].items():
        p=Path(rel);need(p.is_absolute() and (p.is_relative_to(repo) or p==home/".config/systemd/user"/(COMP+".d")/B.REFERENCE_DROPIN),"INVALID_RECEIPT_FILE")
        need(sha(B.read(p))==digest,"STAGED_FILE_CHANGED:"+rel)
    for rel,record in INSTALL.items():
        need(r["installed_files"].get(str(repo/rel))==record["after"],"STAGED_INSTALL_PIN_MISSING:"+rel)
    need(B.read(repo/POLICY_MARKER)==POLICY_BODY,"NIGHT_POLICY_MARKER_CHANGED")
    return r,successor.name

def recovery_payload(night,installed):
    raw=SOURCES["source_rollover"].decode()
    record=INSTALL["hilega_policy_live/publisher.py"]
    if installed:
        need(raw.count(record["before"])==1,"PUBLISHER_RECOVERY_PIN_NOT_UNIQUE")
        raw=raw.replace(record["before"],record["after"],1)
    if night:
        pairs=[
            ('DAY="2026-12-21"','DAY="2026-12-20"'),
            ('now.time()<clock(8,0)','now.time()>=clock(15,40)'),
            ('check("before",pid,rollover);authorize(repo,obs["pid"]);protect();journals();pins();supervise();window()',
             'need(not a.apply,"NIGHT_SOURCE_RESTART_FORBIDDEN");check("before",pid,rollover);protect();journals();pins();supervise();window()')]
        for before,after in pairs:
            need(raw.count(before)==1,"NIGHT_RECOVERY_TRANSFORM_CHANGED")
            raw=raw.replace(before,after,1)
    if not night:
        # Permit the sealed source helper only until 08:33, and forbid its
        # restart after 08:29. No execution-related settings are changed.
        before='now.time()<clock(8,0)'
        need(raw.count(before)==1,"SOURCE_CLOCK_GATE_NOT_UNIQUE")
        raw=raw.replace(before,'now.time()<clock(8,33)',1)
        before='            systemctl("restart",SOURCE)'
        need(raw.count(before)==1,"SOURCE_RESTART_GATE_NOT_UNIQUE")
        raw=raw.replace(before,
            '            need(datetime.now(IST).time()<clock(8,29),"LATE_SOURCE_RESTART_WINDOW_ENDED")\n'+before,1)
    if not night:
        pairs=[
            ('protected[OBSERVER]["ActiveState"]=="inactive"','protected[OBSERVER]["ActiveState"]=="active" and int(protected[OBSERVER]["MainPID"])>0'),
            ('sh=flat();obs=observer_identity(repo,python)','sh=flat();obs=observer_identity(repo,python)\n        need(int(protected[OBSERVER]["MainPID"])==obs["supervisor"]["pid"],"SYSTEMD_OBSERVER_PID_MISMATCH")\n        need(row["session_date"]==DAY,"LATE_SOURCE_CURRENT_SESSION_REQUIRED")'),
            ('if not a.apply:return 0','need(not a.apply,"LATE_SOURCE_RESTART_FORBIDDEN");return 0')]
        for before,after in pairs:
            need(raw.count(before)==1,"SYSTEMD_SOURCE_HELPER_TRANSFORM_CHANGED")
            raw=raw.replace(before,after,1)
    return raw.encode()

def observer_binding(B,repo):
    fields=("LoadState","ExecStart","WorkingDirectory","FragmentPath","DropInPaths",
            "RequiredBy","BoundBy","ConsistsOf","PropagatesStopTo")
    p=B.props(PUB,*fields)
    need(p["LoadState"]=="loaded" and p["WorkingDirectory"]==str(repo) and p["FragmentPath"],
         "SYSTEMD_OBSERVER_UNIT_BINDING_INVALID")
    need(not any(p[k].strip() for k in ("RequiredBy","BoundBy","ConsistsOf","PropagatesStopTo")),
         "SYSTEMD_OBSERVER_STOP_PROPAGATION_UNSAFE")
    p["ExecStart"]=p["ExecStart"].split(" ; start_time=",1)[0]
    # The native systemd service may use a persistent wrapper; the exact
    # process and cgroup are checked independently before and after restart.
    p["unit_file_hashes"]={name:sha(B.read(Path(name))) for name in
                          [p["FragmentPath"],*shlex.split(p["DropInPaths"])]}
    return p

def managed_observer(B,repo,python,s):
    sup=s["supervisor"];pid=sup["pid"];child=s["pid"]
    unit=B.props(PUB,"LoadState","ActiveState","SubState","MainPID","ControlGroup")
    need(unit["LoadState"]=="loaded" and unit["ActiveState"]=="active" and unit["SubState"]=="running"
         and int(unit["MainPID"])==pid and sup["child_pid"]==child and sup["root"]==str(repo)
         and unit["ControlGroup"].endswith("/"+PUB),"SYSTEMD_OBSERVER_IDENTITY_MISMATCH")
    for proc_id,expected,tail in ((pid,repo/"scripts/hilega_policy_observer_service.py",["run"]),
                                  (child,repo/"hilega_policy_live/publisher.py",[])):
        proc=Path("/proc")/str(proc_id)
        args=[os.fsdecode(x) for x in (proc/"cmdline").read_bytes().split(b"\0") if x]
        need(proc.stat().st_uid==os.getuid() and (proc/"cwd").resolve()==repo and args[0]==str(python)
             and str(expected) in args and args[args.index(str(expected))+1:]==tail
             and all(a in ("-I","-B","-u","-Iu","-Bu") for a in args[1:args.index(str(expected))]),
             "SYSTEMD_OBSERVER_COMMAND_MISMATCH")
        need(any(row.split(":",2)[-1]==unit["ControlGroup"] for row in (proc/"cgroup").read_text().splitlines()),
             "SYSTEMD_OBSERVER_CGROUP_MISMATCH")
    return unit

def closed_night_sample(B,R,e,rc,pid,repo,day):
    # A fresh heartbeat for a previous-date lease is expected on a weekend.
    # Never label it production-ready: independently read the exact sealed
    # paused DB and require the mismatch reason before allowing CODE ONLY.
    row=R.database_safety(repo/"data/research/hilega-production-workspace/sim.sqlite")
    need(row["pid"]==pid and row["phase"]=="RUNNING" and PREVIOUS<=row["session_date"]<=day,
         "NIGHT_SOURCE_LEASE_NOT_VERIFIED")
    if row["session_date"]!=day:
        need(rc==1 and e["status"]=="WORKER_HEALTH_REQUIRES_REVIEW" and e["bridge_health"]["status"]=="SESSION_MISMATCH"
             and e["production_ready"] is False and e["fresh_signal_admission_verified"] is False,
             "NIGHT_SOURCE_MISMATCH_NOT_SAFE")
        # The same core controller validations and journal catch-up rules still
        # apply. Normalize only the expected outside-session lease result.
        normalized=dict(e,status="PAUSED_SAFE_WAITING_FOR_FRESH_SOURCE")
        if e["journal_tail_remaining_records"]>=0:
            return B.controller_sample(normalized,0,pid)
        return B.controller_sample(e,rc,pid)
    return B.controller_sample(e,rc,pid)

def verified_result(home,B):
    result=home/QUAL_RESULT/"RESULT.json";raw=B.read(result)
    need(sha(raw)==QUAL_SHA,"DEC18_QUALIFICATION_REPORT_CHANGED")
    r=json.loads(raw);m=r["candidate_models"]["combined-20-20"]
    need(r["boundary_policy"]==POLICY and r["legacy_trade_parity"] is True and r["raw_capture_tape_verified"] is True
         and r["new_audits_verified"] is True and len(r["new_20_20_audits"])==8 and m["closed_trades"]==8
         and m["e08_exits"]==4 and m["net_modeled_nifty_points"]==31.4 and not m["block_reasons"]
         and r["broker_execution_enabled"] is False and r["live_activation_authorized"] is False,"QUALIFICATION_NOT_VERIFIED")

def verify_checkout(B,repo,qual):
    need(B.git(repo,"rev-parse","HEAD").decode().strip()==BASE and B.git(qual,"rev-parse","HEAD").decode().strip()==TARGET
         and B.git(qual,"rev-parse","HEAD^{tree}").decode().strip()==TREE,"RELEASE_IDENTITY_CHANGED")
    need(not B.git(qual,"diff","HEAD","--name-only","--","backend","hilega_policy_live","research/hilega-e08").strip(),"QUALIFICATION_SOURCE_CHANGED")

def prepare_seed(B,home,repo,qual,stage):
    # Use the original verified legacy ledger and exactly its completed 1m
    # candles, never replay fills or a forming candle. Preserve original caches.
    prior=module("historical_verifier",SOURCES["historical_verifier"])
    historical=home/OLD_REPORT;prior.load_pins(historical,qual)
    M=sys.modules["market_lab.hilega_e08_independent_combined_v1"]
    V=sys.modules["live_profile_validation"]
    raw=B.read(historical/"warmup.json");plan=json.loads(B.read(historical/"PLAN.json"));seed=json.loads(raw)
    need(sha(raw)==plan["seed_hash"] and len(seed)==2500,"DEC18_WARMUP_CHANGED")
    old,ls,events,_=prior.replay_ledger(historical/"legacy"/M.LEDGER_NAME,False,"40/20",seed,M)
    need(old["ledger_hash"]=="b58b6e2d995d5f5d59a7c546bc32208b4c48a3bc3cdc3c60dc34b157469300d2"
         and len(events)==125 and old["owner"]=="NONE","DEC18_ORIGINAL_LEDGER_CHANGED")
    proof=prior.verify_market(repo/"data/live-observation/hilega-directional-market-evidence-v1"/(PREVIOUS+".jsonl"),5363,events,V,M)
    need(proof["final_record_hash"]=="3bfcc818f139b0945aa8fe04bc551c92f240b9d1356f162a6fc21c39390ed91d","DEC18_CANDLE_PROOF_CHANGED")
    final=events[-1];need(final["boundary"].startswith(PREVIOUS+"T15:30:00") and len(final["minutes"])==375,"COMPLETE_DEC18_CANDLES_REQUIRED")
    # In-memory aggregation from the original OHLC-only verified input.
    rows=final["minutes"];start=datetime.fromisoformat(PREVIOUS+"T09:15:00+05:30")
    for i,r in enumerate(rows):need(M.local(r["timestamp"])==start+timedelta(minutes=i),"DEC18_MINUTE_GRID_CHANGED")
    new=[]
    for i in range(0,375,3):
        a,b,c=rows[i:i+3]
        new.append(dict(start=M.local(a["timestamp"]).isoformat(),open=float(a["open"]),high=float(max(x["high"] for x in (a,b,c))),
                        low=float(min(x["low"] for x in (a,b,c))),close=float(c["close"])))
    from market_lab.hilega_three_minute_v1.warmup import required_sessions
    old_days=required_sessions(date.fromisoformat(PREVIOUS));days=required_sessions(date.fromisoformat(DAY))
    need(days==old_days[1:]+[date.fromisoformat(PREVIOUS)],"WARMUP_SESSION_ROLLOVER_MISMATCH")
    candidate=seed[125:]+new;need(len(candidate)==2500,"INVALID_ROLLED_WARMUP")
    for i,d in enumerate(days):
        block=candidate[i*125:(i+1)*125];opening=datetime.combine(d,clock(9,15),IST)
        need(all(M.local(b["start"])==opening+timedelta(minutes=3*j) for j,b in enumerate(block)),"INVALID_ROLLED_GRID")
    B.save(stage/"warmup.json",candidate)
    print("VERIFIED_NEXT_SESSION_WARMUP:",len(days),"sessions",len(candidate),"bars",flush=True)

def stage_payload(B,stage):
    for name,raw in STAGE.items():
        need(Path(name).name==name and sha(raw)==STAGE_HASHES[name],"STAGE_PAYLOAD_CORRUPT")
        B.atomic(stage/name,raw)
def load_stage(B,stage,qual):
    sys.path[:0]=[str(qual/"backend"),str(qual),str(stage)]
    for name,expected in STAGE_HASHES.items():need(sha(B.read(stage/name))==expected,"PRIVATE_STAGE_CHANGED:"+name)
    for name in MODULES:
        full="market_lab."+name;leaf=full.rsplit(".",1)[1]
        path=stage/(leaf+".py")
        spec=importlib.util.spec_from_file_location(full,path)
        m=importlib.util.module_from_spec(spec);sys.modules[full]=m;spec.loader.exec_module(m)
        setattr(importlib.import_module(full.rpartition(".")[0]),leaf,m)
def worker(B,stage,repo,qual):
    window();verify_checkout(B,repo,qual)
    need(stage.parent==Path.home() and stage.name.startswith("e08-20-20-live-validation.") and stat.S_IMODE(stage.stat().st_mode)&0o077==0
         and stage.stat().st_uid==os.getuid(),"VALIDATOR_DIRECTORY_INVALID")
    plan=json.loads(B.read(stage/"PLAN.json"))
    need(plan["session"]==DAY and plan["repo"]==str(repo) and plan["qualified"]==str(qual)
         and plan["boundary_policy"]==POLICY and plan["seed_hash"]==sha(B.read(stage/"warmup.json")),"VALIDATOR_PLAN_CHANGED")
    capture=Path(plan["capture"]);need(capture==stage/"capture" and B.read(repo/CAPTURE_MARKER)==("E08_INDEPENDENT_SPOT_CAPTURE_ONLY_V1\n"+DAY+"\n").encode()
         and B.read(repo/POLICY_MARKER)==POLICY_BODY and B.read(repo/MARKER)==b"E08_NATIVE_MATCHED_SHADOW_ONLY_V1\n","VALIDATOR_MARKER_CHANGED")
    c=json.loads(B.read(capture/"capture-status.json"))
    need(c["session"]==DAY and c["capture_only"] is True and c["execution_enabled"] is False and c["status"]=="WAITING_FOR_SESSION"
         and c["records"]==0 and c["invalid_frames"]==0 and c["sender"]["connected"] is True,"CAPTURE_NOT_READY_FOR_VALIDATOR")
    load_stage(B,stage,qual)
    from live_profile_validation import live
    live(repo,stage,DAY,capture,json.loads(B.read(stage/"warmup.json")),boundary_policy=POLICY)

def run(B,apply,repo,qual,python,*,night=False,activate=False):
    home=Path.home();gate=lambda:window(night);gate();verify_checkout(B,repo,qual);verified_result(home,B)
    state_path=home/STATE_NAME
    already=activate
    if night or not already:
        need(not state_path.exists() and not state_path.is_symlink(),"NIGHT_INSTALL_STATE_EXISTS_USE_ACTIVATE")
    receipt=None
    if already:receipt,reference_dir=read_receipt(B,home,repo)
    backup=Path(tempfile.mkdtemp(prefix="e08-deferred-live-cutover.",dir=home))
    stage=Path(tempfile.mkdtemp(prefix="e08-20-20-live-validation.",dir=home))
    print("REPORT_DIRECTORY:",backup,"VALIDATOR_DIRECTORY:",stage,flush=True)
    # Prep is read-only with respect to the existing services, caches, and data.
    B.OLD_REFERENCE_DIR=reference_dir if already else "hilega-lifecycle-e08-successor.zuqibg_h"
    t=json.loads(B.read(home/"e08-trade-audit-cutover.c06e3wbw/TRANSACTION.json"))
    need(t["phase"]=="E08_TRADE_AUDIT_DEPLOYMENT_PASS" and t["broker_execution_enabled"] is False,"PREVIOUS_DEPLOYMENT_UNVERIFIED")
    need(B.read(repo/MARKER)==b"E08_NATIVE_MATCHED_SHADOW_ONLY_V1\n" and B.read(repo/PROFILE)==b"E08_VALIDATION_PROFILE_V1\n20/20\n"
         and B.read(repo/CAPTURE_MARKER)==b"E08_INDEPENDENT_SPOT_CAPTURE_ONLY_V1\n2026-12-18\n" and (B.read(repo/POLICY_MARKER)==POLICY_BODY if already else B.snapshot(repo/POLICY_MARKER) is None) and B.snapshot(repo/ARCHIVE) is None,
         "PREVIOUS_MARKER_BINDING_CHANGED")
    pointer=json.loads(B.read(repo/POINTER));need(pointer==dict(model="HILEGA_E08_COMBINED_LIVE_VIEW_V1",profile="20/20",session=PREVIOUS,
         report_directory=str(home/OLD_REPORT)),"PREVIOUS_COMBINED_POINTER_CHANGED")
    for rel,digest in PINNED_RUNTIME.items():need(sha(B.read(repo/rel))==digest,"UNCHANGED_RUNTIME_PIN_MISMATCH:"+rel)
    changes={}
    for rel,record in INSTALL.items():
        p=repo/rel;old=B.snapshot(p);new=record["bytes"]
        need(old is not None and sha(old[0])==record["after" if already else "before"] and sha(new)==record["after"],"INSTALLED_SOURCE_MISMATCH:"+rel)
        changes[p]=(old,new)
    stage_payload(B,stage);prepare_seed(B,home,repo,qual,stage)
    test_runner='''import importlib,importlib.util,sys,unittest
from pathlib import Path
stage,qual=map(Path,sys.argv[1:3])
sys.path[:0]=[str(qual/"backend"),str(qual),str(stage)]
for name in ("hilega_e08_spot_trailing_v1","hilega_e08_native_exit_candidate_v1","hilega_three_minute_v1.hilega_combined_policy_v1","hilega_e08_native_observation_v1","hilega_e08_native_shadow_ledger_v1","hilega_e08_independent_combined_v1","hilega_e08_trade_audit_v1","hilega_e08_shadow_api_v1"):
 full="market_lab."+name;parent,leaf=full.rsplit(".",1)
 spec=importlib.util.spec_from_file_location(full,stage/(leaf+".py"))
 m=importlib.util.module_from_spec(spec);sys.modules[full]=m;spec.loader.exec_module(m);setattr(importlib.import_module(parent),leaf,m)
sys.exit(not unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.discover(str(stage),pattern="test_*.py")).wasSuccessful())
'''
    B.atomic(stage/"run_tests.py",test_runner.encode())
    B.command([python,"-I","-B",stage/"run_tests.py",stage,qual],cwd=repo,env=dict(os.environ,E08_TAP_PUBLISHER_TEST_FILE=str(stage/"publisher.py")),timeout=120,stream=True)
    print("VM_FULL_REGRESSION_PASS",flush=True)
    expected=B.tree(qual/"frontend/src")
    expected.update(FRONTEND_BEFORE)
    if already:
        expected.update({p.removeprefix("frontend/src/"):record["after"] for p,record in INSTALL.items() if p.startswith("frontend/src/")})
    need(B.tree(repo/"frontend/src")==expected,"FRONTEND_SOURCE_BASE_CHANGED")
    for name in ("index.html","package.json","package-lock.json","tsconfig.json","vite.config.ts"):
        need(B.read(repo/"frontend"/name)==B.read(qual/"frontend"/name),"FRONTEND_CONFIGURATION_CHANGED:"+name)
    front=backup/"frontend-build"
    shutil.copytree(qual/"frontend",front,ignore=shutil.ignore_patterns("node_modules","dist","*.tsbuildinfo",".env*",".git"))
    # Include *all* previously qualified UI integrations, not just the two V2
    # edits. The exact installed source tree was pinned above.
    shutil.copytree(repo/"frontend/src",front/"src",dirs_exist_ok=True)
    need(B.tree(front/"src")==expected,"FRONTEND_COPY_CHANGED")
    need((qual/"frontend/node_modules/typescript/bin/tsc").is_file(),"QUALIFIED_NODE_DEPENDENCIES_MISSING")
    shutil.copytree(qual/"frontend/node_modules",front/"node_modules",symlinks=True)
    for p,(old,new) in changes.items():
        if p.is_relative_to(repo/"frontend"):B.atomic(front/p.relative_to(repo/"frontend"),new,old[1])
    expected_after=dict(expected)
    expected_after.update({p.removeprefix("frontend/src/"):record["after"] for p,record in INSTALL.items() if p.startswith("frontend/src/")})
    need(B.tree(front/"src")==expected_after,"FINAL_FRONTEND_SOURCE_MISMATCH")
    B.command(["nice","-n","10","npm","run","build"],cwd=front,timeout=180,stream=True)
    dist=front/"dist"
    for rel in sorted(B.tree(dist),key=lambda p:p=="index.html"):
        p=repo/"frontend/dist"/rel;new=B.read(dist/rel);old=B.snapshot(p)
        if old and old[0]==new:continue
        need(old is None or rel=="index.html","FRONTEND_HASHED_ASSET_COLLISION:"+rel);changes[p]=(old,new)
    # Existing earlier reference package is kept immutable.
    check_reference,check_old_reference,verify_loaded=B.companion_payload(repo,changes,python,backup)
    # Approved source-only rollover helper, derived from the earlier
    # verified startup, checks the sealed source and will only restart it
    # if its lease belongs to the previous date.
    recovery=backup/"source_rollover.py";B.atomic(recovery,recovery_payload(night,already))
    if night or not apply:
        B.command([python,"-I","-B",recovery],cwd=repo,timeout=300,stream=True)
        if not apply:
            print("PREFLIGHT_PASS; NO SERVICES OR LIVE FILES CHANGED",flush=True);return 0
    else:
        gate();late_gate(clock(8,33),"LATE_SOURCE_PREFLIGHT_WINDOW_ENDED_0833_IST")
        # Read-only sealed source verification; do not restart the worker.
        B.command([python,"-I","-B",recovery],cwd=repo,timeout=120,stream=True)
    R=module("closed_source_safety",B.read(recovery))
    # The closed source restart is independent of the shadow transaction.
    # Do not roll it back to a mismatched session if shadow cutover fails.
    lock=os.open(repo/".hilega-closed-rollout.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        st=os.fstat(lock);need(stat.S_ISREG(st.st_mode) and st.st_uid==os.getuid() and stat.S_IMODE(st.st_mode)&0o077==0,"PRIVATE_LOCK_REQUIRED")
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);gate()
        def obs():
            raw=B.command([python,repo/"scripts/hilega_policy_observer_service.py","status"],cwd=repo,timeout=20)
            return json.loads(raw.decode().split("\n",1)[1])
        def observer_ok(require_connected=False):
            s=obs();need(s["status"]=="RUNNING" and s["observation_only"] is True and s["execution_enabled"] is False and
                s["e08_native_shadow_attached"] is True and s["e08_native_shadow_error"] is None and s["e08_shadow_error"] is None and
                s["supervisor"]["child_pid"]==s["pid"] and not s["pending_entries"] and not s["config_missing"]
                and 0<=(datetime.now(timezone.utc)-datetime.fromisoformat(s["timestamp"])).total_seconds()<=15
                and (not require_connected or s["stream_connected"] is True),"OBSERVER_NOT_READY")
            managed_observer(B,repo,python,s)
            return s
        def flat():
            need(B.get("/api/health",timeout=15)["execution"]=="not_enabled","API_EXECUTION_ENABLED")
            live=B.get("/api/live-shadow/hilega-directional/status?fast=true",timeout=20);op=live["operational"]
            need(live["observation_only"] is True and live["execution_enabled"] is False and live["paper_order_enabled"] is False
                 and live["active_strategy_id"]=="HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT" and live["current_session_date"]==(NIGHT if night else DAY)
                 and live["current"]["trade_owner"]=="NONE" and op["session_date"]==PREVIOUS and op["directional"]["trade_owner"]=="NONE"
                 and op["cutoff"]["processed"] is True and op["cutoff"]["record"]["payload"]["session_date"]==PREVIOUS
                 and op["option_lifecycle"]["active_count"]==0 and op["option_lifecycle"]["pending_exit_count"]==0,"NATIVE_NOT_FLAT")
            sandbox=B.get("/api/live-shadow/hilega-upstox-sandbox/dashboard",timeout=20)
            need(sandbox["safety"]["sandbox_only"] is True and sandbox["safety"]["live_execution_enabled"] is False
                 and not any(sandbox.get(k) for k in ("active_trade","active_trades","pending_trades")),"SANDBOX_NOT_FLAT")
            sh=B.get(BASE_URL+"/native-shadow/status",timeout=15)
            need(sh["enabled"] is True and sh["observation_only"] is True and sh["execution_enabled"] is False and sh["collector_error"] is None
                 and not any(x.get("baseline_open") or x.get("phase") in ("OPEN","WAITING_REFERENCE") for x in sh["positions"]),"MATCHED_SHADOW_NOT_FLAT")
            return sh
        flat();prior=observer_ok();pub_binding=observer_binding(B,repo);pub_before=B.service(PUB);observer_changed=False
        need(pub_before["ActiveState"]=="active" and int(pub_before["MainPID"])==prior["supervisor"]["pid"],"OBSERVER_MANAGEMENT_CHANGED")
        print("SYSTEMD_MANAGED_OBSERVER_VERIFIED:",pub_before["MainPID"],flush=True)
        names={l.split()[0] for l in B.ctl("list-units","--type=service","--all","--no-legend","--plain","hilega-*.service").splitlines() if l.split() and l.split()[0].endswith(".service")}
        protected={u:B.service(u) for u in sorted(names-{API,COMP,PUB})}
        need({SOURCE,NATIVE,"hilega-worker.service","hilega-upstox-sandbox.service"}<=set(protected) and PUB in names,"PROTECTED_INVENTORY_INCOMPLETE")
        def protect():
            need({u:B.service(u) for u in protected}==protected,"PROTECTED_SERVICES_CHANGED")
            need(observer_binding(B,repo)==pub_binding,"OBSERVER_UNIT_BINDING_CHANGED")
            if not observer_changed:need(B.service(PUB)==pub_before,"OBSERVER_CHANGED_BEFORE_CUTOVER")
        def controller(label):
            def sample(i,timeout):
                gate();protect()
                r=subprocess.run([str(python),"-B",str(repo/"check-preparation-paused.py")],cwd=repo,
                    env=dict(os.environ,PYTHONPATH=str(repo/"backend")+":"+str(repo)),capture_output=True,timeout=timeout)
                e=json.loads(r.stdout);B.save(backup/f"{label}.{i}.json",e);protect()
                pid=int(protected[SOURCE]["MainPID"])
                disposition=closed_night_sample(B,R,e,r.returncode,pid,repo,NIGHT) if night else B.controller_sample(e,r.returncode,pid)
                return disposition,e
            remaining=max(1, int((datetime.combine(date.fromisoformat(DAY),clock(8,40),IST)-datetime.now(IST)).total_seconds())) if not night else 240
            e=B.await_controller(sample,lambda i,r,e:print(label,"WAIT",r,flush=True),max_seconds=min(240,remaining))
            B.save(backup/(label+".json"),e);print(label,e["status"],flush=True)
        controller("preparation-before")
        audit=repo/"data/live-observation/hilega-directional-v1/step-audit.jsonl";native=B.prefix(audit)
        need(native is not None,"MISSING_NATIVE_AUDIT")
        order_paths=[repo/"data/live-observation"/r for r in ("hilega-upstox-sandbox-v1/live-control.json","hilega-upstox-sandbox-v1/live-dispatch.jsonl",
                     "hilega-upstox-sandbox-v2/control.json","hilega-upstox-sandbox-v2/basket-events.jsonl")]
        order={str(p):B.prefix(p) for p in order_paths}
        historical_ledgers=[home/OLD_REPORT/name/"e08-independent-review.sqlite3" for name in ("legacy","combined-40-20","combined-20-20")]
        historical_hashes={str(p):B.prefix(p) for p in historical_ledgers}
        need(all(historical_hashes.values()),"PREVIOUS_COMBINED_LEDGER_MISSING")
        matched=repo/"data/live-observation/hilega-e08-native-shadow-v1/ledger.sqlite3"
        def matched_proof(limit=None):
            B.safe_path(matched);need(matched.is_file(),"MATCHED_LEDGER_MISSING")
            db=sqlite3.connect(matched.as_uri()+"?mode=ro",uri=True,timeout=5)
            try:
                db.execute("PRAGMA query_only=ON");db.execute("BEGIN")
                if limit is None:limit=db.execute("SELECT COALESCE(MAX(sequence),0) FROM events").fetchone()[0]
                ids=hashlib.sha256();events=hashlib.sha256()
                for row in db.execute("SELECT id,body FROM positions ORDER BY id"):
                    ids.update((json.dumps(row,separators=(",",":"))+"\n").encode())
                for row in db.execute("SELECT sequence,body FROM events WHERE sequence<=? ORDER BY sequence",(limit,)):
                    events.update((json.dumps(row,separators=(",",":"))+"\n").encode())
                return (limit,ids.hexdigest(),events.hexdigest())
            finally:db.close()
        old_match=matched_proof()
        def journals():
            need(B.prefix(audit,native["bytes"])==native and {str(p):B.prefix(p) for p in order_paths}==order,"NATIVE_OR_SANDBOX_JOURNAL_CHANGED")
            need({str(p):B.prefix(p) for p in historical_ledgers}==historical_hashes and matched_proof(old_match[0])==old_match,"PREVIOUS_SHADOW_LEDGER_CHANGED")
        def no_unit(unit):
            r=subprocess.run(["systemctl","--user","show",unit,"-p","LoadState"],capture_output=True,text=True,timeout=15)
            return r.returncode in (0,1) and r.stdout.strip()=="LoadState=not-found"
        need(no_unit(CAPTURE_UNIT) and no_unit(VALIDATOR_UNIT),"NEW_SESSION_UNIT_ALREADY_EXISTS")
        sock=Path(os.environ["XDG_RUNTIME_DIR"])/"hilega-e08c/tap.sock"
        need(not sock.exists() and not sock.is_symlink(),"EXISTING_CAPTURE_SOCKET")
        for unit in ("hilega-e08-independent-feed-capture-20261218.service","hilega-e08-profile-validation-20261218.service"):
            need(no_unit(unit) or B.service(unit)["ActiveState"] in ("inactive","failed"),"PRIOR_CAPTURE_OR_VALIDATOR_STILL_RUNNING")
        # Preserve prior report and pointer bytes; switch only to freshly
        # staged private validation after its worker proves readiness.
        cap=stage/"capture";launcher=stage/"launcher.py"
        changes[repo/POLICY_MARKER]=(B.snapshot(repo/POLICY_MARKER),POLICY_BODY)
        if not night:
            cap.mkdir(mode=0o700)
            B.save(stage/"PLAN.json",dict(session=DAY,repo=str(repo),qualified=str(qual),capture=str(cap),boundary_policy=POLICY,seed_hash=sha(B.read(stage/"warmup.json"))))
            B.atomic(launcher,Path(__file__).read_bytes())
            changes[repo/CAPTURE_MARKER]=(B.snapshot(repo/CAPTURE_MARKER),("E08_INDEPENDENT_SPOT_CAPTURE_ONLY_V1\n"+DAY+"\n").encode())
            changes[repo/ARCHIVE]=(None,B.read(repo/POINTER))
            new_pointer=dict(model="HILEGA_E08_COMBINED_LIVE_VIEW_V1",profile="20/20",session=DAY,report_directory=str(stage))
            changes[repo/POINTER]=(B.snapshot(repo/POINTER),(json.dumps(new_pointer,indent=2)+"\n").encode())
        else:
            need(no_unit(ACTIVATION_UNIT+".service") and no_unit(ACTIVATION_UNIT+".timer"),"ACTIVATION_UNIT_ALREADY_EXISTS")
        originals=backup/"original-files";originals.mkdir()
        inventory=[]
        for i,(p,(old,new)) in enumerate(changes.items()):
            if old:B.atomic(originals/str(i),old[0],old[1])
            inventory.append(dict(path=str(p),original=str(originals/str(i)) if old else None,old_sha256=sha(old[0]) if old else None,
                old_mode=old[1] if old else None,new_sha256=sha(new)))
        B.save(backup/"FILE_PLAN.json",inventory)
        command=[python,repo/"scripts/hilega_policy_observer_service.py"]
        def stop_observer():
            nonlocal observer_changed
            protect()
            state=B.service(PUB)
            if state["ActiveState"]!="inactive":
                if not observer_changed:managed_observer(B,repo,python,observer_ok())
                observer_changed=True
                B.command(["systemctl","--user","stop",PUB],cwd=repo,timeout=35,stream=True)
            need(B.service(PUB)["ActiveState"]=="inactive" and B.service(PUB)["MainPID"]=="0"
                 and obs().get("supervisor") is None,"SYSTEMD_OBSERVER_NOT_STOPPED")
        def start_observer():
            need(observer_binding(B,repo)==pub_binding and B.service(PUB)["ActiveState"]=="inactive"
                 and obs().get("supervisor") is None,"SYSTEMD_OBSERVER_NOT_SAFE_TO_START")
            B.command(["systemctl","--user","start",PUB],cwd=repo,timeout=35,stream=True)
        def stop_services():
            for u in (COMP,API):
                if B.service(u)["ActiveState"]!="inactive":B.ctl("stop",u)
                need(B.service(u)["MainPID"]=="0","SERVICE_NOT_STOPPED:"+u)
        def start_services():
            B.ctl("daemon-reload")
            for u in (API,COMP):B.ctl("start",u);need(B.service(u)["ActiveState"]=="active","SERVICE_START_FAILED:"+u)
        def wait(label,timeout,probe):
            deadline=time.monotonic()+timeout
            while time.monotonic()<deadline:
                gate();protect()
                try:
                    v=probe()
                    if v:return v
                except (RuntimeError,OSError,KeyError,ValueError,TypeError):pass
                time.sleep(2)
            raise RuntimeError(label+"_TIMEOUT")
        B.save(backup/"TRANSACTION.json",dict(phase="CUTOVER_STARTING",broker_execution_enabled=False))
        changed=[];started=[];observer_stopped=False;services_touched=False;night_state_created=False
        timer_started=False
        try:
            protect();flat();journals();need(observer_ok()["pid"]==prior["pid"] and all(B.snapshot(p)==old for p,(old,new) in changes.items()),"LIVE_BINDINGS_CHANGED_BEFORE_CUTOVER")
            row=R.database_safety(repo/"data/research/hilega-production-workspace/sim.sqlite")
            need(row["session_date"]==DAY and row["pid"]==int(protected[SOURCE]["MainPID"]) and row["phase"]=="RUNNING","CURRENT_SOURCE_LEASE_CHANGED")
            if not night:late_gate(clock(8,34),"LATE_CUTOVER_WINDOW_ENDED_0834_IST")
            # Receiver comes up first; the publisher remains a nonblocking
            # subscriber with the old session expired.
            if not night:
                print("===== START NEW SESSION CAPTURE =====",flush=True)
                started.append(CAPTURE_UNIT)
                B.command(["systemd-run","--user","--unit",CAPTURE_UNIT,"--property=Nice=10","--property=MemoryMax=128M","--property=NoNewPrivileges=yes",
                    "--property=TasksMax=8","--property=RuntimeMaxSec=86400",python,"-I","-B","-u",stage/"e08_independent_feed_tap.py","--capture",
                    "--session",DAY,"--repo",repo,"--output",cap],stream=True)
                wait("CAPTURE_SOCKET",30,lambda:sock.exists() and (cap/"capture-status.json").exists() and B.service(CAPTURE_UNIT)["ActiveState"]=="active")
            if not night:late_gate(clock(8,35),"LATE_SERVICE_STOP_WINDOW_ENDED_0835_IST")
            gate()
            print("===== STOP ONLY POLICY OBSERVER, API AND READ-ONLY REFERENCE =====",flush=True)
            observer_stopped=True;stop_observer();gate();services_touched=True;stop_services();gate()
            for p,(old,new) in changes.items():
                # Pointer left until validator has confirmed readiness.
                if p==repo/POINTER:continue
                gate();changed.append(p);B.atomic(p,new,old[1] if old else 0o600)
            check_reference();B.ctl("daemon-reload");verify_loaded(True)
            gate();start_observer()
            if night:
                start_services();verify_loaded(True)
                def installed_ready():
                    s=observer_ok();sh=flat()
                    need(s["pid"]!=prior["pid"] and s["e08_native_boundary_policy"]==POLICY and s["e08_native_shadow_profile"]=="20/20"
                         and sh["status"] in ("RUNNING_MATCHED_NATIVE_SHADOW","NOT_CONFIRMED_RUNNING"),"NIGHT_OBSERVER_V2_NOT_READY")
                    if s["stream_connected"]:
                        need(sh["status"]=="RUNNING_MATCHED_NATIVE_SHADOW" and sh["active_boundary_policy"]==POLICY,"NIGHT_MATCHED_STATUS_MISMATCH")
                    need(B.read(repo/CAPTURE_MARKER)==("E08_INDEPENDENT_SPOT_CAPTURE_ONLY_V1\n"+PREVIOUS+"\n").encode()
                         and json.loads(B.read(repo/POINTER))==pointer and not sock.exists()
                         and no_unit(CAPTURE_UNIT) and no_unit(VALIDATOR_UNIT),"NIGHT_SESSION_MUST_REMAIN_UNINITIALIZED")
                    a=B.get(BASE_URL+"/native-shadow/trade-audit?position_id=__audit_preopen_missing__",timeout=15)
                    need(a["status"]=="NO_MATCHED_POSITION" and a["execution_enabled"] is False,"NIGHT_AUDIT_ROUTE_NOT_READY")
                    a=B.get(BASE_URL+"/combined-live/trade-audit?trade_id=2026-12-18-E08C-001",timeout=20)
                    need(a["status"]=="TRADE_AUDIT_AVAILABLE" and a["chain_verified"] is True and a["execution_enabled"] is False,"NIGHT_HISTORICAL_AUDIT_UNAVAILABLE")
                    with urlopen("http://127.0.0.1:8123/",timeout=10) as r:need(r.read()==B.read(dist/"index.html"),"FRONTEND_INDEX_NOT_CURRENT")
                    return s
                wait("NIGHT_API_HEALTH",120,installed_ready);controller("preparation-after");protect();journals();s=installed_ready();gate()
                state_path.mkdir(mode=0o700);night_state_created=True
                scheduled_launcher=state_path/"launcher.py";B.atomic(scheduled_launcher,Path(__file__).read_bytes())
                result=dict(phase="E08_CODE_DEPLOYMENT_PASS",session=DAY,policy=POLICY,profile="20/20",
                    broker_execution_enabled=False,controller_mode="PAUSED",capture_initialized=False,
                    combined_validation_initialized=False,stream_connected=s["stream_connected"],observer_pid=s["pid"],
                    native_owner_mutation=False,protected_services_unchanged=True,previous_ledgers_preserved=True,
                    source_worker_unchanged=True,first_fresh_live_e08_exit_verified=False,
                    report_directory=str(backup),qualification_sha256=QUAL_SHA,launcher_sha256=sha(B.read(scheduled_launcher)),
                    reference_receipt_sha256=sha(B.read(backup/"REFERENCE-SUCCESSOR.json")),
                    installed_files={str(p):sha(new) for p,(old,new) in changes.items()})
                B.save(backup/"TRANSACTION.json",result);B.save(state_path/"INSTALL.json",result)
                # Only schedule after all code and safety verification passes.
                # This is a transient user timer, not a controller or broker unit.
                timer_started=True
                B.command(["systemd-run","--user","--unit="+ACTIVATION_UNIT,
                    "--on-calendar=2026-12-21 05:30:00 Asia/Kolkata","--timer-property=AccuracySec=1s",
                    "--property=Nice=10","--property=NoNewPrivileges=yes","--property=Restart=no","--working-directory="+str(repo),
                    python,"-I","-B","-u",scheduled_launcher,"--activate"],timeout=30,stream=True)
                need(B.ctl("is-active",ACTIVATION_UNIT+".timer").strip()=="active","ACTIVATION_TIMER_NOT_ACTIVE")
                B.save(state_path/"SCHEDULE.json",dict(unit=ACTIVATION_UNIT+".timer",scheduled_at_IST=DAY+"T05:30:00+05:30",
                    broker_execution_enabled=False,activation_pending=True))
                print(json.dumps(result,indent=2),flush=True);print("E08_SESSION_ACTIVATION_SCHEDULED: 2026-12-21 05:30 IST",flush=True)
                return 0
            def handshake():
                s=observer_ok(True);c=json.loads(B.read(cap/"capture-status.json"));sender=c["sender"]
                need(s["pid"]!=prior["pid"] and s["e08_native_boundary_policy"]==POLICY and s["e08_native_shadow_profile"]=="20/20"
                     and s["e08_independent_feed_error"] is None and c["session"]==DAY and c["status"]=="WAITING_FOR_SESSION"
                     and c["execution_enabled"] is False and c["capture_only"] is True and c["records"]==0 and c["invalid_frames"]==0
                     and sender["connected"] is True and sender["pid"]==s["pid"] and sender["run_id"]==s["e08_independent_feed_capture"]["run_id"]
                     and sender["send_failures"]==0 and 0<=(datetime.now(timezone.utc)-datetime.fromisoformat(sender["received_at"])).total_seconds()<=8,
                     "SHADOW_CAPTURE_HANDSHAKE_NOT_READY")
                return s
            wait("CAPTURE_HANDSHAKE",120,handshake)
            gate();print("===== START SEPARATE COMBINED 20/20 VALIDATOR =====",flush=True)
            started.append(VALIDATOR_UNIT)
            B.command(["systemd-run","--user","--unit",VALIDATOR_UNIT,"--property=Nice=10","--property=MemoryMax=384M",
                 "--property=NoNewPrivileges=yes","--property=RuntimeMaxSec=16h","--property=Restart=no","--working-directory",repo,
                 python,"-I","-B","-u",launcher,"--worker",stage],stream=True)
            def validator():
                s=json.loads(B.read(stage/"STATUS.json"))
                need(s["status"]=="WAITING_FOR_SESSION" and s["session"]==DAY and s["observation_only"] is True and s["validation_only"] is True
                     and s["broker_execution_enabled"] is False and s["native_owner_mutation"] is False
                     and s["sample_policy"]["policy"]=="FIRST_FRESH_SPOT_PER_DISTINCT_EXCHANGE_TIMESTAMP_V2"
                     and all(m["owner"]=="NONE" and m["execution_enabled"] is False and m["boundary_policy"]==POLICY for m in s["models"].values())
                     and 0<=(datetime.now(timezone.utc)-datetime.fromisoformat(s["timestamp"])).total_seconds()<=10,
                     "VALIDATOR_STATUS_NOT_READY")
                return s
            wait("VALIDATOR",60,validator)
            gate();changed.append(repo/POINTER);B.atomic(repo/POINTER,changes[repo/POINTER][1],changes[repo/POINTER][0][1])
            start_services();verify_loaded(True)
            def api_ready():
                sh=flat();view=B.get(BASE_URL+"/combined-live/status",timeout=10)
                need(sh["status"]=="RUNNING_MATCHED_NATIVE_SHADOW" and sh["active_boundary_policy"]==POLICY and sh["active_profile"]=="20/20"
                     and view["enabled"] is True and view["session"]==DAY and view["execution_enabled"] is False and view["selected"]["boundary_policy"]==POLICY,
                     "API_V2_STATUS_NOT_READY")
                for suffix,status in (("/combined-live/trade-audit?trade_id="+DAY+"-E08C-999999","NO_COMBINED_POSITION"),
                     ("/native-shadow/trade-audit?position_id=__audit_preopen_missing__","NO_MATCHED_POSITION")):
                    a=B.get(BASE_URL+suffix,timeout=15);need(a["status"]==status and a["execution_enabled"] is False and a["broker_orders_sent"] is False,"AUDIT_ROUTE_NOT_READY")
                historical=B.get(BASE_URL+"/combined-live/trade-audit?trade_id=2026-12-18-E08C-001",timeout=20)
                need(historical["status"]=="TRADE_AUDIT_AVAILABLE" and historical["chain_verified"] is True
                     and historical["live_status"]=="HISTORICAL_SESSION" and historical["live_confirmed"] is False
                     and historical["execution_enabled"] is False,"PREVIOUS_SESSION_AUDIT_NOT_AVAILABLE")
                with urlopen("http://127.0.0.1:8123/",timeout=10) as r:need(r.read()==B.read(dist/"index.html"),"FRONTEND_INDEX_NOT_CURRENT")
                return True
            wait("API_HEALTH",120,api_ready);controller("preparation-after");protect();journals();handshake();validator();api_ready();gate()
            result=dict(phase="E08_DEFERRED_LIVE_SHADOW_DEPLOYMENT_PASS",session=DAY,boundary_policy=POLICY,profile="20/20",
                capture_unit=CAPTURE_UNIT,validator_unit=VALIDATOR_UNIT,report_directory=str(backup),validation_directory=str(stage),
                observer_pid=observer_ok(True)["pid"],source_pid=int(protected[SOURCE]["MainPID"]),controller_mode="PAUSED",
                broker_execution_enabled=False,native_owner_mutation=False,protected_services_unchanged=True,previous_ledgers_preserved=True,
                first_fresh_live_e08_exit_verified=False,qualified_historical_exit_report_sha256=QUAL_SHA)
            B.save(backup/"TRANSACTION.json",result)
            if already:B.save(state_path/"ACTIVATION.json",result)
            print(json.dumps(result,indent=2),flush=True);return 0
        except BaseException as exc:
            print("CUTOVER_FAILED:",str(exc),flush=True)
            try:
                if timer_started and not no_unit(ACTIVATION_UNIT+".timer"):B.ctl("stop",ACTIVATION_UNIT+".timer")
                if night_state_created:
                    if (state_path/"INSTALL.json").exists():(state_path/"INSTALL.json").unlink()
                    if (state_path/"SCHEDULE.json").exists():(state_path/"SCHEDULE.json").unlink()
                    if (state_path/"launcher.py").exists():(state_path/"launcher.py").unlink()
                    state_path.rmdir()
                for u in reversed(started):
                    if not no_unit(u):B.ctl("stop",u)
                if observer_stopped:stop_observer()
                if services_touched:stop_services()
                for p in reversed(changed):
                    old,new=changes[p];now=B.snapshot(p)
                    if now==old:continue
                    need(now is not None and now[0]==new,"ROLLBACK_CONFLICT:"+str(p))
                    if old:B.atomic(p,old[0],old[1])
                    else:p.unlink()
                if services_touched:
                    check_old_reference();start_services();verify_loaded(False)
                if observer_stopped:start_observer()
                protect();journals()
                B.save(backup/"TRANSACTION.json",dict(phase="E08_PREVIOUS_BINDINGS_RESTORED",failure=str(exc),broker_execution_enabled=False,
                    source_worker_rollover_not_reverted=True))
            except BaseException as rb:
                B.save(backup/"TRANSACTION.json",dict(phase="ROLLBACK_REQUIRES_REVIEW",failure=str(exc),rollback_failure=str(rb)))
                print("ROLLBACK_REQUIRES_REVIEW:",str(rb),flush=True)
            return 1
    finally:os.close(lock);print("REPORT_DIRECTORY:",backup,flush=True)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument("--apply",action="store_true");mode.add_argument("--activate",action="store_true");mode.add_argument("--worker",type=Path)
    a=p.parse_args()
    os.umask(0o077);home=Path.home();need(home.name=="aloknagaonkar46" and os.getuid()!=0,"RUN_AS_VM_USER")
    repo=home/"RB-ITOS-AI";qual=home/"RB-ITOS-AI-e08-qualification-cb276e6";python=repo/".venv/bin/python"
    need(Path.cwd().resolve()==repo,"RUN_FROM_VM_REPO");os.environ.update(XDG_RUNTIME_DIR=f"/run/user/{os.getuid()}",
          DBUS_SESSION_BUS_ADDRESS=f"unix:path=/run/user/{os.getuid()}/bus",PYTHONDONTWRITEBYTECODE="1")
    os.environ.pop("PYTHONOPTIMIZE",None)
    need("SOURCES" in globals() and "STAGE" in globals(),"STANDALONE_PAYLOAD_REQUIRED")
    B=module("deployment_helpers",SOURCES["helpers"])
    if a.worker:need(not a.apply,"WORKER_MODE_CONFLICT");worker(B,a.worker.resolve(),repo,qual);return 0
    need(not a.activate,"LATE_INSTALLER_REQUIRES_CLEAN_BASELINE_USE_--apply")
    late_gate(clock(8,32),"LATE_DEPLOYMENT_START_WINDOW_ENDED_0832_IST")
    lock=os.open(home/(STATE_NAME+".lock"),os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        st=os.fstat(lock);need(stat.S_ISREG(st.st_mode) and st.st_uid==os.getuid() and stat.S_IMODE(st.st_mode)&0o077==0,"PRIVATE_ACTIVATION_LOCK_REQUIRED")
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError("E08_DEPLOYMENT_ALREADY_RUNNING") from None
        late_gate(clock(8,32),"LATE_DEPLOYMENT_START_WINDOW_ENDED_0832_IST")
        today=datetime.now(IST).date().isoformat();state=home/STATE_NAME
        if a.activate:
            window();need(not (state/"ACTIVATION.json").exists(),"SESSION_ALREADY_ACTIVATED")
            return run(B,True,repo,qual,python,activate=True)
        if today==NIGHT:return run(B,a.apply,repo,qual,python,night=True)
        if a.apply and state.exists():
            raise RuntimeError("NIGHT_CODE_INSTALLED_USE_PRIVATE_LAUNCHER_WITH_--activate")
        return run(B,a.apply,repo,qual,python)
    finally:os.close(lock)
if __name__=="__main__":
    try:sys.exit(main())
    except Exception as e:print("PREFLIGHT_BLOCKED:",str(e),flush=True);sys.exit(1)
