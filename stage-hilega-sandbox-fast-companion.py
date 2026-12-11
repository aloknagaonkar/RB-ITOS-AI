"""Stage backend and companion as a single reviewed change. No runtime writes."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

SOURCE = Path('backend/market_lab/hilega_production_workspace_v1.py')
UNIT = 'hilega-lifecycle-reference.service'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def checked_path(root, relative):
    path = Path(relative)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError(f'Unexpected manifest path: {relative}')
    return root / path


def repin(data, old, new):
    before = old.encode()
    if data.count(before) != 1:
        raise ValueError('Expected exactly one companion hash reference')
    return data.replace(before, new.encode(), 1)


def stage(repo, patch, out):
    pid = int(subprocess.check_output(
        ['systemctl', '--user', 'show', UNIT, '-p', 'MainPID', '--value'], text=True))
    if pid <= 0:
        raise ValueError('Active companion unavailable')
    proc = Path('/proc') / str(pid)
    cwd = (proc / 'cwd').resolve(strict=True)
    args = [os.fsdecode(arg) for arg in (proc / 'cmdline').read_bytes().split(b'\0') if arg]
    if cwd != repo or '--watch' not in args or args.count('--package') != 1:
        raise ValueError('Unrecognized companion invocation')
    package = (cwd / args[args.index('--package') + 1]).resolve(strict=True)
    launchers = [(cwd / arg).resolve() for arg in args if arg.endswith('/lifecycle_reference_service.py')]
    if len(launchers) != 1 or launchers[0].parent != package.parent:
        raise ValueError('Unrecognized companion launcher')
    launcher = launchers[0]
    manifest_path = package / 'manifest.json'
    cli = package / 'cli.py'
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    if (manifest.get('production_execution_enabled') is not False
            or manifest.get('order_actions_available') is not False):
        raise ValueError('Expected closed companion authority')
    for group, root in (('runtime', repo), ('modules', package)):
        for name, expected in manifest[group].items():
            if sha(checked_path(root, name).read_bytes()) != expected:
                raise ValueError(f'Active companion pin mismatch: {group}/{name}')
    original = (repo / SOURCE).read_bytes()
    if manifest['runtime'].get(str(SOURCE)) != sha(original):
        raise ValueError('Active workspace pin missing')
    paths = subprocess.check_output(['git', 'apply', '--numstat', str(patch)], text=True)
    if [line.split('\t')[-1] for line in paths.splitlines()] != [str(SOURCE)]:
        raise ValueError('Unexpected backend patch paths')
    out.mkdir(parents=True)
    candidate = out / SOURCE
    candidate.parent.mkdir(parents=True)
    candidate.write_bytes(original)
    subprocess.run(['git', 'apply', '--check', str(patch)], cwd=out, check=True)
    subprocess.run(['git', 'apply', str(patch)], cwd=out, check=True)
    updated = candidate.read_bytes()
    compile(updated, str(SOURCE), 'exec')
    manifest['runtime'][str(SOURCE)] = sha(updated)

    cli_before = cli.read_bytes()
    launcher_before = launcher.read_bytes()
    new_manifest = (json.dumps(manifest, indent=2, sort_keys=True) + '\n').encode()
    new_cli = repin(cli_before, sha(manifest_bytes), sha(new_manifest))
    new_launcher = repin(launcher_before, sha(cli_before), sha(new_cli))
    compile(new_cli, 'cli.py', 'exec')
    compile(new_launcher, launcher.name, 'exec')

    changes = {}
    for live, old, data, staged in (
        (repo / SOURCE, original, updated, SOURCE),
        (manifest_path, manifest_bytes, new_manifest, Path('companion/package/manifest.json')),
        (cli, cli_before, new_cli, Path('companion/package/cli.py')),
        (launcher, launcher_before, new_launcher, Path('companion') / launcher.name),
    ):
        if live.read_bytes() != old:
            raise ValueError(f'Live input changed during staging: {live}')
        dest = out / staged
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        changes[str(live)] = dict(before=sha(old), after=sha(data), staged=str(staged))

    receipt = dict(status='SANDBOX_FAST_BUY_AND_COMPANION_STAGED',
                   companion_manifest=str(manifest_path), files=changes)
    (out / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n')
    print(json.dumps(receipt, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('patch', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    stage(Path.cwd().resolve(), args.patch.resolve(strict=True), args.output.resolve())
