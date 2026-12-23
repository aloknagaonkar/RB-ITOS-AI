"""Phase 7: exact staged release patch; source-only restart. No session time restriction."""
import argparse, ast, hashlib, json, os, runpy, shutil, subprocess, tempfile, time
from pathlib import Path

PREVIOUS_INSTALLER_SHA = "1e63167b016f0640fb06fe45085f7c4901548e04890c505dbf9b1695e4700b76"
ACTIVE_PIN = "3aa08d224da2377e5f6469f974bb92637fae725e60b334f448c5bab9833980b3"
SOURCE_UNIT = "hilega-production-source-worker.service"
SANDBOX_UNIT = "hilega-upstox-sandbox.service"
BINDING = "runtime/worker_binding.py"
OLD_BINDING_SHA = "ded1f78ec25b1fc68a93faf64ac3b1d66e7c87305afcebb81b6e8d7e4f944421"
DEP = "backend/market_lab/hilega_preparation_runtime_v1/dependencies.json"
OLD = b'''    with verified_poll_scope(journal):
        records=verified_records(journal)
        source_at=source_timestamp(records)
        value=worker.poll(source,journal)
        need(isinstance(value,dict),'REGISTERED_WORKER_RESULT_REQUIRED')
        # Never replace a stale/missing source time with the process clock.
        return dict(value,source_at=source_at)
'''
NEW = b'''    # Only the exact default, disabled authority registration with an
    # unenrolled, guarded V2.2 Source may use its durable verified timestamp.
    # Preserve the old pre-verification and scope for every other route.
    from market_lab.hilega_preparation_runtime_v1.source import Source
    from market_lab.hilega_verified_audit_reader_v2_2 import VerifiedAuditReaderV22
    from market_lab.hilega_exclusive_closed_route_v1 import route_lock,_owner
    if (worker is _DEFAULT and type(worker) is RegisteredAuthorityWorker
        and type(source) is Source
        and type(getattr(source,'_audit_reader',None)) is VerifiedAuditReaderV22
        and registration(worker.path,worker.expected)['enabled'] is False):
        # The existing exclusive route lock is reentrant in this scope.
        # Keep it across ownership check and dispatch to exclude enrollment.
        with route_lock(source.s.store.path):
            with source.s.store.db() as db:
                exists,_=_owner(db)
            if not exists:
                value=worker.poll(source,journal)
                need(isinstance(value,dict) and value.get('status') in (
                    'BASELINED_WAIT_NEXT_CONFIRMED_SIGNAL',
                    'APPLICATION_PREPARATION_SOURCE_PROCESSED'),
                    'SINGLE_PASS_CLOSED_SOURCE_RESULT_REQUIRED')
                cursor=source._audit_reader.cursor
                need(cursor is not None and cursor.path==str(Path(journal).resolve())
                     and 'source_at' in value and value['source_at']==source._verified_source_at,
                     'SINGLE_PASS_VERIFIED_SOURCE_TIME_REQUIRED')
                with source.s.store.lock(),source.s.store.db() as db:
                    saved=db.execute('SELECT data FROM preparation_source WHERE id=1').fetchone()
                    need(saved is not None and json.loads(saved[0])==dict(
                        path=cursor.path,sequence=cursor.sequence,hash=cursor.record_hash),
                        'SINGLE_PASS_DURABLE_CHECKPOINT_MISMATCH')
                return value
    with verified_poll_scope(journal):
        records=verified_records(journal)
        source_at=source_timestamp(records)
        value=worker.poll(source,journal)
        need(isinstance(value,dict),'REGISTERED_WORKER_RESULT_REQUIRED')
        # Never replace a stale/missing source time with the process clock.
        return dict(value,source_at=source_at)
'''

def sha(raw): return hashlib.sha256(raw).hexdigest()
def need(ok, reason):
    if not ok: raise RuntimeError(reason)

def patch_binding(raw):
    need(sha(raw)==OLD_BINDING_SHA,'EXACT_WORKER_BINDING_REQUIRED')
    need(raw.count(OLD)==1,'HEARTBEAT_PATCH_CONTEXT_CHANGED')
    out=raw.replace(OLD,NEW,1);ast.parse(out)
    return out

def stage_release(h,active,stage):
    report=h['manifest_report'](active)
    need(report['directory_manifest_pin_matches'] and report['manifest_contents_match'],'ACTIVE_RELEASE_INTEGRITY_FAILED')
    manifest=json.loads(h['read_regular'](active/'RELEASE-MANIFEST.json'))
    need(manifest['execution_factory_configured'] is False and manifest['production_execution_enabled'] is False,'NOT_CLOSED_RELEASE')
    files=manifest['files']
    old=h['read_regular'](active/BINDING);new=patch_binding(old)
    deps=h['read_regular'](active/DEP);mapping=json.loads(deps)
    need(mapping.get(BINDING)==OLD_BINDING_SHA and deps.count(OLD_BINDING_SHA.encode())==1,'BINDING_DEPENDENCY_PIN_CHANGED')
    replacement=deps.replace(OLD_BINDING_SHA.encode(),sha(new).encode(),1)
    expected=dict(mapping);expected[BINDING]=sha(new)
    need(json.loads(replacement)==expected,'OTHER_DEPENDENCY_CHANGED')
    changed={BINDING:new,DEP:replacement}
    target=stage/'candidate';target.mkdir()
    for rel,digest in files.items():
        p=Path(rel);need(not p.is_absolute() and '..' not in p.parts,'INVALID_RELEASE_PATH')
        src=active/p;raw=h['read_regular'](src);need(sha(raw)==digest,'ACTIVE_RELEASE_CHANGED')
        if rel not in changed and p.suffix in ('.py','.json'):
            need(not any(x.encode() in raw for x in (OLD_BINDING_SHA,sha(deps))),
                 'UNREVIEWED_RECURSIVE_PIN: '+rel)
        dst=target/p;dst.parent.mkdir(parents=True,exist_ok=True)
        if rel in changed:
            h['atomic_write'](dst,changed[rel],src.stat().st_mode&0o777)
        else: shutil.copy2(src,dst)
    for rel,raw in changed.items():files[rel]=sha(raw)
    raw=json.dumps(manifest,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()+b'\n'
    (target/'RELEASE-MANIFEST.json').write_bytes(raw)
    pin=sha(raw);release=stage/pin;target.rename(release)
    report=h['manifest_report'](release)
    need(report['directory_manifest_pin_matches'] and report['manifest_contents_match'],'STAGED_RELEASE_INVALID')
    print('PHASE7_EXACT_SEALED_DEPENDENCY_PINS_PASS',pin,flush=True)
    return release,pin

def all_running_ids(h,exclude):
    result=h['run_cmd'](['systemctl','--user','list-units','--type=service','--state=running','--plain','--no-legend','--no-pager'],timeout=15).stdout
    return {line.split()[0]:(p.get('MainPID'),p.get('ExecMainStartTimestamp'))
            for line in result.splitlines() if line.split() and line.split()[0] not in exclude
            for p in [h['show'](line.split()[0])]}

def qualification(h,repo,active,release,stage,journal,tests):
    # Actual sealed launcher, two disposable restarts; no live DB or credentials.
    env={'PATH':os.defpath,'HOME':str(stage),'TMPDIR':str(stage),'LANG':'C.UTF-8','PYTHONDONTWRITEBYTECODE':'1'}
    r=h['run_cmd']([os.sys.executable,'-B',str(release/'rehearse.py'),'--release',str(release),'--output',str(stage/'rehearsal')],cwd=stage,env=env,timeout=90)
    result=json.loads((stage/'rehearsal/RESULT.json').read_text())
    need(result.get('status')=='ACTUAL_DISPOSABLE_CLOSED_WORKER_RESTART_PASS' and result.get('production_execution_enabled') is False,'PHASE7_REHEARSAL_FAILED')
    print('PHASE7_ACTUAL_DISPOSABLE_RESTART_PASS',flush=True)
    # Test exact patch logic, committed timestamp, fallback, fail-closed and
    # unchanged sandbox consumer retry/idempotency using pinned test file.
    try:
        r=h['run_cmd']([os.sys.executable,'-I','-B',str(tests),'--release',str(release),'--prior',str(active),'--repo',str(repo),'--fixture',str(journal)],cwd=stage,env=env,timeout=240)
    except subprocess.CalledProcessError as exc:
        print('PHASE7_TEST_STDOUT:',exc.stdout,flush=True)
        print('PHASE7_TEST_STDERR:',exc.stderr,flush=True)
        raise
    print(r.stdout,flush=True)
    need('PHASE7_ALL_REGRESSION_GATES_PASS' in r.stdout,'PHASE7_REGRESSION_NOT_CONFIRMED')

def deploy(args):
    repo=args.repo.resolve(strict=True)
    need(sha(args.previous.read_bytes())==PREVIOUS_INSTALLER_SHA,'PREVIOUS_INSTALLER_HASH_MISMATCH')
    base=runpy.run_path(str(args.previous));h=base['entry'].__globals__
    # Verify that the current outer launcher is exactly the formerly reviewed
    # launcher with only the already deployed V2.2 pin changed.
    launch=repo/'scripts/hilega_production_simulator_bridge.py'
    raw=h['read_regular'](launch)
    oldpin=h['ACTIVE_PIN'].encode()
    need(raw.count(ACTIVE_PIN.encode())==2 and sha(raw.replace(ACTIVE_PIN.encode(),oldpin))==h['LAUNCHER_SHA'],'ACTIVE_LAUNCHER_NOT_EXACT_V22')
    h['ACTIVE_PIN']=ACTIVE_PIN;h['LAUNCHER_SHA']=sha(raw)
    units,active,launcher=h['unit_pins'](repo)
    # Confirm the installed Sandbox consumer and readers are still the
    # qualified V2.2 bytes; Phase 7 never changes these workspace files.
    for rel,expected in h['payload']().items():
        if rel!=h['SRC']:
            need(h['read_regular'](repo/rel)==expected,'INSTALLED_SANDBOX_DEPENDENCY_CHANGED: '+rel)
    # No sandbox, API, PCR, E08 or Nifty worker is targeted.
    h['TARGETS']=(SOURCE_UNIT,)
    h['PROTECTED']=tuple(sorted(set(h['PROTECTED'])|{SANDBOX_UNIT}))
    h['check_stop_scope']()
    protected=h['protected_ids']()
    all_others=all_running_ids(h,{SOURCE_UNIT})
    db=h['controller_path'](repo,int(units[SOURCE_UNIT]['MainPID']),args.controller_db)
    before=h['controller_state'](db)
    need(int(before['health'].get('pid',0))==int(units[SOURCE_UNIT]['MainPID']),'CONTROLLER_PID_MISMATCH')
    journal=h['resolve_repo_path'](repo,before['cursor']['path'])
    need(journal==repo/'data/live-observation/hilega-directional-v1/step-audit.jsonl','SOURCE_JOURNAL_UNEXPECTED')
    h['validate_checkpoint'](journal,before['cursor'],before['cursor'])
    print('SANDBOX_FLAT_PRECHECK',h['sandbox_state'](repo),flush=True)
    previous=h['baseline']({SOURCE_UNIT:units[SOURCE_UNIT]},30)
    print('PRE_RESOURCE_SAMPLE',json.dumps(previous),flush=True)
    with tempfile.TemporaryDirectory(prefix='hilega-phase7-') as tmp:
        stage=Path(tmp);release,pin=stage_release(h,active,stage)
        qualification(h,repo,active,release,stage,journal,args.tests)
        if not args.apply:
            print('PHASE7_QUALIFICATION_ONLY_PASS',pin);return
        need(args.confirm_shadow_sandbox,'EXPLICIT_SHADOW_SANDBOX_REQUIRED')
        # Recheck live safety immediately before any persistent change.
        need(h['read_regular'](launcher)==raw and h['show'](SOURCE_UNIT)['MainPID']==units[SOURCE_UNIT]['MainPID'],'SOURCE_CHANGED_DURING_STAGE')
        need(h['protected_ids']()==protected,'PROTECTED_SERVICE_CHANGED')
        h['check_stop_scope']();before=h['controller_state'](db)
        h['sandbox_state'](repo);h['validate_checkpoint'](journal,before['cursor'],before['cursor'])
        backup=Path(tempfile.mkdtemp(prefix='hilega-phase7-backup-',dir=Path.home()))
        mode=launcher.stat().st_mode&0o777
        newlaunch=raw.replace(ACTIVE_PIN.encode(),pin.encode())
        ast.parse(newlaunch)
        for rel in (BINDING,DEP,'RELEASE-MANIFEST.json'):
            h['atomic_write'](backup/Path(rel).name,h['read_regular'](active/rel))
        h['atomic_write'](backup/'launcher.bak',raw)
        for i,path in enumerate(units[SOURCE_UNIT]['unit_files']):
            h['atomic_write'](backup/f'unit-{i}.bak',h['read_regular'](Path(path)))
        print('BACKUP_DIRECTORY:',backup,flush=True)
        newroot=active.parent/pin
        attempted=False
        try:
            if not newroot.exists():
                work=Path(tempfile.mkdtemp(prefix='.phase7-',dir=active.parent))
                try:
                    shutil.copytree(release,work/'release',copy_function=shutil.copy2)
                    os.rename(work/'release',newroot)
                finally:shutil.rmtree(work)
            report=h['manifest_report'](newroot)
            need(report['directory_manifest_pin_matches'] and report['manifest_contents_match'],'PUBLISHED_RELEASE_INVALID')
            need(h['read_regular'](launcher)==raw,'LAUNCHER_CHANGED')
            attempted=True;h['system']('stop',SOURCE_UNIT)
            need(h['show'](SOURCE_UNIT)['ActiveState']=='inactive','SOURCE_STOP_NOT_CONFIRMED')
            h['controller_state'](db)
            need(h['protected_ids']()==protected,'PROTECTED_SERVICE_CHANGED')
            h['atomic_write'](launcher,newlaunch,mode)
            started=int(time.time());h['system']('start',SOURCE_UNIT)
            h['postcheck'](db,journal,before,protected,started,units)
            print('SANDBOX_FLAT_POSTCHECK',h['sandbox_state'](repo),flush=True)
            current=h['inspect_unit'](SOURCE_UNIT,repo)
            samples=h['baseline']({SOURCE_UNIT:current},30)
            print('POST_RESOURCE_SAMPLE',json.dumps(samples),flush=True)
            need(h['protected_ids']()==protected,'PROTECTED_SERVICE_CHANGED')
            # Compare known pre-existing running units; timers may add units.
            others=all_running_ids(h,{SOURCE_UNIT})
            print('OTHER_RUNNING_SERVICE_PID_CHANGES:',json.dumps([u for u,p in all_others.items() if others.get(u)!=p]),flush=True)
            need(all('cpu_pct' in s for s in previous+samples) and bool(samples) and bool(previous),'RESOURCE_SAMPLE_UNAVAILABLE')
            cpu=sum(s['cpu_pct'] for s in samples);old_cpu=sum(s['cpu_pct'] for s in previous)
            writes=sum(s['accounted_write_bytes_delta'] for s in samples)
            dropped=cpu<old_cpu
            target=dropped and cpu<20 and writes<10*1024*1024
            print('SOURCE_CPU_DROP_OBSERVED:',str(dropped).lower(),flush=True)
            print('PHASE7_RESOURCE_TARGET_PASS:',str(target).lower(),flush=True)
            h['atomic_write'](backup/'RESULT.json',json.dumps(dict(release=str(newroot),before=previous,after=samples,performance_target=target),indent=2).encode())
            print('DEPLOYMENT_PASS',flush=True)
        except BaseException:
            if attempted:
                print('PHASE7_ROLLBACK_ATTEMPT',flush=True)
                h['system']('stop',SOURCE_UNIT)
                need(h['read_regular'](launcher) in (raw,newlaunch),'ROLLBACK_LAUNCHER_CONFLICT')
                h['atomic_write'](launcher,raw,mode)
                started=int(time.time());h['system']('start',SOURCE_UNIT)
                h['postcheck'](db,journal,before,protected,started,units)
                print('PHASE7_ROLLBACK_PASS',flush=True)
            raise

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--previous',type=Path,required=True)
    p.add_argument('--tests',type=Path,required=True)
    p.add_argument('--repo',type=Path,default=Path.home()/'RB-ITOS-AI')
    p.add_argument('--controller-db',type=Path)
    g=p.add_mutually_exclusive_group(required=True);g.add_argument('--qualify',action='store_true');g.add_argument('--apply',action='store_true')
    p.add_argument('--confirm-shadow-sandbox',action='store_true')
    deploy(p.parse_args())
