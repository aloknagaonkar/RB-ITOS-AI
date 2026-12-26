"""Fail-closed qualification and controlled V1.5/20-20 rollout.
Run against two git-exported trees; no Git checkout, broker or DB mutations.
"""
import argparse, hashlib, json, os, shutil, subprocess, sys, tempfile, time, runpy
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.request import build_opener, ProxyHandler
from urllib.error import HTTPError, URLError

IST=ZoneInfo('Asia/Kolkata')
PIN='06b4b97fc13b30332ec0d171ecfd4495aaa28f7294365787d7d70226ea48e99b'
TARGETS=('hilega-api.service','hilega-worker.service','hilega-policy-observer.service','hilega-e08-lifecycle-v1.service')
PROTECTED=('hilega-production-source-worker.service','hilega-upstox-sandbox.service','hilega-e08-validation-monitor.service','hilega-vwap-collector.service','nifty-three-strike-oi-worker.service','hilega-display-subscriptions.service')
LIFE='scripts/hilega_e08_lifecycle_v1.py'
FILES=['backend/market_lab/hilega_e08_historical_primary_v1.py','backend/market_lab/hilega_e08_shadow_api_v1.py','backend/market_lab/hilega_three_minute_v1/hilega_combined_policy_v1.py','frontend/src/hilegaHistoricalReplay.tsx',LIFE,'research/hilega-e08/upgrade_v15_stage/hilega_combined_policy_v1.py','hilega_policy_live/publisher.py']
FILES+=['backend/market_lab/hilega_rsi_two_route_v1/'+n+'.py' for n in ('__init__','api','combined_base','data','engine_core','old_policy_302')]
FILES+=['backend/market_lab/hilega_rsi_two_route_v1/previous_v14/'+n+'.py' for n in ('__init__','combined_base','engine','engine_core','entry_filters','entry_routes','native_policy','native_replay','old_policy_302','owned_exit','policy','reference','zone_clearance')]
LIFE_BASE='f8ecd2cbcea5f09682853e9b6b824a9b0d0408ec3de70b6e1c856eb281bc0f53'
V2_SHA='5bdef6f2dd104a18502cd3ab57db0da0c63bc0f2452b7722c1a77729600c3d44'
V2='research/hilega-e08/continuity_v2/live_profile_validation.py'

def need(x,msg):
    if not x:raise RuntimeError(msg)
def read(p):return json.loads(p.read_bytes())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def run(*args,**kw):return subprocess.run(args,check=True,**kw)
def ctl(*args):return subprocess.check_output(['systemctl','--user',*args],text=True,timeout=90).strip()
def identity(u):return ctl('show',u,'-p','MainPID,InvocationID,ActiveState','--value')
def identities(units):return {u:identity(u) for u in units}
def api(path):
    opener=build_opener(ProxyHandler({}))
    for delay in (0,2,4,8,8,8,8,8,8):
        time.sleep(delay)
        try:
            with opener.open('http://127.0.0.1:8123'+path,timeout=15) as r:return json.load(r)
        except HTTPError as e:
            if e.code not in (429,502,503,504):raise
        except (URLError,TimeoutError):pass
    raise RuntimeError('API_WARMUP_FAILED:'+path)
def safe(repo):
    health=api('/api/health');need(health=={'status':'ok','execution':'not_enabled'},'EXECUTION_GUARD')
    status=read(repo/'data/runtime/hilega-e08-lifecycle-v1/STATUS.json')
    need(status.get('status') in ('NON_TRADING_DAY','SESSION_REVIEW_COMPLETE','SESSION_COMPLETE','WAITING_FOR_PREOPEN') and status.get('observation_only') is True and status.get('broker_execution_enabled') is False,'E08_NOT_IDLE')
    need(datetime.fromisoformat(status['checked_at']).astimezone(IST).date()==datetime.now(IST).date(),'LIFECYCLE_DATE_STALE')
    need(not ctl('list-units','--type=service','--state=active,activating','--no-legend','--plain','hilega-e08-independent-feed-capture-*','hilega-e08-primary-live-shadow-*'),'E08_SESSION_WORKERS_ACTIVE')
    pointer=read(repo/'config/hilega-e08-combined-live-view.json');report=Path(pointer['report_directory'])
    need(pointer['profile']=='20/20' and report.parent==Path.home() and read(report/'STATUS.json')['status']=='SESSION_REVIEW_COMPLETE','ARCHIVE_NOT_FINALIZED')
    for n,h in read(report/'PLAN.json')['stage_hashes'].items():need(Path(n).name==n and sha(report/n)==h,'ARCHIVE_PIN_MISMATCH:'+n)
    return report

def qualify(repo,package,stage):
    env={'HOME':str(stage/'home'),'PATH':os.environ['PATH'],'LANG':'C.UTF-8','PYTHONDONTWRITEBYTECODE':'1','TMPDIR':str(stage/'tmp')}
    for k in ('home','tmp'):(stage/k).mkdir()
    py=sys.executable
    def test(*args):run(py,'-I','-B',*args,cwd=package,env=env)
    test('research/hilega-e08/qualify_v14_archived_stage_v1.py')
    test('scripts/qualify_hilega_v15_source_contract.py','--release',str(repo/'data/runtime/hilega-closed-releases'/PIN))
    # All relevant application, producer, Source and lifecycle test modules;
    # archived E08 is separately tested above using its exact versioned graph.
    names=sorted({str(x.relative_to(package)) for pat in ('test_hilega_rsi_two_route*.py','test_hilega_v15*.py','test_hilega_combined_upgrade*.py','test_hilega_e08*.py','test_hilega_production_simulator_bridge*.py','test_hilega_phase7*.py','test_hilega_consumer_parity*.py','test_hilega*source*.py','test_hilega*event_contract*.py') for x in (package/'tests').glob(pat)})
    need(bool(names),'NO_REGRESSION_TESTS')
    test('-m','pytest','-q','--tb=line','-p','no:cacheprovider',*names)
    front=stage/'frontend';shutil.copytree(repo/'frontend',front,ignore=shutil.ignore_patterns('node_modules','dist','.git'))
    shutil.copy2(package/'frontend/src/hilegaHistoricalReplay.tsx',front/'src/hilegaHistoricalReplay.tsx')
    run('npm','ci','--no-audit','--no-fund',cwd=front,env=env);run('npm','run','build',cwd=front,env=env)
    need((front/'dist/index.html').is_file(),'BUILD_FAILED')
    return front/'dist'

def execution_preflight(repo,package):
    installer=package/'scripts/deploy_hilega_audit_v2_2.py'
    need(sha(installer)=='1e63167b016f0640fb06fe45085f7c4901548e04890c505dbf9b1695e4700b76','SAFETY_HELPER_PIN_MISMATCH')
    h=runpy.run_path(str(installer))
    pid=int(ctl('show','hilega-production-source-worker.service','-p','MainPID','--value'))
    db=h['controller_path'](repo,pid,None)
    state=h['controller_state'](db)
    need(int(state['health'].get('pid',0))==pid,'CONTROLLER_PID_MISMATCH')
    h['sandbox_state'](repo)
    return state

def replace(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    fd,temp=tempfile.mkstemp(prefix='.'+dst.name+'.',dir=dst.parent);os.close(fd)
    try:
        shutil.copy2(src,temp);os.replace(temp,dst)
    finally:Path(temp).unlink(missing_ok=True)

def check_live(repo,before):
    need(identities(PROTECTED)==before,'PROTECTED_SERVICE_CHANGED')
    for u in TARGETS:need(ctl('is-active',u)=='active','TARGET_NOT_ACTIVE:'+u)
    for path in ('/api/health','/api/config-schema','/api/state?history_limit=1','/api/live-shadow/hilega-pcr/context?horizon=300','/api/live-shadow/hilega-directional/status?fast=true','/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status','/api/nifty-three-strike-oi/data'):
        api(path)
    return safe(repo)

def main():
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,required=True);p.add_argument('--package',type=Path,required=True);p.add_argument('--baseline',type=Path,required=True);p.add_argument('--apply',action='store_true');a=p.parse_args()
    repo=a.repo.resolve();package=a.package.resolve();base=a.baseline.resolve();os.umask(0o077)
    b=Path(tempfile.mkdtemp(prefix='hilega-v15-backup-'+datetime.now(IST).strftime('%Y%m%d-%H%M%S')+'-',dir=Path.home()));print('BACKUP_DIRECTORY:',b,flush=True)
    report=safe(repo);before=identities(PROTECTED);need(sha(repo/V2)==V2_SHA,'V2_VALIDATOR_CHANGED')
    changes=[]
    for rel in FILES:
        dst=repo/rel;src=package/rel;old=base/rel
        need(src.is_file() and not any(x.is_symlink() for x in (dst,*dst.parents)),'UNSAFE_SOURCE:'+rel)
        if dst.is_file() and sha(dst)==sha(src):continue
        if dst.exists():
            need(dst.is_file() and sha(dst)==(LIFE_BASE if rel==LIFE else sha(old)),'LIVE_BASELINE_CHANGED:'+rel)
            out=b/'files'/rel;out.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(dst,out)
        else:need(not old.exists(),'LIVE_BASELINE_MISSING:'+rel)
        changes.append(rel)
    (b/'changes.json').write_text(json.dumps(changes,indent=2));shutil.copytree(repo/'frontend/dist',b/'dist')
    with tempfile.TemporaryDirectory(prefix='hilega-v15-qual-') as tmp:
        dist=qualify(repo,package,Path(tmp))
        print('QUALIFICATION_PASS',flush=True)
        if not a.apply:return
        safe(repo);need(identities(PROTECTED)==before,'PROTECTED_SERVICE_CHANGED')
        execution_preflight(repo,package)
        for rel in changes:
            dst=repo/rel;old=b/'files'/rel
            need((old.exists() and dst.is_file() and sha(dst)==sha(old)) or
                 (not old.exists() and not dst.exists()),'LIVE_CHANGED_DURING_QUALIFICATION:'+rel)
        manager_before=read(repo/'data/runtime/hilega-e08-lifecycle-v1/STATUS.json')['checked_at']
        old_dist=repo/'frontend/dist';new_dist=Path(tempfile.mkdtemp(prefix='.v15-dist-',dir=old_dist.parent));new_dist.rmdir();shutil.copytree(dist,new_dist)
        saved_dist=old_dist.parent/('.v15-dist-before-'+b.name)
        try:
            # Stop only approved services before changing their import graph.
            ctl('stop',*TARGETS)
            for rel in changes:replace(package/rel,repo/rel)
            os.rename(old_dist,saved_dist);os.rename(new_dist,old_dist)
            ctl('start','hilega-api.service','hilega-worker.service','hilega-policy-observer.service')
            api('/api/health');ctl('start','hilega-e08-lifecycle-v1.service')
            for _ in range(30):
                time.sleep(2)
                if read(repo/'data/runtime/hilega-e08-lifecycle-v1/STATUS.json')['checked_at']!=manager_before:break
            else:raise RuntimeError('NEW_LIFECYCLE_HEARTBEAT_MISSING')
            need(check_live(repo,before)==report,'ACTIVE_ARCHIVE_CHANGED');execution_preflight(repo,package)
            for rel in changes:need(sha(repo/rel)==sha(package/rel),'DEPLOYED_SOURCE_MISMATCH:'+rel)
            receipt=dict(status='DEPLOYMENT_PASS',backup=str(b),restarted=list(TARGETS),protected_services_unchanged=True,profile='20/20',version_installed='1.5.0',next_session_validation_pending=True,files={rel:sha(repo/rel) for rel in FILES})
            (b/'RESULT.json').write_text(json.dumps(receipt,indent=2));print('DEPLOYMENT_PASS',json.dumps(receipt),flush=True)
        except BaseException:
            ctl('stop',*TARGETS)
            for rel in changes:
                old=b/'files'/rel
                if old.exists():replace(old,repo/rel)
                else:(repo/rel).unlink(missing_ok=True)
            if saved_dist.exists():
                if old_dist.exists():shutil.rmtree(old_dist)
                os.rename(saved_dist,old_dist)
            ctl('start','hilega-api.service','hilega-worker.service','hilega-policy-observer.service')
            api('/api/health');ctl('start','hilega-e08-lifecycle-v1.service')
            check_live(repo,before);print('ROLLBACK_PASS',str(b),flush=True)
            raise
        finally:
            if new_dist.exists():shutil.rmtree(new_dist)

if __name__=='__main__':main()
