"""Install the staged Sandbox-only API and lifecycle companion release."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

API = 'hilega-api.service'
COMPANION = 'hilega-lifecycle-reference.service'
SOURCE = Path('backend/market_lab/hilega_production_workspace_v1.py')


def ctl(*args):
    return subprocess.check_output(['systemctl', '--user', *args], text=True, timeout=60).strip()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def replace(path, content, mode):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        staged = Path(handle.name)
        handle.write(content)
    try:
        staged.chmod(mode)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def status():
    with urlopen('http://127.0.0.1:8123/api/live-shadow/hilega-directional/status?fast=true',
                 timeout=5) as response:
        return json.load(response)['strategy_version']


def verify(version):
    for attempt in range(20):
        try:
            if ctl('is-active', API) == ctl('is-active', COMPANION) == 'active' and status() == version:
                return
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            pass
        if attempt < 19:
            time.sleep(1)
    raise RuntimeError('API/companion did not return healthy')


def install(stage, repo):
    receipt = json.loads((stage / 'receipt.json').read_text())
    if receipt['status'] != 'SANDBOX_FAST_BUY_AND_COMPANION_STAGED':
        raise ValueError('Invalid staged receipt')
    manifest = Path(receipt['companion_manifest']).resolve(strict=True)
    package = manifest.parent
    launcher = package.parent / 'lifecycle_reference_service.py'
    expected = {
        repo / SOURCE: SOURCE,
        manifest: Path('companion/package/manifest.json'),
        package / 'cli.py': Path('companion/package/cli.py'),
        launcher: Path('companion/lifecycle_reference_service.py'),
    }
    if set(receipt['files']) != {str(p) for p in expected}:
        raise ValueError('Unexpected staged release paths')
    version = status()
    if ctl('is-active', API) != 'active' or ctl('is-active', COMPANION) != 'active':
        raise ValueError('Expected active API and companion')
    pid = int(ctl('show', COMPANION, '-p', 'MainPID', '--value'))
    proc = Path('/proc') / str(pid)
    args = [os.fsdecode(v) for v in (proc / 'cmdline').read_bytes().split(b'\0') if v]
    if ((proc / 'cwd').resolve() != repo or str(launcher) not in args
            or args.count('--watch') != 1 or args.count('--package') != 1
            or (repo / args[args.index('--package') + 1]).resolve() != package):
        raise ValueError('Active companion changed since staging')
    check = list(args)
    check[check.index('--watch')] = '--check'
    python = repo / '.venv/bin/python'
    check[0] = str(python)
    files = {}
    for live, rel in expected.items():
        row = receipt['files'][str(live)]
        before, after = live.read_bytes(), (stage / rel).read_bytes()
        if row['staged'] != str(rel) or sha(before) != row['before'] or sha(after) != row['after']:
            raise ValueError(f'Source or staged hash changed: {live}')
        files[live] = before, after, live.stat().st_mode & 0o777
    backup = Path(tempfile.mkdtemp(prefix='hilega-sandbox-fast-buy-', dir=repo / 'data/recovery'))
    for live, (before, _, _) in files.items():
        dest = backup / expected[live]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(before)
    (backup / 'receipt.json').write_text(json.dumps(receipt, indent=2))
    print(f'BACKUP: {backup}', flush=True)
    changed = []
    stopped = False
    try:
        stopped = True
        ctl('stop', COMPANION, API)
        for live, (before, after, mode) in files.items():
            if live.read_bytes() != before:
                raise ValueError(f'Source changed during installation: {live}')
            replace(live, after, mode)
            changed.append(live)
        output = subprocess.check_output(check, cwd=repo, text=True, timeout=60)
        verified = json.loads(output)
        if (verified.get('status') != 'SERVICE_STARTUP_CHECK_PASS'
                or verified.get('database_opened') is not False
                or verified.get('token_loaded') is not False):
            raise ValueError('Unexpected companion startup check result')
        ctl('start', API, COMPANION)
        verify(version)
    except BaseException:
        if stopped:
            ctl('stop', COMPANION, API)
            for live in reversed(changed):
                before, _, mode = files[live]
                replace(live, before, mode)
            ctl('start', API, COMPANION)
            verify(version)
            print(f'SANDBOX_FAST_BUY_ROLLED_BACK: {backup}', flush=True)
        raise
    print(json.dumps(dict(status='SANDBOX_FAST_BUY_INSTALLED',
                          strategy_version=version, backup=str(backup)), indent=2))


if __name__ == '__main__':
    repo = Path.cwd().resolve()
    recovery = repo / 'data/recovery'
    recovery.mkdir(parents=True, exist_ok=True)
    with (recovery / 'hilega-sandbox-fast-buy.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        install(Path(sys.argv[1]).resolve(strict=True), repo)
