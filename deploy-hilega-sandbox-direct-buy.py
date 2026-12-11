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


def install(repo, patch, base):
    original = (repo / SOURCE).read_bytes()
    live_index = (repo / INDEX).read_bytes()
    if fetch(base, '/') != live_index:
        raise SystemExit('The API is serving a different frontend directory')
    if not (repo / 'frontend/node_modules').is_dir():
        raise SystemExit('Existing frontend dependencies are required')
    with tempfile.TemporaryDirectory(prefix='hilega-sandbox-buy-build-') as tmp:
        stage = Path(tmp)
        shutil.copytree(repo / 'frontend', stage / 'frontend', ignore=shutil.ignore_patterns(
            'node_modules', 'dist', '.env*', '*.log'))
        (stage / 'frontend/node_modules').symlink_to(repo / 'frontend/node_modules', target_is_directory=True)
        patch_paths = subprocess.check_output(['git', 'apply', '--numstat', str(patch)], cwd=stage, text=True)
        if [line.split('\t')[-1] for line in patch_paths.splitlines()] != [str(SOURCE)]:
            raise SystemExit('Unexpected patch paths')
        subprocess.run(['git', 'apply', '--check', str(patch)], cwd=stage, check=True)
        subprocess.run(['git', 'apply', str(patch)], cwd=stage, check=True)
        subprocess.run(['npm', 'run', 'build'], cwd=stage / 'frontend', check=True, timeout=300)
        dist = stage / 'frontend/dist'
        updates = {SOURCE: (stage / SOURCE).read_bytes()}
        updates.update({p.relative_to(stage): p.read_bytes() for p in dist.rglob('*') if p.is_file()})
    markers = (b'Selected Sandbox contract unavailable', b'Sandbox Buy')
    scripts = [path for path, content in updates.items()
               if path.suffix == '.js' and all(marker in content for marker in markers)]
    if INDEX not in updates or not scripts:
        raise SystemExit('Built Sandbox Buy update could not be verified')
    if (repo / SOURCE).read_bytes() != original or (repo / INDEX).read_bytes() != live_index:
        raise SystemExit('Frontend changed during staging')
    backup = repo / 'data/recovery' / (
        'hilega-sandbox-direct-buy-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'))
    backup.mkdir(parents=True)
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
                  served_chunks=[str(p) for p in scripts])
    put(backup / 'receipt.json', json.dumps(result, indent=2).encode())
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('patch', type=Path)
    parser.add_argument('--api-url', default='http://127.0.0.1:8123')
    args = parser.parse_args()
    repo = Path.cwd()
    recovery = repo / 'data/recovery'
    recovery.mkdir(parents=True, exist_ok=True)
    with (recovery / 'hilega-sandbox-direct-buy.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        install(repo, args.patch.resolve(), args.api_url)
