"""Pinned V2.2 closed-market Shadow/Sandbox deployment and inspection."""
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



PAYLOAD={'backend/market_lab/hilega_preparation_runtime_v1/source.py': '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', 'backend/market_lab/hilega_sandbox_event_bridge_v1.py': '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', 'backend/market_lab/hilega_verified_audit_reader_v2.py': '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', 'backend/market_lab/hilega_verified_audit_reader_v2_1.py': 'eNq1Wt1z2zYSf9dfgUsfRF5oxs7N9cGtOpVlxUnjSjnJTpvJZDgQCVk8k4QOIG2rd/e/3+4CpECJspM0pxeT4GKxHz/sB+Bnz579o+JZukxjXqayYNPJ5YdTJtdlmqe6TGMml8ujTMa37E6oLZlcMs50yReZYAtZFQlXm7DXu7qXTK+kKgNWyGKB89LiBoa4Eolho0WMHDSL+bqslGC8SJgSdyBEwkvBlimwTBNRlGm5CXqZKG7KVcByEMjQxvgUsmGWscUGJijBE1gkYCuuV/Twy3w6YYmIJY5b/rFUyVG84mnRs0uhGqoCVapSw3qsXAkrKENBYQV2o+R9uXoB04obwZJKkTIxLwp8SDUrBFilp0Hkosw2jMexWJciCdlMlGpjLCMS+LJUMqcVMq5LNhy9hVXiSmmpAhwu2JKnGYszqWF2b1gwUSSZ0Bqm0uq43j9lpQoOVBw+P6x4BZwUrJMK/QOYm62VvFEwh91UXPGiFIJtRAleGWpd5UKb9WUMLNDIeqNLkTNdrdcZsGC54KjWssraPiADgqtLoCg5GI73yA1SroUCM94Jdq/SUijNKm3MWEtq7DiRaDqCSq3yvVS3QrGVlLc66C2UxDcQLNNMKrBFli04YKVcwaqNdRebNdcaJE1BtxuFosUrEd/qsPfs2bMemTiW8O2hzNIFS/M1ALEeyXnBb8BXRIVKxJllZsiaoZ4dWMawaP2C0AKezWvO4/pZNjPQRvUzYrRnFgtXoMANj8z+EUnEqyQtI13wNWyVMro7qWX4xZhtrBTa6Nfh79FsPJrOzqOzD1fj+aPccBMIFd29rHl5PQa/95ZqiEQzogmawTNexrCzRtYnkU5vCo5bEp5p9+DD6PX15G3Q83u9HpmHRQRtb/yAUIc95J/SSugaoPm5saMH4v4hisGVqoRv584Bur8iYmNtZvESILgu9Sn6lA3YMY1aULcHzdaMEFJRHUPaFDl/iCzVSmZJlMP3ZSY5UYSGJq7yKiPQPkl6Dyjs/FDv8lPY3zKDD694pkVjoA6bv3954nUMW9MBeOccghsGlhexzPO0fJGk8KYSQq/icck4MH4JGyctV90hGfY5MhuBOsRJAx5TiJFrrmBXgi42CEKskAXsJtynfL0WGKBYidEH4plxewIUjFsjqJzYhWwMq20gyIi7VFbaiXZM8XsTioED7hQYEjxe1d4NG+/U7jaBUZOjNxQMMF+AkjAdlEbLgyg8ydICEgJEBDDHLQV6HdYmo7+JWLIoSgvYAZGnRbYM2F8DWsooG6FYerC7lYKWNIO/BcSs9SOc3XNgnAPBcWBkhX2R8Q0OnRxb7xE2KwiFnh82ouxJsDvgN3PTJSs3a+G5EvmUW8AgCG9QHx9P2I+DthHh/eT4tCW64ik4+z3PKkFRxOu3ZuSYMhbgp4J9PAlOjj/1W3LgMsfI1lXeLHN8XMtBBG1j1CRPyYJsXxif09Qm9Ro4OMKgK8OoJXtb+R3KrcBI2BL/BYm2Q+/KjzN29Omag4k7wp0Q5SaCwTQnnnm+2X8/7+SbBqUm3FiQaoj0MYRXDD7aAVID+gFlkDCXYHJZpLHns+f7ujbz7jErMAy1bR+AVqd72KbMFi6Rj1cLYsYup6O30fw1+4/7Pjnz91gsYC/etkYF5QN2Zku+N1Py+f7iSuRQg2E5M9hqe7Sn7d48gOd2KuDteJ/1FnQ2R/Xn0+vZaAwaDWfj84i0Obuef+j7ph6byELscSFJdCbE2svTwoOgf3wSbNf2HZCWXJW1pyAALKMYcAyFUFRoR4M9H2xSkSXNyDKFlJ/tkBAuQhOePa97AbAaSeAjXMX3bZM94ePrSQ1XLFrSGCC9kskWrAXkoyTCb83sNS9XDlKh0Kwy1F7qcOkQhlg7FtLzHzEAcTdTaSayBvFklsn7SG9ywMStHlBW3XKxAJvOO4BlvO6WT43vR6+Hkwtw/nQWXc2uJ6Ph1fi80/82/qFA4Tx6M5+NLzyjJAgZ5ZAW/ToEtmhImYbks+WaTK8gJV1cXw5n7SC8LcMMa5/9ZeAOGpn8P2kAx4/AtbDufBQTVGtHvIihv/M0dHjYZiQBA6g60jRdw4ABEdolEXcQ8OgxLWRLV6xVbKZDX1Cn4TUcQG8PKEJgkCIC8Rk4JMLv3PruDxxlVtTpH4L9SFPx8ZuZDYQn9T/2a3H7n/ZVaS3m6rU/d1diS4Fv/U8Nn28pv/e0Ao5Eg8EBkeof0jsw1aXvKNqM9z99uQrn17M3k4toNH33wdFgT/qgLSAAsDlFcBTZne9IxgY7CvSc7A2Z3uZuE62gzIwhYEEj4iiEn0xcw6eQLzT+9ShE0hMF0a0OiP+BTeumNX5qdyCQaRWwLf79VnighAOyfPzUNhAM/Xtr41MSJGDGxKfsmB5rA5qv/20YOKXbtpZqmoa6bWplUxr/0nyKDUKzFpS2Ck9rPEjaHVXkc3bi71cOnWUS1TnYIjcuAu1qTjZngdUaHDQB0RR1e/xsAjO1CfZzMNC9Kvh+a7tBhxqnBwPgIwi4nsyvhmeXY0g7V7MP0fj318PruZMNQZxOtk5B1FE8d+gJXu0W0PE9lqrdBZzJR2T4DmwPtRYK212rW1UobDXxcMlBc2dN9VlV/H5YsyanltEDwDeeOQIoBQyKHc84fL+JxBn0LcAgwiHBDqCchEm6yg9OeqLaw4KA6r2gMacbp1yIuuHqEaBurbS0RZmEsrMGuA6n0ewcT4WhK6C3yfTV9PJy+tv2fXKGReXW/OaQAoJeQpyWsFRfLQBnAHpTJbY901V6HSwrD5RaX1VuNcIaYNct2oHmrBEXevyUZ01YOFQs7020gd6toyyvVjHVmvcdHp+656lsJZTAA2aeMDyTldDS41mOPU5P8OQYT4i0sAcvzeqUxmvp9/Ih5S8llukDgsDWS3Uawj3tBHGCW3ojNDYA9mw0BOu9/Pv3O62b2+4Z7m3jU9/aEO3bmq4Q0NIGBXgERG2ZPZfs7Mt2YEUsHusWv6L4aBshrNZ4deHRSv4jLe/RgOJFB92BdI8veNgcxjJfAzgjs6DXqY0VZiUeLJVvamZj98j458u2zbvZ+NUbPDt7dzkctQoGg+d/VaKIRQ2Y+vUwaOrTQzvDnoghglqT9hpze3TZLlBM0DMHloOdhVzcEZCPvgp+eLLZAh8eVxAAt0nZPdbD+uKzQAmM/0+QhAUQY7CAz35i3WJ+8dL28PRqOo0ggl6M+5+BcpTgiQ3TSaIk2tzeQCBJ0AAtaADUfUAEM50d1K1lg9LnA3bSSeGAFDh+7Dso7eh7XBQeZAnC2eT7SOlmMF6f+sDSu5ngnRIYBCC7bDLJkxc2BE+vr+ZvzscmO3hltcaLNlncCaXxjhOvCxeCLdIbv50QTMcBWpobIJvxnfxAnbvzDs13QLspeLQB74pDT3kQMzpI0h9NL8/7TjSkSEgxoQ9Ni9kA9L1uSm3KMiTDd+/Gk/N+r6uEb916ec3dK1rLs6b3g9qTgeUbPHnSwNrhJSBNAroZ8uoG8c8WHFTOfpNygzgdLjb2j6Cs93cPoYiPf7B7oc/N0cFPZKLDwP+OXdA9O+MZejvVRb/Ey2y5pH8zoO1wRHdWzcVv+Agz019hSXQPBhX1JTxdH/1gbuzrLgOMCAR4ZRk+0VHtnChfzMa/1XF4PhpO+v63D+atTuh/d+z47A==', 'backend/market_lab/hilega_verified_audit_reader_v2_2.py': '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', 'backend/market_lab/hilega_verified_audit_snapshot_v1.py': 'eNqdVW1v2zYQ/u5fwfiLyEYVmmIrBgUq4Dpu4s6VA78UK7pCoKVTxFkmNZKK4w377yNlSX6dN8wGbIm8Oz733HPHbrf7QZQ8gQTlIl6av8VGA1KcFioT2kU6A47SMs9RnFHG0TNIlrKYaiY4EmlqDdBaMg2yiuB1u90OWxVCapTGXOfNS0ZVlrNF8/qbErx5Fqp5Uprq5lnDqkhZDp3O594v0TTsPU4fxrPow9fZYBrcvHn7w6v2p7KYDPrjyV2z/25vtxPnVCn0SZSS03wgpZD4C81LqB6JX5jdTieBtM4OkqghABdUZy565aIVfYksNyo4heN20NmP9ZEQC5nsue7jdBFNDXNRLIpNEAoOxK9CrZnOWgK8GVhGqNx8NG94JRIInPX1wiGIqrZUfouhchYF8C14RzaWJv8Y/AOsVYm81FYOb/fd7dJo3P85mj6QA2stN/5JqixFXGxL502j4XQyuMdCealdqGN6Ng0uMCGe0pFNgPhnKZOUKTgslDMdzyf9QRQask3o+ag3cciJs2J/QHDxVGtxDrtdf98W17+A4JP5C3ujaDYeRwbF/eAMDgkr0yWMPwVnz1tnBtLO6DwJC1uNoM5BAk3winHcytlt3Qk5618XpApzKZ/+Qy+8H9xFd/PJMLyP+uPHr875iI3GvKrRcRWZ3LY4XgeG53r1UF3MHJpv/Msqm4c7L4N91xGIqSoT2xj+bhnvzFtgCmCJ3+w2tl2ngm/fbwsJz0yUquqvzmElZrI8aghJ10Eb1ZKfM2567qiRr28OE60pN87+wjgtjzctP2aTvD8OdKk+9aD4J7ntzvSAJ8p2PV44v3KH/BcRD8P++PPjaDC7EFZpyQpM/FhwzXgJJ7NAinVgB7mXC5oom6GXmOQSwE6p09c/OUcKhZcYCo32hq8758w61JP439kYhl96o+GdmWipFCt0UNMaPrb4mWLczAIeAzYo3YTFmiAhkd4U1Yr3BBo7Cn4vwdgYoI3YGNcnPWD8jMu3nfn3q0rytcrI9U1tso3aKC6yd55DroJm4czUu9yfw3CX8IGrOReCP5f+M0rNyUv32eCuAJj+XClMLA/Lq8CptVYB+esggl2CJKivZU9l9O2P73BVzaRcFQrbI1xlbuJoCRsV2FZxFRRUUi2kCrDjmq/vEBe4KiVEVMWMBR9prsA1dyktcx0YBRGjzkoSZgxn8JKwJ1Aan2iuJW8fsaFuC9P/nzS1vb8Nc1sXzKOFuR4Tq4P9kaFN9GZydP4GFtzBOA=='}
BASE_SOURCE_B64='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'

import ast
import base64
import zlib
from datetime import datetime,timezone
from zoneinfo import ZoneInfo
import shutil
import sqlite3
import tempfile
import uuid

ACTIVE_PIN='4d8bb0d8d38191e85d511177b1b69502179742def0c57c3969f722f19f664947'
ACTIVE_SOURCE_SHA='f8001b66bbbfc0992f1155ade3e0ede93c9b6bbd8c4b382a3274aa48e7c01201'
LAUNCHER_SHA='818fbc28b297f79b59479612141b3f7658267e3436ef564e38f3b8ab60c1040a'
SANDBOX_WRAPPER_SHA='0b353d67394c2fa982c503e2fc585fdd45229f726703d77a1ba159d4ee38606a'
UNIT_HASHES={
 TARGETS[0]:'fa10d290750a398c002204631bb8a2eb3ab702eecf811cfd0cc8a104d9ae37bd',
 TARGETS[1]:'938cf28db10687eec6098458c64ffa8b5696584efffab6b1a7acb8906e26ac3e',
}
SRC='backend/market_lab/hilega_preparation_runtime_v1/source.py'
BRIDGE='backend/market_lab/hilega_sandbox_event_bridge_v1.py'
SNAP='backend/market_lab/hilega_verified_audit_snapshot_v1.py'
IST=ZoneInfo('Asia/Kolkata')

def need(ok,message):
    if not ok:raise RuntimeError(message)

def sha(data):return hashlib.sha256(data).hexdigest()
def blob(data):return hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()
def read_regular(path):
    need(not any(p.is_symlink() for p in (path,*path.parents)) and path.is_file(),
         'REGULAR_FILE_REQUIRED: '+str(path))
    return path.read_bytes()

def payload():
    result={k:zlib.decompress(base64.b64decode(v,validate=True)) for k,v in PAYLOAD.items()}
    need(set(result)==set(FILES),'PACKAGE_FILE_SET_CHANGED')
    for name,data in result.items():
        need(blob(data)==FILES[name][1],'PINNED_PACKAGE_BLOB_MISMATCH: '+name)
        ast.parse(data)
    return result

def patch_active_source(raw,new):
    need(sha(raw)==ACTIVE_SOURCE_SHA,'ACTIVE_SOURCE_HASH_CHANGED')
    old=zlib.decompress(base64.b64decode(BASE_SOURCE_B64,validate=True))
    need(blob(old)==FILES[SRC][0],'BASE_SOURCE_BLOB_CHANGED')
    # Reconstruct the exact three differences reported by the VM and require
    # byte-for-byte equality with the real pinned source. Never overwrite
    # the registry-based policy/version admission with the older baseline.
    def once(data,a,b):
        need(data.count(a)==1,'ACTIVE_SOURCE_PATCH_CONTEXT_MISMATCH')
        return data.replace(a,b,1)
    registry=b'from market_lab.hilega_event_contract_registry_v1 import accepted,POLICY,resolve,source_timestamp\n'
    old=once(old,
        b'from market_lab.hilega_production_simulator_bridge_v1 import verified_records,accepted,POLICY,VERSION\nfrom market_lab.hilega_production_bridge_health_v1 import source_timestamp\n',
        b'from market_lab.hilega_production_simulator_bridge_v1 import verified_records\n'+registry)
    old=once(old,b'source_at=source_timestamp(records,POLICY,VERSION)',b'source_at=source_timestamp(records)')
    old=once(old,b"need(p.get('strategy_version')==VERSION,'SOURCE_POLICY_OR_VERSION_MISMATCH')",b'resolve(p)')
    need(old==raw,'ACTIVE_REGISTRY_SOURCE_RECONSTRUCTION_MISMATCH')
    need(blob(new)==FILES[SRC][1],'CANDIDATE_SOURCE_BLOB_CHANGED')
    new=once(new,
        b'from market_lab.hilega_production_simulator_bridge_v1 import accepted,POLICY,VERSION\n',
        registry)
    new=once(new,b'from market_lab.hilega_production_bridge_health_v1 import source_timestamp\n',b'')
    new=once(new,b'source_at=source_timestamp(batch.records,POLICY,VERSION)',b'source_at=source_timestamp(batch.records)')
    new=once(new,b"need(p.get('strategy_version')==VERSION,'SOURCE_POLICY_OR_VERSION_MISMATCH')",b'resolve(p)')
    ast.parse(new)
    need(b'resolve(p)' in new and registry in new,'REGISTRY_VALIDATION_NOT_PRESERVED')
    return new

def run_cmd(cmd,**kw):
    return subprocess.run(cmd,check=True,capture_output=True,text=True,**kw)

def system(*args):
    return run_cmd(['systemctl','--user',*args],timeout=90).stdout

def check_window():
    now=datetime.now(IST)
    need(now.hour*60+now.minute>=15*60+40 or now.hour*60+now.minute<8*60+45,
         'OUTSIDE_MARKET_WINDOW_REQUIRED')

def proc_env(pid):
    return dict(x.decode(errors='replace').split('=',1) for x in
                (Path('/proc')/str(pid)/'environ').read_bytes().split(b'\0') if b'=' in x)
def proc_args(pid):
    return [x.decode(errors='strict') for x in
            (Path('/proc')/str(pid)/'cmdline').read_bytes().split(b'\0') if x]
def arg_value(args,flag):
    for i,arg in enumerate(args):
        if arg==flag and i+1<len(args):return args[i+1]
        if arg.startswith(flag+'='):return arg.split('=',1)[1]
    return None

def resolve_repo_path(repo,value):
    path=(repo/value).resolve(strict=True)
    need(path.is_relative_to(repo),'PATH_OUTSIDE_REPO')
    return path

def controller_path(repo,pid,override):
    from dotenv import dotenv_values
    env=proc_env(pid);args=proc_args(pid)
    config={}
    ef=arg_value(args,'--env-file')
    if ef:config=dotenv_values(resolve_repo_path(repo,ef))
    configured=env.get('HILEGA_PRODUCTION_SIM_DB') or config.get('HILEGA_PRODUCTION_SIM_DB')
    if configured:
        path=resolve_repo_path(repo,configured)
        if override:need(path==override.resolve(strict=True),'CONTROLLER_DB_OVERRIDE_MISMATCH')
        return path
    # Exact path from verified live configuration required; never guess a DB.
    need(override is not None,'CONTROLLER_DB_NOT_EXPLICIT_IN_LIVE_CONFIG: supply verified --controller-db')
    path=override.resolve(strict=True)
    need(path.is_relative_to(repo),'CONTROLLER_DB_OUTSIDE_REPO')
    return path

def controller_state(dbpath,strict=True):
    from contextlib import closing
    with closing(sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        def get(table):
            row=db.execute('SELECT data FROM '+table+' WHERE id=1').fetchone()
            need(row is not None,'MISSING_CONTROLLER_ROW_'+table)
            return json.loads(row[0])
        control=get('control');health=get('sim_bridge_health');cursor=get('preparation_source')
        if strict:
            need(db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(OWNER_TABLE,)).fetchone() is None,
                 'EXCLUSIVE_OWNER_ENROLLED_REQUIRES_SEPARATE_REVIEW')
            need(control.get('mode')=='PAUSED','CONTROLLER_MUST_BE_PAUSED')
            for table in ('intents','sim_orders','sim_fills','preparation_plans','preparation_outbox','preparation_shadow_holds'):
                need(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]==0,
                     'CONTROLLER_NONEMPTY_'+table)
        return {'mode':control.get('mode'),'health':health,'cursor':cursor}

def sandbox_state(repo):
    # Pure ledger calculation using current workspace code. No worker run,
    # config load, HTTP call or broker transport.
    code="""import sys,json
from pathlib import Path
sys.path.insert(0,str(Path(sys.argv[1])/'backend'))
root=Path(sys.argv[1])/'data/live-observation/hilega-upstox-sandbox-v2'
def no_external(event,args):
    if event in {'socket.connect','socket.getaddrinfo','subprocess.Popen','os.system'}:raise RuntimeError('EXTERNAL_ACTIVITY_BLOCKED')
sys.addaudithook(no_external)
from market_lab.hilega_upstox_sandbox_basket_v2 import BasketStore
p=root/'basket-events.jsonl'
raw=p.read_bytes()
rows=[json.loads(x) for x in raw.splitlines() if x.strip()]
obj=BasketStore.__new__(BasketStore);obj.rows=lambda:rows
c=json.loads((root/'control.json').read_text())
print(json.dumps(dict(open_legs=len(obj.open_legs()),pending=len(obj.pending_fills()),uncertain=len(obj.uncertain()),armed=c.get('armed'),kill_switch=c.get('kill_switch'),session_date=c.get('session_date'),strategy_id=c.get('strategy_id'))))
"""
    r=run_cmd([sys.executable,'-I','-B','-c',code,str(repo)],cwd=repo,timeout=20,
              env={'PATH':os.defpath,'HOME':str(Path.home()),'PYTHONDONTWRITEBYTECODE':'1'})
    state=json.loads(r.stdout)
    need(not any(state[k] for k in ('open_legs','pending','uncertain')),'SANDBOX_OPEN_PENDING_OR_UNCERTAIN')
    return state

def validate_checkpoint(journal,old,new):
    need(old.get('path')==new.get('path')==str(journal),'CHECKPOINT_PATH_CHANGED')
    a,b=old.get('sequence'),new.get('sequence')
    need(type(a)is int and type(b)is int and 0<=a<=b,'CHECKPOINT_REGRESSED')
    wanted={a:old.get('hash'),b:new.get('hash')}
    if a==b:need(old.get('hash')==new.get('hash'),'CHECKPOINT_HASH_CHANGED')
    if 0 in wanted:need(wanted.pop(0) is None,'INVALID_ZERO_CHECKPOINT')
    with journal.open('rb') as f:
        for line in f:
            if not line.strip():continue
            obj=json.loads(line);n=obj.get('sequence')
            if n in wanted:
                need(obj.get('record_hash')==wanted.pop(n),'CHECKPOINT_HASH_MISMATCH')
                if not wanted:break
    need(not wanted,'CHECKPOINT_NOT_FOUND_IN_JOURNAL')

# Exact immutable active-release dependency closure reviewed on the VM.
GUARD='backend/market_lab/hilega_exclusive_closed_route_v1.py'
DEPENDENCIES='backend/market_lab/hilega_preparation_runtime_v1/dependencies.json'
ACTIVE_GUARD_SHA='be5455e6584bfb2082ae21a58c078888012f00390ef1a17ab776d170408ccc9b'
ACTIVE_DEPENDENCIES_SHA='edc7445f23b71d7de401f38db8331077768951e4966786b2b84b6d9d813f1e6d'
REVIEWED_SOURCE_SHA='17912f82d9014e972905985ae7afa7296c3f94fb342ab024f24104944ea05ce1'
OWNER_TABLE='preparation_candidate_exclusive_source_owner_v1'

def patch_closed_integrity(active,new_source):
    need(sha(new_source)==REVIEWED_SOURCE_SHA,'REVIEWED_REGISTRY_SOURCE_HASH_CHANGED')
    guard=read_regular(active/GUARD);deps=read_regular(active/DEPENDENCIES)
    need(sha(guard)==ACTIVE_GUARD_SHA,'ACTIVE_GUARD_HASH_CHANGED')
    need(sha(deps)==ACTIVE_DEPENDENCIES_SHA,'ACTIVE_DEPENDENCIES_HASH_CHANGED')
    old_pin=("STAGED_SOURCE_SHA256='"+ACTIVE_SOURCE_SHA+"'").encode()
    new_pin=("STAGED_SOURCE_SHA256='"+REVIEWED_SOURCE_SHA+"'").encode()
    need(guard.count(old_pin)==1,'EXACT_SOURCE_GUARD_PIN_REQUIRED')
    new_guard=guard.replace(old_pin,new_pin,1)
    ast.parse(new_guard)
    old_map=json.loads(deps)
    need(old_map.get(SRC)==ACTIVE_SOURCE_SHA and old_map.get(GUARD)==ACTIVE_GUARD_SHA,
         'EXACT_DEPENDENCY_SOURCE_AND_GUARD_PINS_REQUIRED')
    need(deps.count(ACTIVE_SOURCE_SHA.encode())==1 and deps.count(ACTIVE_GUARD_SHA.encode())==1,
         'DEPENDENCY_PIN_OCCURRENCES_CHANGED')
    new_deps=deps.replace(ACTIVE_SOURCE_SHA.encode(),REVIEWED_SOURCE_SHA.encode(),1)
    new_deps=new_deps.replace(ACTIVE_GUARD_SHA.encode(),sha(new_guard).encode(),1)
    expected=dict(old_map);expected[SRC]=REVIEWED_SOURCE_SHA;expected[GUARD]=sha(new_guard)
    need(json.loads(new_deps)==expected,'UNRELATED_DEPENDENCY_MODIFIED')
    return {GUARD:new_guard,DEPENDENCIES:new_deps}

def stage_release(active,stage,data):
    info=manifest_report(active)
    need(info.get('directory_manifest_pin_matches') and info.get('manifest_contents_match'),
         'ACTIVE_RELEASE_INTEGRITY_FAILED')
    manifest=json.loads(read_regular(active/'RELEASE-MANIFEST.json'))
    need(manifest.get('production_execution_enabled') is False and
         manifest.get('execution_factory_configured') is False,'NOT_CLOSED_RELEASE')
    target=stage/'release';target.mkdir()
    for rel,expected in manifest['files'].items():
        p=Path(rel);need(not p.is_absolute() and '..' not in p.parts,'INVALID_RELEASE_PATH')
        src=active/p;raw=read_regular(src);need(sha(raw)==expected,'ACTIVE_RELEASE_CHANGED')
        dst=target/p;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst)
    changed={SRC:patch_active_source(read_regular(active/SRC),data[SRC])}
    changed.update(patch_closed_integrity(active,changed[SRC]))
    # Block unknown recursive references instead of silently changing them.
    old_pins=tuple(x.encode() for x in (ACTIVE_SOURCE_SHA,ACTIVE_GUARD_SHA,ACTIVE_DEPENDENCIES_SHA))
    for rel in manifest['files']:
        if rel in changed or Path(rel).suffix not in ('.py','.json'):continue
        need(not any(pin in read_regular(active/rel) for pin in old_pins),
             'UNREVIEWED_RECURSIVE_INTEGRITY_REFERENCE: '+rel)
    for path,raw in data.items():
        if path not in (SRC,BRIDGE):
            if (target/path).exists():need(read_regular(target/path)==raw,'RELEASE_READER_ALREADY_DIFFERS')
            changed[path]=raw
    for rel,raw in changed.items():
        dst=target/rel;dst.parent.mkdir(parents=True,exist_ok=True)
        # copy2 preserves immutable release file modes (often 0444).
        # Replace the staged inode via its writable private parent directory;
        # never chmod or write the original live release.
        mode=(dst.stat().st_mode&0o777) if dst.exists() else 0o444
        atomic_write(dst,raw,mode)
        manifest['files'][rel]=sha(raw)
    raw=json.dumps(manifest,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()+b'\n'
    (target/'RELEASE-MANIFEST.json').write_bytes(raw)
    for rel,expected in manifest['files'].items():need(sha(read_regular(target/rel))==expected,'STAGED_MANIFEST_MISMATCH')
    pin=sha(raw);destination=stage/pin
    target.rename(destination)
    report=manifest_report(destination)
    need(report.get('directory_manifest_pin_matches') and report.get('manifest_contents_match'),
         'STAGED_CONTENT_ADDRESSED_RELEASE_INVALID')
    print('STAGED_CLOSED_ROUTE_AND_DEPENDENCY_PINS_PASS',flush=True)
    return destination,pin

def stage_smoke(repo,stage,release,data):
    # Existing pinned release's own disposable startup/restart qualification.
    env={'PATH':os.defpath,'HOME':str(stage),'TMPDIR':str(stage),'LANG':'C.UTF-8',
         'PYTHONDONTWRITEBYTECODE':'1'}
    try:
        p=run_cmd([sys.executable,'-B',str(release/'rehearse.py'),'--release',str(release),
                   '--output',str(stage/'rehearsal')],cwd=stage,env=env,timeout=90)
    except subprocess.CalledProcessError as exc:
        print('DISPOSABLE_RELEASE_REHEARSAL_ERROR:',(exc.stderr or '')[-4000:],flush=True)
        for diagnostic in sorted((stage/'rehearsal').glob('worker-*-*.txt')):
            print(diagnostic.name,diagnostic.read_text()[-4000:],flush=True)
        raise
    report=json.loads((stage/'rehearsal/RESULT.json').read_text())
    need(report.get('status')=='ACTUAL_DISPOSABLE_CLOSED_WORKER_RESTART_PASS' and
         report.get('production_execution_enabled') is False,'PINNED_REHEARSAL_FAILED')
    overlay=stage/'overlay/market_lab';overlay.mkdir(parents=True)
    for name,raw in data.items():
        if name==SRC:continue
        p=overlay/Path(name).name;p.write_bytes(raw)
    code="""import sys
from pathlib import Path
sys.path.insert(0,str(Path(sys.argv[1])/'backend'))
import market_lab
market_lab.__path__.insert(0,sys.argv[2])
def offline(event,args):
    if event in {'socket.connect','socket.getaddrinfo','subprocess.Popen','os.system'}:raise RuntimeError('OFFLINE_ACTIVITY_BLOCKED')
sys.addaudithook(offline)
from market_lab.hilega_sandbox_event_bridge_v1 import BridgeConfig,HilegaSandboxEventBridgeV1,IntentStore
root=Path(sys.argv[3]);source=root/'smoke.jsonl';source.touch()
config=BridgeConfig(True,source,root/'output.jsonl')
for _ in range(2):
    result=HilegaSandboxEventBridgeV1(config).run_once()
    assert result['written']==0 and not result['broker_called']
assert IntentStore(config.output).rows()==[]
print('STAGED_SANDBOX_EMPTY_REPLAY_PASS')
"""
    run_cmd([sys.executable,'-I','-B','-c',code,str(repo),str(overlay),str(stage)],
            cwd=stage,env=env,timeout=30)
    print('STAGED_RELEASE_REHEARSAL_AND_SANDBOX_SMOKE_PASS',flush=True)

def stage_registry_replay(active,stage,release,journal):
    # Replay only the active Source's registry boundary; no broker, evidence
    # provider, five-leg execution or E08 callbacks. This is not a multi-day
    # historical execution gate. Copy the closed journal without its lock.
    fixture=stage/'registry-journal.jsonl'
    def signature(p):
        st=p.stat();return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
    before=signature(journal)
    shutil.copyfile(journal,fixture)
    need(signature(journal)==before and fixture.stat().st_size==before[2],
         'JOURNAL_CHANGED_DURING_REGISTRY_REPLAY_COPY')
    code="""import sys,json,sqlite3,importlib.util,gc
from pathlib import Path
from datetime import datetime
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

def offline(event,args):
    if event in {'socket.connect','socket.getaddrinfo','subprocess.Popen','os.system'}:
        raise RuntimeError('OFFLINE_EXTERNAL_ACTIVITY_BLOCKED')
sys.addaudithook(offline)
release,active,fixture=map(Path,sys.argv[1:4])
sys.path[:0]=[str(release/'backend'),str(release/'runtime')]
from market_lab.hilega_preparation_runtime_v1 import source,exit_dispatch
from market_lab.hilega_verified_audit_reader_v2_2 import VerifiedAuditReaderV22
name=source.__package__+'._prior_registry_source'
spec=importlib.util.spec_from_file_location(name,active/'backend/market_lab/hilega_preparation_runtime_v1/source.py')
old=importlib.util.module_from_spec(spec);sys.modules[name]=old;spec.loader.exec_module(old)

reader=VerifiedAuditReaderV22()
batch=reader.scan(fixture);rows=batch.records
full=source.source_timestamp(rows)
folded=None
for start in range(0,len(rows),4096):
    ts=source.source_timestamp(rows[start:start+4096])
    if ts is not None and (folded is None or source.aware(ts)>source.aware(folded)):
        folded=ts
    assert folded==source.source_timestamp(rows[:start+4096]),'REGISTRY_PREFIX_TIMESTAMP_PARITY_FAILED'
assert folded==full and source.source_timestamp(()) is None,'REGISTRY_TIMESTAMP_FOLD_FAILED'

# Choose the latest date actually present for this active registry policy.
dates=[]
for row in rows:
    p=row.get('payload') or {};at=p.get('decision_timestamp') or p.get('cutoff_timestamp')
    if p.get('policy_id')==source.POLICY and at:
        dates.append(source.aware(at))
assert dates,'NO_ACTIVE_REGISTRY_POLICY_ROWS'
at=max(dates)
print('ACTIVE_REGISTRY_REPLAY_DATE:',source.day(at),flush=True)

class Store:
    def __init__(self):
        self.conn=sqlite3.connect(':memory:')
        self.conn.execute('CREATE TABLE preparation_source(id INTEGER PRIMARY KEY,data TEXT NOT NULL)')
    @contextmanager
    def db(self):
        with self.conn:yield self.conn
    @contextmanager
    def lock(self):yield
    def cursor(self):
        return json.loads(self.conn.execute('SELECT data FROM preparation_source WHERE id=1').fetchone()[0])

def replay(mod):
    store=Store();events=[]
    worker=mod.Source.__new__(mod.Source)
    worker.s=SimpleNamespace(store=store,now=lambda:at)
    worker._audit_reader=VerifiedAuditReaderV22();worker._verified_source_at=None
    def record(es,cursor):
        events.append(es)
        with store.db() as db:worker._cursor(db,cursor)
    worker._entry=lambda event,cursor:record([event],cursor)
    with store.db() as db:worker._cursor(db,dict(path=str(fixture.resolve()),sequence=0,hash=None))
    with patch.object(exit_dispatch,'dispatch_closed',
                      side_effect=lambda obj,es,cursor,**kw:record(es,cursor)):
        result=worker._run_source_once(fixture)
        first=list(events)
        assert worker._run_source_once(fixture)==result and events==first,'UNCHANGED_REPLAY_DUPLICATED_EVENTS'
    return result,store.cursor(),first

# Provide the prior consumer the already verified private rows; the new
# consumer independently verifies the original immutable snapshot itself.
old.verified_records=lambda path:rows
expected=replay(old)
reader.discard(batch);del batch;del rows;gc.collect()
observed=replay(source)
assert expected==observed,'ACTIVE_REGISTRY_SOURCE_BOUNDARY_PARITY_FAILED'
assert observed[0]['source_at']==full,'ACTIVE_REGISTRY_FINAL_TIMESTAMP_MISMATCH'
assert observed[2],'ACTIVE_REGISTRY_SOURCE_REPLAY_ZERO_EVENTS'
print('ACTIVE_REGISTRY_TIMESTAMP_AND_BOUNDARY_PARITY_PASS',len(observed[2]),'events',sum(map(len,observed[2])),flush=True)
"""
    env={'PATH':os.defpath,'HOME':str(stage),'TMPDIR':str(stage),'LANG':'C.UTF-8',
         'PYTHONDONTWRITEBYTECODE':'1'}
    try:
        run=run_cmd([sys.executable,'-I','-B','-c',code,str(release),str(active),str(fixture)],
                    cwd=stage,env=env,timeout=180)
    except subprocess.CalledProcessError as exc:
        print('DISPOSABLE_REGISTRY_REPLAY_OUTPUT:',(exc.stdout or '')[-2500:],flush=True)
        print('DISPOSABLE_REGISTRY_REPLAY_ERROR:',(exc.stderr or '')[-4000:],flush=True)
        raise
    print(run.stdout,flush=True)

def unit_pins(repo):
    units={u:inspect_unit(u,repo) for u in TARGETS}
    for u,x in units.items():
        need(x['ActiveState']=='active' and int(x['MainPID'])>0,'TARGET_NOT_RUNNING: '+u)
        need(x['unit_files'].get(x['FragmentPath'],{}).get('sha256')==UNIT_HASHES[u],
             'UNIT_FRAGMENT_CHANGED: '+u)
        drops=[v.get('sha256') for p,v in x['unit_files'].items() if p!=x['FragmentPath']]
        need(drops==(['39f24ca8cd47f4d5af6353b8d1f9e33b9145081910bff5bc3f74978f2a9f374b'] if u==TARGETS[0] else []),'UNIT_DROPINS_CHANGED: '+u)
    source=units[TARGETS[0]];sandbox=units[TARGETS[1]]
    launch=repo/'scripts/hilega_production_simulator_bridge.py'
    wrapper=repo/'hilega-sandbox-autostart-v1/worker.py'
    need(sha(read_regular(launch))==LAUNCHER_SHA,'SOURCE_LAUNCHER_CHANGED')
    need(sha(read_regular(wrapper))==SANDBOX_WRAPPER_SHA,'SANDBOX_WRAPPER_CHANGED')
    need(any(str(launch) in p.get('python_scripts',[]) for p in source['processes']),
         'ACTIVE_SOURCE_LAUNCHER_NOT_CONFIRMED')
    need(any('market_lab.hilega_upstox_sandbox_basket_v2' in p.get('python_modules',[]) for p in sandbox['processes']),
         'ACTIVE_SANDBOX_MODULE_NOT_CONFIRMED')
    active=repo/'data/runtime/hilega-closed-releases'/ACTIVE_PIN
    need(str(active).encode() in read_regular(launch),'ACTIVE_RELEASE_REFERENCE_CHANGED')
    # The actual sandbox imports must resolve from the intended workspace.
    sandbox_pid=int(sandbox['MainPID']);env=proc_env(sandbox_pid)
    pythonpath=[(repo/x).resolve() for x in env.get('PYTHONPATH','').split(os.pathsep) if x]
    need(repo/'backend' in pythonpath and all(p==repo/'backend' or not (p/'market_lab').exists()
         for p in pythonpath[:pythonpath.index(repo/'backend')]),'SANDBOX_IMPORT_PATH_NOT_CONFIRMED')
    return units,active,launch

def workspace_check(repo,data):
    for rel,raw in data.items():
        p=repo/rel
        if rel in (SRC,BRIDGE,SNAP):
            need(blob(read_regular(p))==FILES[rel][0],'WORKSPACE_BASELINE_CHANGED: '+rel)
        elif p.exists() or p.is_symlink():
            need(read_regular(p)==raw,'WORKSPACE_READER_ALREADY_DIFFERS: '+rel)

def atomic_write(path,raw,mode=0o600):
    fd,name=tempfile.mkstemp(prefix='.'+path.name+'.',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            os.fchmod(f.fileno(),mode);f.write(raw);f.flush();os.fsync(f.fileno())
        os.replace(name,path)
        d=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(d)
        finally:os.close(d)
    finally:
        if os.path.exists(name):os.unlink(name)

def protected_ids():
    return {u:(show(u).get('MainPID'),show(u).get('ExecMainStartTimestamp')) for u in PROTECTED}

def check_stop_scope():
    for u in TARGETS:
        s=system('show',u,'--property=ConsistsOf,BoundBy,PropagatesStopTo,RequiredBy','--no-pager')
        for line in s.splitlines():
            if '=' in line:
                dependencies=set(line.split('=',1)[1].split())
                need(not dependencies-set(TARGETS),'UNREVIEWED_STOP_PROPAGATION: '+u)

def postcheck(db,journal,before,protected,started,old_units):
    deadline=time.monotonic()+120
    last=None
    while time.monotonic()<deadline:
        try:
            now={u:show(u) for u in TARGETS}
            need(all(x['ActiveState']=='active' and int(x['MainPID'])>0 and
                     x['MainPID']!=old_units[u]['MainPID'] for u,x in now.items()),'TARGET_RESTART_NOT_CONFIRMED')
            cur=controller_state(db)
            h=cur['health']
            stamp=datetime.fromisoformat(h['heartbeat_at'])
            need(h.get('phase')=='RUNNING' and not h.get('problem') and
                 h.get('run_id')!=before['health'].get('run_id') and
                 int(h.get('pid',0))==int(now[TARGETS[0]]['MainPID']) and
                 0<=(datetime.now(timezone.utc)-stamp).total_seconds()<=20,
                 'NEW_SOURCE_HEARTBEAT_NOT_READY')
            # Verify a second heartbeat, not just one startup write.
            if last is not None and h['heartbeat_at']!=last:
                validate_checkpoint(journal,before['cursor'],cur['cursor'])
                need(protected_ids()==protected,'PROTECTED_SERVICE_CHANGED')
                for u in TARGETS:
                    errors=run_cmd(['journalctl','--user','-u',u,'--since=@'+str(started),
                                    '-p','err','--no-pager','--quiet','-o','cat'],timeout=10).stdout
                    need(not errors.strip(),'TARGET_JOURNAL_ERROR: '+u)
                    need(int(now[u].get('NRestarts','0'))==0,'TARGET_AUTORESTART_DETECTED')
                print('NEW_HEARTBEAT_AND_CHECKPOINT_CONTINUITY_PASS',flush=True)
                return now
            last=h['heartbeat_at']
        except (RuntimeError,ValueError,KeyError,sqlite3.Error) as exc:
            last=None
            if 'JOURNAL_ERROR' in str(exc) or 'PROTECTED_SERVICE_CHANGED' in str(exc):raise
        time.sleep(3)
    raise RuntimeError('POST_RESTART_HEARTBEAT_TIMEOUT')

def deploy(args):
    check_window()
    repo=args.repo.resolve(strict=True);data=payload()
    units,active,launcher=unit_pins(repo)
    workspace_check(repo,data);check_stop_scope()
    protected=protected_ids()
    db=controller_path(repo,int(units[TARGETS[0]]['MainPID']),args.controller_db)
    before=controller_state(db);need(int(before['health'].get('pid',0))==int(units[TARGETS[0]]['MainPID']),'CONTROLLER_DB_LIVE_PID_MISMATCH');journal=resolve_repo_path(repo,before['cursor']['path'])
    need(journal==repo/'data/live-observation/hilega-directional-v1/step-audit.jsonl','SOURCE_JOURNAL_PATH_UNEXPECTED')
    validate_checkpoint(journal,before['cursor'],before['cursor'])
    sandbox=sandbox_state(repo)
    print('SANDBOX_STATE_PRECHECK:',json.dumps(sandbox),flush=True)
    print('CONTROLLER_PAUSED_CHECKPOINT_PRECHECK_PASS',flush=True)
    print('EXCLUSIVE_OWNER_ABSENT_PASS',flush=True)
    old_baseline=baseline(units,args.sample_seconds)
    print('PRE_DEPLOY_RESOURCE_SAMPLE:',json.dumps(old_baseline),flush=True)
    with tempfile.TemporaryDirectory(prefix='hilega-v22-stage-') as tmp:
        stage=Path(tmp)
        release,pin=stage_release(active,stage,data)
        stage_smoke(repo,stage,release,data)
        stage_registry_replay(active,stage,release,journal)
        # Candidate version is immutable under new content-addressed name.
        newroot=active.parent/pin
        oldlaunch=read_regular(launcher)
        need(oldlaunch.count(ACTIVE_PIN.encode())==2,'LAUNCHER_PIN_OCCURRENCES_CHANGED')
        newlaunch=oldlaunch.replace(ACTIVE_PIN.encode(),pin.encode())
        ast.parse(newlaunch)
        if not args.apply:
            print('QUALIFICATION_ONLY_PASS: new_release_pin='+pin)
            print('LIVE_FILES_MODIFIED: false')
            return
        need(args.confirm_shadow_sandbox,'EXPLICIT_SHADOW_SANDBOX_CONFIRMATION_REQUIRED')
        # Recheck after all staging before any persistent changes.
        check_window();current,active2,launcher2=unit_pins(repo)
        need(current==units and active2==active and launcher2==launcher,'TARGET_RUNTIME_CHANGED_SINCE_START')
        workspace_check(repo,data);check_stop_scope()
        need(protected_ids()==protected,'PROTECTED_SERVICE_CHANGED')
        before=controller_state(db);need(int(before['health'].get('pid',0))==int(units[TARGETS[0]]['MainPID']),'CONTROLLER_DB_LIVE_PID_MISMATCH');sandbox_state(repo)
        validate_checkpoint(journal,before['cursor'],before['cursor'])
        backup=Path(tempfile.mkdtemp(prefix='hilega-audit-v22-backup-'+datetime.now(IST).strftime('%Y%m%d-%H%M%S')+'-',dir=Path.home()))
        os.chmod(backup,0o700)
        print('BACKUP_DIRECTORY:',backup,flush=True)
        saved={};updates={repo/rel:raw for rel,raw in data.items() if rel!=SNAP}
        updates[launcher]=newlaunch
        for i,(path,raw) in enumerate(updates.items()):
            exist=path.exists()
            old=read_regular(path) if exist else None
            mode=path.stat().st_mode&0o777 if exist else 0o644
            name=f'workspace-{i:02d}.bak'
            if exist:atomic_write(backup/name,old,0o600)
            saved[str(path)]={'exists':exist,'backup':name,'mode':mode,
                'old_sha256':sha(old) if exist else None,'new_sha256':sha(raw)}
        for rel in ('RELEASE-MANIFEST.json',SRC,GUARD,DEPENDENCIES,'CLOSED-REGISTRATION.json'):
            path=active/rel
            if path.is_file():atomic_write(backup/('active-'+Path(rel).name),read_regular(path))
        for u,x in units.items():
            for i,path in enumerate(x['unit_files']):
                atomic_write(backup/(u+f'.unit-{i}.bak'),read_regular(Path(path)))
        atomic_write(backup/'rollback-map.json',json.dumps(
            dict(old_release=str(active),new_release=str(newroot),files=saved,targets=list(TARGETS),
                 old_units={u:x['unit_files'] for u,x in units.items()},protected=protected,
                 checkpoint=before['cursor']),indent=2).encode())
        stopped=False;attempted_stop=False;installed=[]
        try:
            # Publish release before switching launcher. Never overwrite old release.
            if not newroot.exists():
                work=Path(tempfile.mkdtemp(prefix='.hilega-v22-',dir=active.parent))
                try:
                    shutil.copytree(release,work/'release',copy_function=shutil.copy2)
                    os.rename(work/'release',newroot)
                finally:shutil.rmtree(work)
            info=manifest_report(newroot)
            need(info.get('directory_manifest_pin_matches') and info.get('manifest_contents_match'),
                 'PUBLISHED_RELEASE_INTEGRITY_FAILED')
            need(sha(read_regular(newroot/'RELEASE-MANIFEST.json'))==pin,'PUBLISHED_RELEASE_PIN_CHANGED')
            check_window();attempted_stop=True
            system('stop',*TARGETS);stopped=True
            need(protected_ids()==protected,'PROTECTED_SERVICE_CHANGED_ON_STOP')
            need(all(show(u)['ActiveState']=='inactive' for u in TARGETS),'TARGET_STOP_NOT_CONFIRMED')
            controller_state(db)  # Recheck no exclusive owner after worker stop.
            # No force-overwrite of a file changed externally during staging/stop.
            for path,raw in updates.items():
                rec=saved[str(path)]
                need((path.exists()==rec['exists']) and
                    (not rec['exists'] or sha(read_regular(path))==rec['old_sha256']),
                    'FILE_CHANGED_BEFORE_INSTALL: '+str(path))
                installed.append(path)
                atomic_write(path,raw,rec['mode'])
                need(sha(read_regular(path))==rec['new_sha256'],'INSTALLED_HASH_MISMATCH')
            started=int(time.time())
            system('start',*TARGETS)
            postcheck(db,journal,before,protected,started,units)
            after=sandbox_state(repo)
            print('SANDBOX_STATE_AFTER:',json.dumps(after),flush=True)
            new_units={u:inspect_unit(u,repo) for u in TARGETS}
            new_baseline=baseline(new_units,args.sample_seconds)
            print('POST_DEPLOY_RESOURCE_SAMPLE:',json.dumps(new_baseline),flush=True)
            print('TEMP_WRITE_NOTE: process IO and temp FD counts are proxies, not temp bytes',flush=True)
            old_cpu=sum(x.get('cpu_pct',0) for x in old_baseline if x['unit']==TARGETS[0])
            new_cpu=sum(x.get('cpu_pct',0) for x in new_baseline if x['unit']==TARGETS[0])
            print('SOURCE_CPU_DROP_OBSERVED:',new_cpu<old_cpu,flush=True)
            need(protected_ids()==protected,'PROTECTED_SERVICE_CHANGED')
            atomic_write(backup/'DEPLOYMENT_PASS.json',json.dumps(
                dict(candidate=CANDIDATE,release=str(newroot),old_cpu=old_baseline,new_cpu=new_baseline),
                indent=2).encode())
            print('DEPLOYMENT_PASS',flush=True)
        except BaseException:
            print('DEPLOYMENT_FAILED_ROLLBACK_ATTEMPT',flush=True)
            if attempted_stop:
                # Even if stop partially failed, stop only targets before restoring.
                system('stop',*TARGETS)
                for path in reversed(installed):
                    rec=saved[str(path)]
                    if path.exists():
                        actual=sha(read_regular(path))
                        need(actual in (rec['new_sha256'],rec['old_sha256']),
                             'ROLLBACK_CONFLICT_EXTERNAL_MODIFICATION: '+str(path))
                    if rec['exists']:
                        raw=read_regular(backup/rec['backup'])
                        need(sha(raw)==rec['old_sha256'],'BACKUP_HASH_MISMATCH')
                        atomic_write(path,raw,rec['mode'])
                    elif path.exists():path.unlink()
                rollback_started=int(time.time())
                system('start',*TARGETS)
                postcheck(db,journal,before,protected,rollback_started,units)
                print('ROLLBACK_CODE_HEARTBEAT_AND_CHECKPOINT_PASS',flush=True)
            raise

def entry():
    if '--apply' not in sys.argv and '--qualify' not in sys.argv:
        main();return
    parser=argparse.ArgumentParser(description='Closed-market Shadow/Sandbox V2.2 deployment')
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--qualify',action='store_true')
    parser.add_argument('--confirm-shadow-sandbox',action='store_true')
    parser.add_argument('--repo',type=Path,default=Path.home()/'RB-ITOS-AI')
    parser.add_argument('--controller-db',type=Path)
    parser.add_argument('--sample-seconds',type=int,default=10,choices=range(1,61))
    args=parser.parse_args()
    need(args.apply!=args.qualify,'CHOOSE_ONE_MODE')
    deploy(args)

if __name__=='__main__':
    entry()
