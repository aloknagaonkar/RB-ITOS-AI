"""Stage and deploy the Sandbox Buy UI to the VM's existing frontend."""
import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.request import urlopen

SOURCE = Path('frontend/src/hilegaProductionWorkspace.tsx')
INDEX = Path('frontend/dist/index.html')


def put(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        handle.write(contents)
    try:
        temp.chmod(0o644)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def fetch(base, path):
    with urlopen(base.rstrip('/') + path, timeout=15) as response:
        return response.read()


def install(repo, patch, base, reviewed_source=None, frontend_source=None):
    frontend = frontend_source.resolve() if frontend_source else repo / 'frontend'
    source = frontend / SOURCE.relative_to('frontend')
    original = source.read_bytes()
    live_index = (repo / INDEX).read_bytes()
    if fetch(base, '/') != live_index:
        raise SystemExit('The API is serving a different frontend directory')
    if frontend_source:
        snapshot = frontend / 'dist'
        snapshot_index = (snapshot / 'index.html').read_bytes()
        if snapshot_index != live_index:
            previous = sorted((repo / 'data/recovery').glob('hilega-sandbox-direct-buy-*/receipt.json'))
            compatible = any(
                (receipt.parent / 'original' / INDEX).is_file()
                and (receipt.parent / 'original' / INDEX).read_bytes() == snapshot_index
                and json.loads(receipt.read_text()).get('frontend_source') == str(frontend)
                for receipt in previous
            )
            if not compatible:
                raise SystemExit('Snapshot index differs from the API index and has no matching deployment receipt')
        if not any(fetch(base, '/assets/' + p.name) == p.read_bytes()
                   for p in (snapshot / 'assets').glob('hilegaProductionWorkspace-*.js')
                   if (repo / 'frontend/dist/assets' / p.name).is_file()):
            raise SystemExit('Snapshot workspace chunk differs from the served chunk')
    deps = frontend / 'node_modules'
    if not deps.is_dir():
        deps = repo / 'frontend/node_modules'
    if not deps.is_dir():
        raise SystemExit('Existing frontend dependencies are required')
    with tempfile.TemporaryDirectory(prefix='hilega-sandbox-buy-build-') as tmp:
        stage = Path(tmp)
        shutil.copytree(frontend, stage / 'frontend', ignore=shutil.ignore_patterns(
            'node_modules', 'dist', '.env*', '*.log'))
        (stage / 'frontend/node_modules').symlink_to(deps, target_is_directory=True)
        patch_paths = subprocess.check_output(['git', 'apply', '--numstat', str(patch)], cwd=stage, text=True)
        if [line.split('\t')[-1] for line in patch_paths.splitlines()] != [str(SOURCE)]:
            raise SystemExit('Unexpected patch paths')
        check = subprocess.run(['git', 'apply', '--check', str(patch)], cwd=stage, capture_output=True)
        if check.returncode == 0:
            subprocess.run(['git', 'apply', str(patch)], cwd=stage, check=True)
        elif reviewed_source is not None:
            ancestor = reviewed_source.read_bytes()
            put(stage / SOURCE, ancestor)
            subprocess.run(['git', 'apply', str(patch)], cwd=stage, check=True)
            ours, base_file, theirs = (stage / name for name in ('deployed.tsx', 'reviewed.tsx', 'patched.tsx'))
            put(ours, original)
            put(base_file, ancestor)
            put(theirs, (stage / SOURCE).read_bytes())
            result = subprocess.run(
                ['git', 'merge-file', '-p', str(ours), str(base_file), str(theirs)],
                capture_output=True,
            )
            if result.returncode:
                lines = result.stdout.decode(errors='replace').splitlines()
                conflict_lines = [str(i) for i, line in enumerate(lines, 1) if line.startswith('<<<<<<<')]
                raise SystemExit('SANDBOX_BUY_SOURCE_MERGE_CONFLICT at staged lines: ' +
                                 ', '.join(conflict_lines) + '. VM frontend was not changed.')
            put(stage / SOURCE, result.stdout)
            print('Merged the reviewed Sandbox Buy patch with deployed frontend source.', flush=True)
        else:
            raise SystemExit(check.stderr.decode(errors='replace'))
        subprocess.run(['npm', 'run', 'build'], cwd=stage / 'frontend', check=True, timeout=300)
        dist = stage / 'frontend/dist'
        staged_source = (stage / SOURCE).read_bytes()
        updates = {} if frontend_source else {SOURCE: staged_source}
        updates.update({p.relative_to(stage): p.read_bytes() for p in dist.rglob('*') if p.is_file()})
    markers = (b'Selected Sandbox contract unavailable', b'Preparing Sandbox order')
    scripts = [path for path, content in updates.items()
               if path.suffix == '.js' and all(marker in content for marker in markers)]
    if INDEX not in updates or not scripts:
        raise SystemExit('Built Sandbox Buy update could not be verified')
    if source.read_bytes() != original or (repo / INDEX).read_bytes() != live_index:
        raise SystemExit('Frontend changed during staging')
    backup = repo / 'data/recovery' / (
        'hilega-sandbox-direct-buy-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'))
    backup.mkdir(parents=True)
    put(backup / 'built-from' / SOURCE, staged_source)
    previous = {p: (repo / p).read_bytes() if (repo / p).exists() else None for p in updates}
    for p, content in previous.items():
        if content is not None:
            put(backup / 'original' / p, content)
    changed = []
    try:
        for p in sorted(updates, key=lambda p: p == INDEX):
            path = repo / p
            current = path.read_bytes() if path.exists() else None
            if current != previous[p]:
                raise RuntimeError(f'Frontend changed during deployment: {p}')
            put(path, updates[p])
            changed.append(p)
        if fetch(base, '/') != updates[INDEX]:
            raise RuntimeError('API did not serve the new index')
        for p in scripts:
            asset = '/' + p.relative_to('frontend/dist').as_posix()
            if fetch(base, asset) != updates[p]:
                raise RuntimeError(f'API did not serve the new bundle: {asset}')
    except BaseException:
        for p in reversed(changed):
            if previous[p] is None:
                (repo / p).unlink(missing_ok=True)
            else:
                put(repo / p, previous[p])
        raise
    result = dict(status='SANDBOX_DIRECT_BUY_INSTALLED', backup=str(backup),
                  served_chunks=[str(p) for p in scripts], frontend_source=str(frontend))
    put(backup / 'receipt.json', json.dumps(result, indent=2).encode())
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('patch', type=Path)
    parser.add_argument('--reviewed-source', type=Path)
    parser.add_argument('--frontend-source', type=Path)
    parser.add_argument('--api-url', default='http://127.0.0.1:8123')
    args = parser.parse_args()
    repo = Path.cwd()
    recovery = repo / 'data/recovery'
    recovery.mkdir(parents=True, exist_ok=True)
    with (recovery / 'hilega-sandbox-direct-buy.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        install(repo, args.patch.resolve(), args.api_url, args.reviewed_source, args.frontend_source)
