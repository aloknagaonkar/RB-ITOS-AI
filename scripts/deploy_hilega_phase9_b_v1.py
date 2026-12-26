"""Phase 9B: isolated qualification, atomic frontend publish, display-only restart."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile
import time
from datetime import datetime, timezone
from urllib.request import urlopen
from zoneinfo import ZoneInfo

TARGET='hilega-display-subscriptions.service'
WORKER='tools/hilega_display_subscriptions_v1/subscription_worker.py'
READER='backend/market_lab/hilega_display_subscription_reader_v1.py'
CACHE='backend/market_lab/hilega_ui_journal_cache_v1.py'
JOURNAL='data/live-observation/hilega-directional-v1/step-audit.jsonl'
STATUS='data/live-observation/hilega-strike-observation-v1/display-subscription-status.json'
BASE={
 'frontend/src/App.tsx':'5f8c203d6877fb71bd54765692dc44ef9f8842d4',
 'frontend/src/NiftyThreeStrikeOi.tsx':'1e7e9d904549c5fbfd9b92ba09d82ba9f319627a',
 'frontend/src/hilegaDecisionTable.tsx':'545dffeae1f8d858dd481a57338698bd6f51d46f',
 'frontend/src/hilegaDirectionalCandleTable.tsx':'67cd2ba7544c68c848a7966ae0d4845f9cfbde5d',
 'frontend/src/hilegaE08ValidationMonitor.tsx':'5dfbd38d87c38cfffe506ba838bbaa127b3ca531',
 'frontend/src/hilegaLivePolling.ts':'19d05a7547e3e669f9215b07318aaa3c1fb4c7f5',
 'frontend/src/hilegaMilegaShadow.tsx':'8310d32b6ff41f4a6e38a4afb7146e774724dbf7',
 'frontend/src/hilegaPcrContext.tsx':'ee8ffdb768e69bfcb19cbccb0c9bad636b9a0eb8',
 'frontend/src/hilegaE08Polling.ts':'cf34cfac680174b035556f367d6c8e8ab42a8b91',
 WORKER:'ea102a35a31e572ca0195b62ae97856ba1a5bc4c'}
PROTECTED=('hilega-api.service','hilega-e08-lifecycle-v1.service',
 'hilega-e08-validation-monitor.service','hilega-policy-observer.service',
 'hilega-production-source-worker.service','hilega-upstox-sandbox.service',
 'hilega-worker.service','hilega-vwap-collector.service','nifty-three-strike-oi-worker.service')
IST=ZoneInfo('Asia/Kolkata')

def need(ok,reason):
    if not ok:raise RuntimeError(reason)

def regular(path):
    need(path.is_file() and not path.is_symlink(),'NOT_REGULAR: '+str(path))
    return path.read_bytes()

def blob(raw):
    return hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()

def signature(path):
    s=path.stat()
    return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns

def manifest(path,ignore=()):
    return {str(p.relative_to(path)):hashlib.sha256(regular(p)).hexdigest()
            for p in path.rglob('*') if p.is_file()
            and not set(p.relative_to(path).parts).intersection(ignore)}

def command(*args,**kw):
    return sp.run(args,check=True,**kw)

def unit(u):
    raw=sp.check_output(['systemctl','--user','show',u,'-p','MainPID,ActiveState,NRestarts,InvocationID'],text=True)
    return dict(x.split('=',1) for x in raw.splitlines() if '=' in x)

def protected():
    raw=sp.check_output(['systemctl','--user','list-units','--type=service','--state=running','--no-legend','--plain'],text=True)
    units={x.split()[0] for x in raw.splitlines() if x.strip()}|set(PROTECTED)
    return {u:unit(u) for u in sorted(units-{TARGET})}

def pid():
    state=unit(TARGET);p=int(state['MainPID'])
    need(state['ActiveState']=='active' and p>0,'DISPLAY_WORKER_NOT_ACTIVE')
    return p

def check_worker(repo,p):
    argv=Path(f'/proc/{p}/cmdline').read_bytes().decode().split('\0')
    need(str(repo/WORKER) in argv and '--repo' in argv,'UNEXPECTED_DISPLAY_RUNTIME')
    need(Path(argv[argv.index('--repo')+1]).resolve()==repo,'UNEXPECTED_DISPLAY_REPO')

def rss(p):
    for line in Path(f'/proc/{p}/status').read_text().splitlines():
        if line.startswith('VmRSS:'):return round(int(line.split()[1])/1024,2)
    raise RuntimeError('RSS_UNAVAILABLE')

def http(path):
    with urlopen('http://127.0.0.1:8123'+path,timeout=10) as r:
        need(r.status==200,'HTTP_FAILURE: '+path)
        return r.read()

def smoke(dist):
    index=regular(dist/'index.html')
    need(http('/')==index,'LIVE_INDEX_MISMATCH')
    for asset in re.findall(r'(?:src|href)="(/assets/[^"]+)"',index.decode()):
        need(http(asset)==regular(dist/asset.lstrip('/')),'LIVE_ASSET_MISMATCH')
    need(json.loads(http('/api/health')).get('status')=='ok','API_HEALTH_FAILED')

def copy_atomic(src,dst):
    fd,tmp=tempfile.mkstemp(dir=dst.parent,prefix='.phase9b-')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(regular(src));f.flush();os.fsync(f.fileno())
        os.chmod(tmp,src.stat().st_mode&0o777)
        os.replace(tmp,dst)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def exchange(a,b):
    fn=ctypes.CDLL(None,use_errno=True).renameat2
    fn.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
    fn.restype=ctypes.c_int
    if fn(-100,os.fsencode(a),-100,os.fsencode(b),2):
        raise OSError(ctypes.get_errno(),'atomic directory exchange failed')

def heartbeat(repo,started):
    raw=json.loads(regular(repo/STATUS))
    stamp=datetime.fromisoformat(raw['generated_at'])
    age=(datetime.now(timezone.utc)-stamp).total_seconds()
    return (stamp.timestamp()>=started and 0<=age<=10 and raw['status']=='SUBSCRIPTIONS_CURRENT'
            and raw.get('orders_enabled') is False and raw.get('strategy_evaluated') is False)

def wait_health(repo,old,started,limit=90):
    deadline=time.monotonic()+limit
    while time.monotonic()<deadline:
        try:
            p=pid()
            if p!=old and heartbeat(repo,started):
                check_worker(repo,p);return p
        except (OSError,ValueError,KeyError,RuntimeError):pass
        time.sleep(1)
    raise RuntimeError('DISPLAY_HEARTBEAT_TIMEOUT')

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--repo',type=Path,required=True)
    p.add_argument('--package',type=Path,required=True)
    m=p.add_mutually_exclusive_group(required=True)
    m.add_argument('--apply',action='store_true');m.add_argument('--qualify',action='store_true')
    a=p.parse_args();os.umask(0o077)
    repo=a.repo.resolve();package=a.package.resolve();front=repo/'frontend'
    need(front.is_dir() and not front.is_symlink() and (front/'dist').is_dir() and not (front/'dist').is_symlink(),'FRONTEND_DIST_INVALID')
    old=pid();check_worker(repo,old);others=protected()
    need(all(others[u]['ActiveState']=='active' for u in PROTECTED),'PROTECTED_UNIT_NOT_ACTIVE')
    before=rss(old)
    def baseline():
        for rel,h in BASE.items():need(blob(regular(repo/rel))==h,'LIVE_SOURCE_HASH_MISMATCH: '+rel)
        need(blob(regular(repo/CACHE))=='5e78f41c2cf3e597b631e0071313c4bb50bec9da','API_CACHE_BASELINE_MISMATCH')
        need(not (repo/READER).exists() and not (repo/READER).is_symlink(),'READER_ALREADY_PRESENT')
    baseline()
    original=manifest(front,('node_modules','dist','.git'))
    old_dist=manifest(front/'dist')
    smoke(front/'dist')
    backup=None
    if a.apply:
        backup=Path(tempfile.mkdtemp(prefix='hilega-phase9b-backup-'+datetime.now(IST).strftime('%Y%m%d-%H%M%S')+'-',dir=Path.home()))
        for rel in BASE:
            dst=backup/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(repo/rel,dst)
        shutil.copytree(front/'dist',backup/'dist')
        (backup/'protected-before.json').write_text(json.dumps(others,indent=2))
        print('BACKUP_DIRECTORY:',backup,flush=True)
    with tempfile.TemporaryDirectory(prefix='.hilega-phase9b-stage-',dir=repo.parent) as t:
        stage=Path(t)
        shutil.copytree(front,stage/'frontend',ignore=shutil.ignore_patterns('node_modules','dist','.git','*.tsbuildinfo'))
        shutil.copytree(repo/'backend',stage/'backend',ignore=shutil.ignore_patterns('__pycache__','*.db','*.db-*','*.sqlite*','*.jsonl'))
        for rel in (*BASE,READER,'tests/test_hilega_phase9_b_v1.py','frontend/tests/e08Polling.test.mjs'):
            dst=stage/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(package/rel,dst)
        env={**os.environ,'HOME':str(stage/'home'),'TMPDIR':str(stage/'tmp'),'PYTHONDONTWRITEBYTECODE':'1'}
        (stage/'home').mkdir();(stage/'tmp').mkdir()
        test=stage/'tests/test_hilega_phase9_b_v1.py'
        command(sys.executable,'-I','-B',str(test),env=env,cwd=stage)
        journal=repo/JOURNAL;need(not journal.is_symlink() and journal.is_file(),'JOURNAL_NOT_REGULAR')
        sig=signature(journal);snapshot=stage/'journal.jsonl'
        shutil.copyfile(journal,snapshot)
        need(signature(journal)==sig and snapshot.stat().st_size==sig[2],'JOURNAL_CHANGED_DURING_PRIVATE_COPY')
        def replay(mode,env):
            raw=sp.check_output([sys.executable,'-I','-B',str(test),'--real',str(snapshot),mode],env=env,cwd=stage,text=True)
            return json.loads(raw.strip().splitlines()[-1])
        ref=replay('baseline',env)
        new=replay('candidate',{**env,'PHASE9B_EXPECTED':json.dumps(ref)})
        need(new['keys']==ref['keys'] and new['peak_rss_mib']<150,'REAL_PARITY_OR_RSS_GATE_FAILED')
        print('REAL_JOURNAL_PARITY_PASS',json.dumps({'sessions':list(new['keys']),'baseline_peak_mib':ref['peak_rss_mib'],'candidate_peak_mib':new['peak_rss_mib']}),flush=True)
        build=stage/'frontend'
        command('npm','ci','--no-audit','--no-fund',cwd=build)
        command('npm','run','build',cwd=build)
        verify=stage/'compiled';verify.mkdir()
        command(str(build/'node_modules/.bin/tsc'),str(build/'src/hilegaE08Polling.ts'),'--target','ES2022','--module','ES2022','--lib','ES2022,DOM','--strict','--skipLibCheck','--outDir',str(verify),cwd=build)
        module=verify/'hilegaE08Polling.mjs';(verify/'hilegaE08Polling.js').rename(module)
        command('node','--test',str(build/'tests/e08Polling.test.mjs'),env={**os.environ,'E08_POLLING_MODULE':module.as_uri()})
        print('STAGED_BUILD_AND_10_TESTS_PASS',flush=True)
        baseline()
        need(manifest(front,('node_modules','dist','.git'))==original and manifest(front/'dist')==old_dist,'FRONTEND_CHANGED_DURING_BUILD')
        need(protected()==others and pid()==old,'SERVICE_CHANGED_DURING_BUILD')
        if a.qualify:
            print('QUALIFICATION_PASS — NO_LIVE_CHANGES');return
        for src in (front/'dist/assets').rglob('*'):
            if src.is_file():
                dst=build/'dist/assets'/src.relative_to(front/'dist/assets')
                if dst.exists():need(regular(src)==regular(dst),'HASHED_ASSET_COLLISION')
                else:dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst)
        changed=[];swapped=False;restart_attempted=False
        try:
            for rel in (*BASE,READER):
                copy_atomic(stage/rel,repo/rel);changed.append(rel)
            exchange(front/'dist',build/'dist');swapped=True
            smoke(front/'dist')
            need(protected()==others and pid()==old,'PROTECTED_STATE_CHANGED_BEFORE_RESTART')
            start=time.time();restart_attempted=True
            command('systemctl','--user','restart',TARGET)
            newpid=wait_health(repo,old,start)
            samples=[]
            for i in range(7):
                need(pid()==newpid and heartbeat(repo,start),'DISPLAY_HEALTH_CHANGED')
                samples.append(rss(newpid))
                if i<6:time.sleep(5)
            need(max(samples)<150,'DISPLAY_RSS_ABOVE_150_MIB')
            smoke(front/'dist')
            need(protected()==others,'PROTECTED_SERVICES_CHANGED')
            report={'backup':str(backup),'before_rss_mib':before,'after_rss_mib':samples[-1],
                    'warm_max_rss_mib':max(samples),'tests_passed':10,'real_journal_parity':True,
                    'restarted_only':TARGET,'protected_services_unchanged':True}
            (backup/'deployment-result.json').write_text(json.dumps(report,indent=2))
            print('DEPLOYMENT_PASS',json.dumps(report),flush=True)
        except BaseException:
            if swapped:exchange(front/'dist',build/'dist')
            for rel in reversed(changed):
                if rel==READER:(repo/rel).unlink()
                else:copy_atomic(backup/rel,repo/rel)
            if restart_attempted:
                previous=int(unit(TARGET).get('MainPID',0));started=time.time()
                command('systemctl','--user','restart',TARGET)
                wait_health(repo,previous,started)
            smoke(front/'dist')
            print('ROLLBACK_PASS',flush=True)
            raise

if __name__=='__main__':main()
