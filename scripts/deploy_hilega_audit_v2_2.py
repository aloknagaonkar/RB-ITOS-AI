"""V2.2 deployment inspection stage only. No apply or rollback is authorized.

Run on live VM to resolve actual worker launch paths, release integrity and
read-only resource baseline. No writes to repository, units, journal or DB.
A reviewed release-builder/rollback implementation follows this report.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time

CANDIDATE='c79018b02958146e97ae9028ee7ee0ceb09c3b94'
BASE='2d408c6b14bac7ddb512caf7e3d5b0131e432893'
TARGETS=('hilega-production-source-worker.service','hilega-upstox-sandbox.service')
PROTECTED=('hilega-api.service','hilega-worker.service',
           'hilega-e08-validation-monitor.service','hilega-upstox-sandbox.service',
           'nifty-three-strike-oi-worker.service')
PROTECTED=tuple(x for x in PROTECTED if x not in TARGETS)
FILES={
 'backend/market_lab/hilega_preparation_runtime_v1/source.py':(
     '6d5fe3edb18671712db1d6d5166093bec061acfa','14d22672db2d7cb634ca0f1f2b63b78ec633146d'),
 'backend/market_lab/hilega_sandbox_event_bridge_v1.py':(
     '66d85c48f43aa4ea45acf7c75dbda790f3c2fa23','d74c75675f1ff34dfc3cf7130a03b5c7b269a4cf'),
 'backend/market_lab/hilega_verified_audit_snapshot_v1.py':(
     'cdffb56ee485c08d7d879d139c5e958453f0d482','cdffb56ee485c08d7d879d139c5e958453f0d482'),
 'backend/market_lab/hilega_verified_audit_reader_v2.py':(
     '8ef0d1fdb42b1e57a0daf84f275e21fa37a0c757','8ef0d1fdb42b1e57a0daf84f275e21fa37a0c757'),
 'backend/market_lab/hilega_verified_audit_reader_v2_1.py':(
     '0893bb0776d922f0c46724165460814763fcc36e','0893bb0776d922f0c46724165460814763fcc36e'),
 'backend/market_lab/hilega_verified_audit_reader_v2_2.py':(
     '38c976bb1b1e0d53ab2a982d6ae0390e638aa8bb','38c976bb1b1e0d53ab2a982d6ae0390e638aa8bb'),
}
PROPS=('Id','LoadState','ActiveState','SubState','MainPID','NRestarts',
       'WorkingDirectory','FragmentPath','DropInPaths','ControlGroup','UnitFileState',
       'ExecMainStartTimestamp','ExecStart')


def hashes(path):
    if path.is_symlink() or not path.is_file():
        return {'status':'MISSING_OR_SYMLINK'}
    before=path.stat()
    data=path.read_bytes()
    after=path.stat()
    if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(
            after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
        return {'status':'CHANGED_DURING_READ'}
    return {'status':'READ','sha256':hashlib.sha256(data).hexdigest(),
            'git_blob':hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest(),
            'size':len(data)}


def code_files(root):
    out={}
    for rel,(base,candidate) in FILES.items():
        item=hashes(root/rel)
        blob=item.get('git_blob')
        item['matches_reviewed_baseline']=blob==base
        item['matches_reviewed_candidate']=blob==candidate
        out[rel]=item
    return out


def show(unit):
    args=['systemctl','--user','show',unit,'--no-pager','--property='+','.join(PROPS)]
    p=subprocess.run(args,check=True,capture_output=True,text=True,timeout=10)
    return dict(line.split('=',1) for line in p.stdout.splitlines() if '=' in line)


def safe_path(token,cwd,repo):
    p=Path(token)
    if not p.is_absolute():p=cwd/p
    p=p.resolve()
    return p if p.is_relative_to(repo) and p.is_file() else None


def argv_summary(argv,cwd,repo):
    # Never emit raw command line or environment values (possible credentials).
    scripts=set()
    modules=set()
    flags=set()
    for i,arg in enumerate(argv):
        if arg.startswith('--'):flags.add(arg.split('=',1)[0])
        if arg.endswith('.py'):
            p=safe_path(arg,cwd,repo)
            if p:scripts.add(str(p))
        if arg=='-m' and i+1<len(argv) and re.fullmatch(r'market_lab\.[A-Za-z0-9_.]+',argv[i+1]):
            modules.add(argv[i+1])
    return {'python_scripts':sorted(scripts),'python_modules':sorted(modules),'flag_names':sorted(flags)}


def group_pids(props):
    pids=set()
    main=int(props.get('MainPID') or 0)
    if main:pids.add(main)
    group=props.get('ControlGroup','')
    if group.startswith('/') and '..' not in Path(group).parts:
        root=Path('/sys/fs/cgroup')/group.lstrip('/')
        try:
            for child in [root/'cgroup.procs',*root.glob('*/cgroup.procs')]:
                if child.is_file():pids.update(map(int,child.read_text().split()))
        except (OSError,ValueError):pass
    return sorted(pids)


def process(pid,repo):
    try:
        proc=Path('/proc')/str(pid)
        argv=[x.decode(errors='replace') for x in (proc/'cmdline').read_bytes().split(b'\0') if x]
        cwd=(proc/'cwd').resolve(strict=True)
        result={'pid':pid,'cwd':str(cwd),'exe':str((proc/'exe').resolve(strict=True))}
        result.update(argv_summary(argv,cwd,repo))
        return result
    except OSError:return {'pid':pid,'status':'PROCESS_DISAPPEARED'}


def inspect_unit(unit,repo):
    props=show(unit)
    command=props.pop('ExecStart','')
    result=dict(props)
    result['execstart_sha256']=hashlib.sha256(command.encode()).hexdigest()
    # Extract only existing Python scripts, not arbitrary argument values.
    cwd=Path(props.get('WorkingDirectory') or repo)
    script_tokens=re.findall(r'[A-Za-z0-9_./+-]+\.py(?=[ ;}]|$)',command)
    result['execstart_scripts']=sorted({str(p) for t in script_tokens if (p:=safe_path(t,cwd,repo))})
    result['execstart_modules']=re.findall(r'-m\s+(market_lab\.[A-Za-z0-9_.]+)',command)
    result['processes']=[process(pid,repo) for pid in group_pids(props)]
    paths=[props.get('FragmentPath','')]
    try:paths+=shlex.split(props.get('DropInPaths',''))
    except ValueError:result['dropin_parse_error']=True
    result['unit_files']={p:hashes(Path(p)) for p in paths if p}
    return result


def manifest_report(root):
    manifest=root/'RELEASE-MANIFEST.json'
    info=hashes(manifest)
    out={'root':str(root),'manifest':info,'code_files':code_files(root),
         'rehearse':hashes(root/'rehearse.py'),'closed_worker_launcher':hashes(root/'closed_worker_launcher.py')}
    out['directory_manifest_pin_matches']=info.get('sha256')==root.name
    if info.get('status')!='READ':return out
    raw=manifest.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=info['sha256']:
        out['manifest_changed']=True;return out
    obj=json.loads(raw)
    files=obj.get('files')
    out['manifest_keys']=sorted(obj)
    if not isinstance(files,dict):
        out['manifest_schema_supported']=False;return out
    bad=[]
    for name,expected in files.items():
        rel=Path(name)
        if rel.is_absolute() or '..' in rel.parts:
            bad.append(str(name));continue
        path=root/rel
        if any(p.is_symlink() for p in (path,*path.parents)) or hashes(path).get('sha256')!=expected:
            bad.append(str(name))
    out.update(manifest_schema_supported=True,manifest_file_count=len(files),
               manifest_bad_files=bad,manifest_contents_match=not bad)
    return out


def sample(pid):
    try:
        proc=Path('/proc')/str(pid)
        fields=(proc/'stat').read_text().rsplit(')',1)[1].split()
        io=dict(line.split(':',1) for line in (proc/'io').read_text().splitlines())
        tmp=0
        for fd in (proc/'fd').iterdir():
            try:
                name=os.readlink(fd)
                if name.startswith('/tmp/') or name.startswith('/var/tmp/'):tmp+=1
            except OSError:pass
        return {'cpu_ticks':int(fields[11])+int(fields[12]),'start_ticks':int(fields[19]),
                'accounted_write_bytes':int(io['write_bytes']),'logical_write_bytes':int(io['wchar']),
                'tmp_open_fd_count':tmp}
    except (OSError,ValueError,KeyError,IndexError):return None


def baseline(targets,seconds):
    pids={p['pid']:u for u,x in targets.items() for p in x['processes']}
    first={p:sample(p) for p in pids}
    start=time.monotonic()
    if pids:time.sleep(seconds)
    elapsed=time.monotonic()-start
    out=[]
    for p,u in pids.items():
        a,b=first[p],sample(p)
        if not a or not b or a['start_ticks']!=b['start_ticks']:
            out.append({'unit':u,'pid':p,'status':'NOT_COMPARABLE'});continue
        out.append({'unit':u,'pid':p,'sample_seconds':round(elapsed,3),
            'cpu_pct':round((b['cpu_ticks']-a['cpu_ticks'])/os.sysconf('SC_CLK_TCK')/elapsed*100,3),
            'accounted_write_bytes_delta':b['accounted_write_bytes']-a['accounted_write_bytes'],
            'logical_write_bytes_delta':b['logical_write_bytes']-a['logical_write_bytes'],
            'tmp_open_fds_before':a['tmp_open_fd_count'],'tmp_open_fds_after':b['tmp_open_fd_count']})
    return out


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inspect',action='store_true')
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--rollback',action='store_true')
    parser.add_argument('--repo',type=Path,default=Path.home()/'RB-ITOS-AI')
    parser.add_argument('--sample-seconds',type=int,default=5,choices=range(1,61))
    args=parser.parse_args()
    if args.apply or args.rollback:
        parser.exit(3,'STOP: package inspection stage only; release identity and execution gates pending; no changes made\n')
    repo=args.repo.resolve(strict=True)
    units={u:inspect_unit(u,repo) for u in (*TARGETS,*PROTECTED)}
    roots=set()
    launchers={}
    for u in TARGETS:
        item=units[u]
        scripts=set(item['execstart_scripts'])
        scripts.update(s for p in item['processes'] for s in p.get('python_scripts',[]))
        for name in scripts:
            path=Path(name)
            launchers[name]=hashes(path)
            if path.is_file() and path.stat().st_size<2_000_000:
                for match in re.findall(r'/[^\s\x22\x27;]+/data/runtime/hilega-closed-releases/[0-9a-f]{64}',path.read_text(errors='replace')):
                    root=Path(match).resolve()
                    if root.is_relative_to(repo) and root.is_dir():roots.add(root)
    report={'candidate_commit':CANDIDATE,'baseline_commit':BASE,'repo':str(repo),
            'units':units,'launchers':launchers,'workspace_code':code_files(repo),
            'referenced_release_bundles':[manifest_report(root) for root in sorted(roots)],
            'resource_baseline':baseline({u:units[u] for u in TARGETS},args.sample_seconds),
            'resource_note':'proc IO is total process IO; temporary open FDs are not temp-write byte counts',
            'apply_authorized':False,'live_files_modified':False,'services_restarted':False,
            'remaining_gates':['exact active release identity builder and dependencies',
              'controller paused and sandbox flat/disarmed with no pending or uncertain orders',
              'E08/five-leg execution parity or explicit independently reviewed boundary isolation',
              'staged release qualification, checkpoint and heartbeat checks, rollback rehearsal']}
    # Restricted control snapshot: never print tokens, account IDs, or entire control file.
    control=repo/'data/live-observation/hilega-upstox-sandbox-v2/control.json'
    if control.is_file() and not control.is_symlink():
        try:
            c=json.loads(control.read_text())
            report['sandbox_control_subset']={k:c[k] for k in ('armed','kill_switch','session_date','strategy_id') if k in c}
        except (OSError,ValueError):report['sandbox_control_subset']='UNREADABLE'
    print(json.dumps(report,indent=2,sort_keys=True))
    print('READ_ONLY_DEPLOYMENT_INSPECTION_COMPLETED')
    print('LIVE_DEPLOYMENT_CLEARED: false')


if __name__=='__main__':
    main()
