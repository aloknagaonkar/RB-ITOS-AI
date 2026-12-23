# E08 automatic lifecycle v1 — isolated qualification and rollout

## Scope / contracts

This branch is based on feature/pcr-foundation. It changes the existing observation publisher's transport lifecycle only, adding an independent E08 manager, monotonic reconnect policy, optional Nifty process lock wrapper, user systemd service and offline tests. The existing strategy, indicator, trade ledger, API and native entry/exit modules are not edited. No production VM files or units are changed by this branch.

- The manager watches IST and the existing reviewed trading calendar; starts at 09:05 and respects the existing validator's 09:14:30 cutoff (no new starts after 09:14:20).
- It reads the existing 20-session warmup cache; existing premarket warmup service remains the sole cache-fetch owner. Missing/invalid coverage blocks start. It authorizes the actual observer token without printing it or opening another WebSocket. Token refresh remains the existing operator process.
- Prior report is kept unchanged and its pointer archived by date. New reports are private, with exact previous stage hashes and a new 2,500-bar warmup. The preopen validator remains unchanged. An incomplete previous session is not relabeled complete.
- Capture marker reloads in the existing publisher every two seconds. No daily shared observer restart is required. One reconnect owner disables SDK fixed retries; failed attempts wait 1, 2, 5, then 15 seconds, with monotonic clock and generation fencing. A 15-second handshake/stale-spot watchdog (during session only for spot) triggers recovery. SDK closure is checked before creating a replacement. Actual SDK version/closure behavior must be verified on VM before activation.
- Three-minute candle recovery reuses the existing causal `Candles.ingest` over the existing shared market-evidence journal. No duplicate candle REST/WSS subscription is added. It catches up only on confirmed cumulative minute evidence; if a minute is absent, backfill stays pending. Recovered past boundaries cannot create retrospective entries (existing model guard). Missing spot ticks cannot be synthesized, and an interrupted trailing owner stays blocked under the existing rules.
- Systemd is a singleton for each named service. A process lifetime flock holds the lifecycle manager, existing publisher/collector retain their original locks, and each new capture owns one Unix socket while independent validator holds the existing ledger lock. The optional Nifty wrapper adds a worker-lifetime flock without changing calculations. Direct unwrapped manual Nifty invocations do not participate in that lock; retain systemd as sole launch authority.
- Manager reboots/restarts before open adopt existing transaction or rebuild only a provably empty same-day preopen report. A mid-session VM reboot with a nonempty existing ledger fails closed: no automatic rewrite/replay that would fork trade IDs. Operator must recover through a separately qualified same-ledger-resume process. Normal network reconnection does not restart validator or ledger.
- Calendar reviewed only for 2026; unknown year fails closed until the existing shared calendar is reviewed. Do not assume holidays/weekends from a generic weekday schedule.

## Offline qualification

Run from isolated branch tree (no production imports or broker calls):

```sh
python3 -B -m unittest discover -s tests -p test_hilega_e08_lifecycle_v1.py -v
```

Tests exercise actual reconnect publisher methods via fake SDK, lifecycle with mocked units, real filesystem flock, and existing causal candle class using cumulative evidence. They do not test real SDK socket teardown, broker auth, systemd dependencies or full historical strategy parity on the VM.

## After 15:40 IST — qualify, then approve activation

1. Preserve today's completed report, current pointer, capture marker, publisher source, existing unit definitions and PIDs. Read-only check actual publisher SHA-256 (reviewed base `16f8f8a5e12e7e3c815adf9b471f86a15867307ee6d6a320674df8b7579167a6`). If different, stop; do not overwrite a dirty checkout.
2. Fetch the exact feature commit into an isolated temporary Git directory; extract only the new files and modified publisher to a separate stage. Verify commit and pinned hashes. Run offline tests using the VM interpreter and copied, verified validator source. Rehearse fake reconnect with the installed SDK interface, including disconnect/close races and no overlapping socket; verify actual publisher unit and its restart dependency graph, stage PLAN hashes, correct user, warmup cache, and current closed observation state. Inspect the current PCR and Nifty units. No live restart during qualification.
3. After explicit apply: install the two publisher files atomically and the new script/service only, using timestamped backups and SHA-256 preconditions. Preserve all E08 report directories and all other repository files. Start the E08 lifecycle manager after close and restart only hilega-policy-observer.service to load new publisher code, once. Verify fresh observer heartbeat/observation-only state, manager status SESSION_CLOSED and no new session units. Roll back the publisher/source and unit files if restart health fails; verify old service loaded. Never restart API, PCR, Source Worker, Sandbox, E08 monitor or Nifty worker for this release.
4. Existing boot persistence was already enabled on this VM for API, PCR and Nifty. Verify, don't restart:

```sh
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
loginctl show-user "$(id -un)" -p Linger
systemctl --user is-enabled hilega-api.service hilega-worker.service nifty-three-strike-oi-worker.service
systemctl --user is-enabled hilega-policy-observer.service hilega-e08-validation-monitor.service
```

If Linger is not yes, authorized administrator can run `sudo loginctl enable-linger aloknagaonkar46`. Enable any required disabled unit with `systemctl --user enable UNIT` (not enable --now/restart). Enable the installed lifecycle unit with `systemctl --user enable hilega-e08-lifecycle-v1.service`. On the already-running VM, start only this new unit after approval.

5. Optional Nifty guard: after inspecting actual `systemctl --user cat nifty-three-strike-oi-worker.service`, preserve all existing environment/working-directory and wrap its exact reviewed Python module command via the new guard script. For the documented current argument shape, the drop-in would contain:

```ini
[Service]
ExecStart=
ExecStart=%h/RB-ITOS-AI/.venv/bin/python -I -B %h/RB-ITOS-AI/scripts/nifty_oi_worker_guard_v1.py %h/RB-ITOS-AI/.venv/bin/python -B -m market_lab.nifty_three_strike_oi_worker_v1
```

If actual ExecStart has different flags or invocation, qualify first and preserve those flags; do not apply a guessed drop-in. Install on separate approval and reload user unit metadata without restarting Nifty; it takes effect on next boot. Validate guard behavior with a disposable process before use.

## Morning success criteria (IST)

- Boot before 09:05 and refresh the usual Upstox token. Existing premarket warmup runs; 2,500 complete three-minute bars ending previous session.
- 09:05–09:14:20 manager stages and opens capture on existing observer, validates a fresh connected sender and starts independent preopen validator. `data/runtime/hilega-e08-lifecycle-v1/STATUS.json` reports PREOPEN_READY (then SESSION_MONITORING with WAITING_FOR_SESSION).
- At 09:15 onward, actual spot ticks required; no preopen quote is fabricated.
- At 09:18 and 09:21 compare expected completed boundaries with actual; `candle_backfill_pending` should return to zero once causal inputs arrive. Check source/spot gap flags and worker PIDs.
- After a simulated or actual disconnect, existing E08 disconnect blocks remain; reconnect must not produce a duplicate session or a renewed historical trailing reference. A real close/reconnect exercise is an additional VM gate—not performed in offline tests.

## Explicitly approved intraday Shadow/Sandbox adoption

No time restriction applies to the installer `scripts/deploy_hilega_e08_lifecycle_v1.py`.
Use `--qualify` or `--apply` from an isolated pinned stage while cwd is the live repo.
It requires today's existing independent capture and validator to be healthy, API
execution disabled, paused simulation-only production controller, sandbox-only
controls, exact publisher baseline and user boot persistence. Active shadow
ownership is recorded, not reset. The installer copies four reviewed runtime files
and installs the new lifecycle service. It restarts only the observation publisher
supervisor, verifies the same validator, capture, and protected service PIDs,
checks the existing SQLite ledger hash at its prior sequence, and verifies fresh
spot data. The manager adopts the existing session rather than creating a new
one. The installer enables/starts only the new manager; the optional Nifty
wrapper is installed but is not wired into or restarting the existing Nifty
unit. An observer restart can interrupt spot continuity; the resulting gap is
not repaired as verified spot ticks.

The fake-system socket path is now isolated to a disposable fixture. Production
still refuses an unknown existing socket. Tests may run while today's capture
socket exists without accessing or removing that socket.
