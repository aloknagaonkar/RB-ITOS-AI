"""Targeted VM deployment with private rehearsal, backup and rollback.
No git checkout, no broker calls, no time-of-day restriction. Only API and OI worker.
Run from a pinned extracted release; --apply is explicit.
"""
import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
from zoneinfo import ZoneInfo

BASE = {
    'backend/market_lab/nifty_three_strike_oi_api_v1.py':'fd9af3fb727daa616d80525dc6af75aaa1ad17976e6edb1183db8e1c3217aa79',
    'backend/market_lab/nifty_three_strike_oi_service_v1.py':'f718551facff1728c90bb75a6f0d6d14a73d327d0c42ad6e78b16c2adc9bec8f',
    'frontend/src/NiftyThreeStrikeOi.tsx':'36c975fb28a8a063baa27c92f5cb280db30f542a17679acaa22ddb9d70e28d43',
    'frontend/src/niftyThreeStrikeOi.css':'d1810e044ee29dcb8041877d00261eb10bd5e151eb64357712a63586a1a73e22',
}
TESTS=('tests/test_nifty_three_strike_oi_v1.py','tests/test_nifty_three_strike_oi_commentary_v1.py')
API='hilega-api.service'
OI='nifty-three-strike-oi-worker.service'
ROUTES=('/api/health','/api/config-schema','/api/state?history_limit=1','/api/live-shadow/hilega-pcr/context?horizon=300','/api/live-shadow/hilega-directional/status?fast=true','/api/live-shadow/hilega-rsi-two-route/e08/combined-live/status','/api/nifty-three-strike-oi/data')
RAW_KEYS=('time','observed_at','observation_id','base','expiry','spot','selected','ladder','call_change','put_change','difference','change','pcr','bases')


def need(ok,reason):
    if not ok:raise RuntimeError(reason)


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def regular(path):
    need(path.is_file() and not path.is_symlink(),f'EXPECTED_REGULAR_FILE: {path}')
    return path


def cmd(args,**kw):return subprocess.run(args,check=True,text=True,**kw)


def system(*args):return cmd(['systemctl','--user',*args],capture_output=True,timeout=90).stdout


def pid(unit):
    out=system('show',unit,'-p','MainPID','-p','ActiveState','-p','SubState')
    fields=dict(s.split('=',1) for s in out.splitlines() if '=' in s)
    need(fields.get('ActiveState')=='active' and int(fields.get('MainPID','0'))>0,'UNIT_NOT_ACTIVE: '+unit)
    return int(fields['MainPID'])


def protected():
    units=system('list-units','--type=service','--state=running','--plain','--no-legend','--no-pager')
    return {u:pid(u) for line in units.splitlines() if line.split() for u in [line.split()[0]]
            if u not in (API,OI) and (u.startswith('hilega-') or u.startswith('nifty-'))}


def check_protected(before):
    for u,p in before.items():need(pid(u)==p,'PROTECTED_PID_CHANGED: '+u)


TRANSIENT_HTTP={429,502,503,504}
RETRY_DELAYS=(2,4,8,8,8)


def request(path, attempts=6):
    """Retry only transient transport/HTTP failures, with endpoint-specific logs."""
    for i in range(attempts):
        try:
            with urlopen('http://127.0.0.1:8123'+path,timeout=10) as r:
                need(r.status==200,'HTTP_NOT_200: '+path)
                return r.read()
        except HTTPError as exc:
            reason='HTTP '+str(exc.code)
            retry=exc.code in TRANSIENT_HTTP
            exc.close()
            if not retry or i+1==attempts:
                raise RuntimeError('ROUTE_FAILED: '+path+' '+reason) from exc
        except (URLError,TimeoutError,ConnectionError) as exc:
            reason=type(exc).__name__
            if i+1==attempts:
                raise RuntimeError('ROUTE_FAILED: '+path+' '+reason) from exc
        delay=RETRY_DELAYS[min(i,len(RETRY_DELAYS)-1)]
        print(f'ROUTE_RETRY: {path} {reason} attempt={i+1}/{attempts} wait={delay}s',flush=True)
        time.sleep(delay)


def get(path, attempts=6):
    data=json.loads(request(path,attempts))
    print('ROUTE_HTTP_200:',path,flush=True)
    return data


def api_ready():
    h=get('/api/health',attempts=12)
    # A safety-contract change is never retryable.
    need(h.get('status')=='ok' and h.get('execution')=='not_enabled','API_EXECUTION_SAFETY_CHANGED')


def smoke():
    api_ready()
    data=None
    for route in ROUTES[1:]:data=get(route)
    return data


def core_recovery():
    """Recover only our targets; never loop systemctl restart on a failed probe."""
    # Explicit stop/reset/start clears a systemd start-limit-hit without changing
    # unit configuration or touching unrelated services.
    system('stop',API)
    system('reset-failed',API)
    system('start',API)
    api_ready()
    pid(API)
    request('/')
    print('ROLLBACK_API_RECOVERY_PASS',flush=True)
    system('reset-failed',OI)
    system('start',OI)
    pid(OI)
    get(ROUTES[-1])
    request('/nifty-three-strike-oi')
    print('ROLLBACK_OI_RECOVERY_PASS',flush=True)


def atomic(path,raw,mode):
    fd,name=tempfile.mkstemp(prefix='.nifty-commentary-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(raw);f.flush();os.fsync(f.fileno())
        os.chmod(name,mode);os.replace(name,path)
    finally:
        if os.path.exists(name):os.unlink(name)


def source_matches(live,package,applied=False):
    for rel,expected in BASE.items():
        need(sha(regular(live/rel))==(sha(regular(package/rel)) if applied else expected),'LIVE_SOURCE_HASH_MISMATCH: '+rel)


def ignored(directory,names):
    return [n for n in names if n in ('node_modules','dist','__pycache__','.git','.venv','.pytest_cache') or n.startswith(('.env','.nifty-')) or n.endswith(('.pyc','.db','.db-wal','.db-shm','.sqlite3'))]


def frontend_inputs(root):
    answer={}
    def walk(folder):
        for p in sorted(folder.iterdir()):
            if p.name in ignored(folder,[p.name]):continue
            need(not p.is_symlink(),'UNEXPECTED_FRONTEND_SYMLINK: '+str(p))
            if p.is_dir():walk(p)
            elif p.is_file():answer[str(p.relative_to(root))]=sha(p)
    walk(root);return answer


def rows_by_slot(state):return {r['time']:r for r in state.get('rows',[])}


def history_parity(old,new,allow_latest_replace=False):
    if not old:return
    a,b=rows_by_slot(old),rows_by_slot(new)
    need(old.get('date')==new.get('date'),'HISTORY_SESSION_CHANGED')
    need(set(a)<=set(b),'HISTORY_ROW_LOSS')
    latest=max(a,default=None)
    for k,row in a.items():
        if allow_latest_replace and k==latest:continue
        need(all(row.get(field)==b[k].get(field) for field in RAW_KEYS),'HISTORICAL_RAW_ROW_CHANGED: '+k)


def history_snapshot(path):return json.loads(regular(path).read_text()) if path.exists() else {}


def rehearse(live,package,stage,prior_history):
    shutil.copytree(live/'backend',stage/'backend',ignore=ignored)
    shutil.copytree(live/'frontend',stage/'frontend',ignore=ignored)
    (stage/'tests').mkdir()
    for rel in BASE:
        shutil.copy2(regular(package/rel),stage/rel)
    for rel in TESTS:shutil.copy2(regular(package/rel),stage/rel)
    (stage/'home').mkdir();(stage/'tmp').mkdir()
    env={'PATH':os.environ.get('PATH',os.defpath),'HOME':str(stage/'home'),'TMPDIR':str(stage/'tmp'),'LANG':'C.UTF-8','PYTHONDONTWRITEBYTECODE':'1','PYTHONPATH':str(stage/'backend')}
    cmd([sys.executable,'-B','-m','pytest','-q','-p','no:cacheprovider',*TESTS],cwd=stage,env=env,timeout=120)
    if prior_history.get('rows'):
        fixture=stage/'history.json';fixture.write_text(json.dumps(prior_history))
        code='''import sys,json
from datetime import datetime
from pathlib import Path
from market_lab.nifty_three_strike_oi_service_v1 import History,IST
p=Path(sys.argv[1]);h=History(p);s=json.loads(p.read_text());at=datetime.fromisoformat(s['date']+'T15:30:00').replace(tzinfo=IST)
with h.locked(): h.load(at,persist_migration=True)
'''
        cmd([sys.executable,'-B','-c',code,str(fixture)],cwd=stage,env=env,timeout=30)
        upgraded=history_snapshot(fixture);history_parity(prior_history,upgraded)
        need(all(r.get('commentary_schema')==2 and r.get('market_bias') and r.get('outlook_ahead') for r in upgraded['rows']),'BACKFILL_INCOMPLETE')
        print('PRIVATE_REAL_HISTORY_BACKFILL_PASS:',len(upgraded['rows']),flush=True)
    cmd(['npm','ci','--no-audit','--no-fund'],cwd=stage/'frontend',env=env,timeout=240)
    cmd(['npm','run','build'],cwd=stage/'frontend',env=env,timeout=180)
    need((stage/'frontend/dist/index.html').is_file(),'FRONTEND_BUILD_MISSING')
    print('STAGED_BACKEND_AND_FRONTEND_PASS',flush=True)


def main():
    p=argparse.ArgumentParser();p.add_argument('--repo',type=Path,default=Path.home()/'RB-ITOS-AI');p.add_argument('--package',type=Path,required=True)
    g=p.add_mutually_exclusive_group(required=True);g.add_argument('--qualify',action='store_true');g.add_argument('--apply',action='store_true');args=p.parse_args()
    os.umask(0o077);live=args.repo.resolve(strict=True);package=args.package.resolve(strict=True)
    source_matches(live,package)
    before_api=pid(API);before_oi=pid(OI);other=protected()
    smoke();hist=live/'data/nifty_three_strike_history.json';old_history=history_snapshot(hist)
    inputs=frontend_inputs(live/'frontend')
    with tempfile.TemporaryDirectory(prefix='nifty-commentary-qual-') as tmp:
        stage=Path(tmp);rehearse(live,package,stage,old_history)
        source_matches(live,package);need(frontend_inputs(live/'frontend')==inputs,'FRONTEND_INPUTS_CHANGED');check_protected(other)
        need(pid(API)==before_api and pid(OI)==before_oi,'TARGET_PID_CHANGED_DURING_QUALIFICATION')
        if not args.apply:print('QUALIFICATION_ONLY_PASS');return
        # Private backup, including the latest atomically published history. Do not roll
        # history backwards even if activation fails: raw observations are preserved.
        backup=Path(tempfile.mkdtemp(prefix='nifty-commentary-backup-'+datetime.now(ZoneInfo('Asia/Kolkata')).strftime('%Y%m%d-%H%M%S')+'-',dir=Path.home()))
        for rel in BASE:
            dst=backup/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(live/rel,dst)
        dist=live/'frontend/dist';need(dist.is_dir() and not dist.is_symlink(),'LIVE_DIST_UNAVAILABLE');shutil.copytree(dist,backup/'dist')
        latest_history=history_snapshot(hist)
        if latest_history: (backup/'history-before.json').write_text(json.dumps(latest_history))
        print('BACKUP_DIRECTORY:',backup,flush=True)
        # Stage frontend candidate on the same filesystem for atomic directory renames.
        candidate=Path(tempfile.mkdtemp(prefix='.nifty-commentary-dist-',dir=live/'frontend'))
        shutil.copytree(stage/'frontend/dist',candidate/'new');old_dir=candidate/'old'
        touched=False;cleanup=True
        try:
            source_matches(live,package);need(frontend_inputs(live/'frontend')==inputs,'FRONTEND_INPUTS_CHANGED')
            check_protected(other);smoke()
            touched=True;system('stop',OI)
            for rel in BASE:atomic(live/rel,(package/rel).read_bytes(),stat.S_IMODE((backup/rel).stat().st_mode))
            os.replace(dist,old_dir);os.replace(candidate/'new',dist)
            system('restart',API);api_ready();system('start',OI)
            data=smoke();source_matches(live,package,True);check_protected(other)
            need(pid(API)!=before_api and pid(OI)!=before_oi,'TARGET_PID_NOT_REPLACED')
            # API load enriches historical rows even before the worker next persists.
            history_parity(latest_history,dict(date=data['date'],rows=data['rows']),allow_latest_replace=True)
            need(all(row.get('commentary_schema')==2 and row.get('market_bias') and row.get('outlook_ahead') for row in data['rows']),'NEW_COMMENTARY_MISSING')
            if data.get('latest'):
                need(data.get('market_commentary',{}).get('market_bias') and data.get('base_guidance'),'LATEST_OUTLOOK_MISSING')
            need(isinstance(data.get('available_dates'),list),'REPLAY_DATE_LIST_MISSING')
            for day in data['available_dates']:
                if day<data['date']:
                    replay=get(ROUTES[-1]+'?session_date='+day)
                    need(replay.get('status')=='REPLAY' and replay.get('date')==day,'REPLAY_CONTRACT_INVALID')
                    break
            request('/nifty-three-strike-oi')
            assets=list((dist/'assets').glob('NiftyThreeStrikeOi-*'))
            need(any(a.suffix=='.js' for a in assets) and any(a.suffix=='.css' for a in assets),'NEW_FEATURE_ASSETS_MISSING')
            for asset in assets:
                need(hashlib.sha256(request('/assets/'+asset.name)).hexdigest()==sha(asset),'NEW_ASSET_UNAVAILABLE: '+asset.name)
            print(json.dumps(dict(status='DEPLOYMENT_PASS',rows_before=len(latest_history.get('rows',[])),rows_after=len(data['rows']),data_status=data['status'],api_pid=pid(API),oi_pid=pid(OI),other_service_pids_unchanged=True,history_backup=str(backup/'history-before.json'),latest_commentary=data.get('market_commentary')),indent=2),flush=True)
        except BaseException as original:
            print('ACTIVATION_ERROR:',type(original).__name__,str(original),flush=True)
            if touched:
                cleanup=False  # retain both candidate and backup if rollback itself fails
                print('ROLLBACK_ATTEMPT',flush=True)
                system('stop',OI)
                for rel in BASE:atomic(live/rel,(backup/rel).read_bytes(),stat.S_IMODE((backup/rel).stat().st_mode))
                if old_dir.exists():
                    if dist.exists():os.replace(dist,candidate/'failed')
                    os.replace(old_dir,dist)
                source_matches(live,package)
                print('ROLLBACK_FILES_RESTORED',flush=True)
                core_recovery()
                cleanup=True
                print('ROLLBACK_CORE_PASS — HISTORY NEVER REWOUND',flush=True)
                # A route-level failure after recovery is reported, not used to
                # restart the API a second time.
                try:
                    smoke();check_protected(other)
                except Exception as exc:
                    print('ROLLBACK_ADDITIONAL_HEALTH_CHECK_FAILED:',str(exc),flush=True)
                    raise RuntimeError('ROLLBACK_CORE_RECOVERED_ADDITIONAL_CHECK_FAILED') from exc
                print('ROLLBACK_PASS — HISTORY NEVER REWOUND',flush=True)
            raise
        finally:
            if cleanup:shutil.rmtree(candidate,ignore_errors=True)
            else:print('ROLLBACK_FILES_RETAINED:',candidate,flush=True)


if __name__=='__main__':main()
