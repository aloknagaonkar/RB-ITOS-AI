# Hilega E08 integrated Live Shadow and Historical Replay — 2026-12-22

This is a source-only review archive of the qualified changes, not an activation
or production execution release. The deployed Live Shadow uses one primary
observation-only strategy owner with unchanged entry rules, existing route
exits and additional 20/20 NIFTY spot trailing exit for CE and PE. E08 exits are
recorded intrabar with their own timestamp and spot price; the existing exit
wins if already processed. Boundary-due events defer and recheck a fresh spot.
Neither source publication nor these tests authorizes broker execution.

## Source layout

- `primary_stage/` is the exact 33-file isolated primary stage from the
  successful immediate-v3 deployment. Its pinned dependency loader allows the
  20/20 profile without modifying the protected native producer's policy.
  `PRIMARY_STAGE_HASHES.json` identifies every byte-level stage input.
- `DEPLOYED_SOURCE_HASHES.json` identifies the verified native observation
  runtime and final frontend and historical API/helper files, including the
  Historical Replay busy-request retry and coalescing patch. The shared native
  policy remains at its installed hash; the stage-only profile gate is
  deliberately separate. No active VM pointer or marker is committed.
- `readiness_overlay/` preserves the reviewed three-minute warmup monitor
  overlay and its qualification code; this is intentionally not a replacement
  of the base runtime readiness module.
- `releases/` preserves the standalone qualification and deployment scripts
  and their SHA-256 digests, including the heartbeat repair, spot capture,
  audit UI, single strategy, historical replay and busy UI releases. They are
  historical, host/session-pinned artifacts, not a generic one-command install.
  Do not bypass their preflight guards or apply a stale script to a later session.
- The preexisting heartbeat review branch is also included; its benchmark
  fixture results are synthetic. Data, database files, actual capture tapes,
  journal rows, .env, credentials, runtime manifests, service configuration
  instances and built frontend assets are not included in this change.

## Qualification evidence and limits

The supplied VM logs reported 146/146 primary/overnight tests, 31/31 heartbeat
integrity tests, 5/5 historical tests, successful frontend builds and static HTTP
checks. Historical Dec 21 VM replay reported 125 boundaries, 5 E08 exits, and
+76.65 modeled NIFTY points. Strict raw tape continuity was false; this is
model replay evidence, not broker fills or a fully continuous tick replay.
The deployed controller remained PAUSED; production and broker execution were
disabled. First fresh live E08 exit verification for Dec 22 was pending.
Browser visual confirmation was also pending. Do not interpret historical code
qualification as proof of current market-session operation.

In this separate checkout: 146 primary tests attempted, 137 passed and 9
real AF_UNIX socket tests could not run because socket creation is prohibited
by the workspace. All 5 historical and 31 heartbeat tests passed. The frontend
was not rebuilt here; exact final source hash parity is verified against the
previous successful VM qualification packages. All changed Python files were
compiled and the changed files were scanned for common credential patterns.

## Re-run local source qualification (Linux with project dependencies)

From repo root:

```bash
PYTHONDONTWRITEBYTECODE=1 python research/hilega-e08/qualify_integrated_stage.py
PYTHONDONTWRITEBYTECODE=1 E08_HISTORY_TEST_REPO="$PWD" \
  E08_HISTORY_TEST_STAGE="$PWD/research/hilega-e08/primary_stage" \
  PYTHONPATH="$PWD/backend/market_lab:$PWD/backend:$PWD" \
  python -m unittest discover -s research/hilega-e08/historical_tests -q
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend:. python -m unittest discover \
  -s research/hilega-audit-heartbeat/tests -q
```

Build the frontend from `frontend/` with the lockfile (`npm ci; npm run build`).
The historical projection test also needs its original VM-generated projection
fixture, which is intentionally not included. The source archive does not
reconfigure any live service. The current production branch is not merged.
