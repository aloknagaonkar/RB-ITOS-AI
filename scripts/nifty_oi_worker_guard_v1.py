#!/usr/bin/env python3
"""Optional process-lifetime guard for the existing independent Nifty OI worker.

Use as wrapper around its unchanged, reviewed ExecStart. Existing history-file
lock still serializes API/worker writes. Never starts another worker if held.
"""
import fcntl
import os
import sys
from pathlib import Path


def run(argv):
    repo = Path(__file__).resolve().parents[1]
    if (not argv or Path(argv[0]).absolute() != repo / ".venv/bin/python"
            or "-m" not in argv or argv[argv.index("-m") + 1:] !=
            ["market_lab.nifty_three_strike_oi_worker_v1"]):
        raise SystemExit("REVIEWED_NIFTY_WORKER_COMMAND_REQUIRED")
    root = repo / "data/runtime"
    if not root.is_dir() or any(p.is_symlink() for p in (root, *root.parents)):
        raise SystemExit("NIFTY_LOCK_DIRECTORY_REQUIRED")
    fd = os.open(root / "nifty-three-strike-oi-worker-v1.lock",
                 os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise SystemExit("NIFTY_WORKER_ALREADY_RUNNING") from None
    # Preserve PID, argv, environment and working directory of the reviewed
    # unit. File descriptor is held until the worker process exits.
    os.set_inheritable(fd, True)
    try:
        os.execv(argv[0], argv)
    finally:
        os.close(fd)


if __name__ == "__main__":
    run(sys.argv[1:])
