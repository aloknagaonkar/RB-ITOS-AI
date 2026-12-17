# Hilega audit/heartbeat optimization — review only

Base: `56438e223590eb4a468b9c290a0af62d8978194a`.
This branch is independent of E08 and has no automatic deployment or activation.

## Observed on the VM (2026-12-17 IST)

- Complete audit: 278 MiB (reported by `ls -lh`).
- Worker heartbeat intervals: 21.688, 20.604, 19.949 s; maximum sampled age
  20.798 s, beyond the unchanged 15 s threshold.
- The original safety checker took 15.325 s. It also read its heartbeat
  before the long chain verification, making the reported age stale.
- Controller PAUSED / PREPARATION_ONLY, all activity/reservation counts zero,
  source cursor caught up; source worker PID 83087 renewed its session on
  Dec 17. Source freshness after market close is separately unavailable.

The timing is consistent with verifying the entire long journal on each poll
plus the five-second poll sleep. The actual installed sealed worker must be
reviewed before changing it.

## Design and scope

* The original uncached verifier remains the default. Its canonical hash,
  record-size and journal-size bounds are unchanged.
* A single explicitly scoped source-worker cache hashes the exact raw old
  prefix every poll under the cooperating shared file lock. Prefix size,
  SHA-256 digest and device/inode identity are verified; truncation,
  replacement, historical rewrites (even fully rehashed records), malformed
  suffixes and incomplete records fail closed.
* Only newly appended bytes are copied to the temporary snapshot and
  canonically verified against the prior record hash and sequence. The cold
  read verifies the whole chain. The cache commits only after the complete
  snapshot succeeds. A failed cache is unusable for the remaining scope.
* The cache stores private immutable serialized batches of validated JSON
  (pickle generated in-process from built-in JSON types only, never read from
  a file or from the network). Each caller receives an ordinary new list of
  new dicts/lists. There is no mutable record alias, external pickle, disk
  checkpoint, or reliance on mtime alone. During synchronous reconstruction of
  the acyclic JSON graph, cyclic-GC collection is briefly disabled and the
  original GC state is restored in a finally block, including on errors.
  Cache storage is bounded at 1 GiB;
  exceeding it fails closed. This makes an explicit memory tradeoff.
* The context is single-process/single-thread, bound to a single source
  pathname; the existing validator is used for other paths/bounds and all
  other callers. The cache is discarded on worker exit/restart. The lock is
  released before suffix parsing.
* The paused-controller checker verifies the audit first and samples
  process identities/controller/cursor/heartbeat afterwards. Actual stale
  heartbeats, non-PAUSED state, nonzero activity and prefix mismatch still
  block. The 15-second limit and 390-second source freshness limit are not
  changed.
* No changes to `Source`, its exclusive ownership guard or pinned source
  fingerprint, admitted events, strategy rules, broker/transport code, E08
  release, journal contents, offsets, controller commands or leases.
* Existing session rollover rules are deliberately untouched. A worker
  claimed on a prior trading date still fails SESSION_MISMATCH. A new lease
  requires the existing controlled startup/approval path; there is no
  automatic Resume. Cold verification remains expensive, so startup must
  remain paused and monitored until repeated timely heartbeats are observed.

## Test and benchmark (isolated machine / detached worktree)

```bash
PYTHONPATH=backend python -m unittest discover -s research/hilega-audit-heartbeat/tests -v
PYTHONPATH=backend python -u research/hilega-audit-heartbeat/benchmark_verified_snapshot.py --synthetic-mib 278
```

For the actual journal, after market close, run the following **from the
qualification worktree** using the existing VM interpreter. Read only; it
does not start workers, write journals, access the controller DB, or call
Upstox. It refuses a source that changes during qualification and prints
ordered record hash digests, not payloads. Allow sufficient RAM and CPU and
do not run concurrent expensive tests.

```bash
REPO="$HOME/RB-ITOS-AI"
export PYTHONPATH="$PWD/backend:$PWD"
nice -n 10 "$REPO/.venv/bin/python" -u \
  research/hilega-audit-heartbeat/benchmark_verified_snapshot.py \
  --journal "$REPO/data/live-observation/hilega-directional-v1/step-audit.jsonl" \
  --warm-runs 3
```

The benchmark includes full reference, cold cache, repeated warm cache and
(on synthetic input only) appended-record vs full-reference parity. The
warm verifier should finish in under five seconds. A verifier-only benchmark
is not an end-to-end worker heartbeat guarantee; count other poll/reconciliation
work, live CPU contention, and monitor peak RSS. Subsequent actual worker
qualification must demonstrate at least several minutes of intervals and
ages below 15 seconds, including append/quiet periods, with PAUSED,
PREPARATION_ONLY and zero activity. No auto-arm.

## Sealed CLOSED-worker integration (not yet activated)

VM launcher at `scripts/hilega_production_simulator_bridge.py` imports the
installed sealed release, not necessarily the root worktree verifier. The
currently recorded launcher references manifest
`1c70eb2440c3872c8d14397bf9e911fe444c3ddc9221f15db896fa176f885d14`.
That exact installed payload is not available to the review workspace.

After the real-journal benchmark, run a read-only manifest/version and AST
check **from the review worktree**:

```bash
REPO="$HOME/RB-ITOS-AI"
RELEASE="$REPO/data/runtime/hilega-closed-releases/1c70eb2440c3872c8d14397bf9e911fe444c3ddc9221f15db896fa176f885d14"
"$REPO/.venv/bin/python" research/hilega-audit-heartbeat/stage_closed_worker_review.py --release "$RELEASE"
```

The tool requires the pinned release/manifest, all listed file digests, the
original verifier fingerprint and unchanged guarded Source fingerprint. It
rejects different versions, missing modules and unexpected polling loops.
It verifies the existing poll AST remains unchanged inside a new
`with verified_snapshot_cache(a.source):` scope. With a new `--output`
directory outside the sealed release store, it emits just the two candidate
changed files plus a review report. It does not rewrite the installed sealed
release, its manifest or approved startup configuration; output is not a
release, is not executable by the approved launcher and must not be copied
over live code.

If the installed sealed release differs from the expected verifier shape,
stop and review the exact installed source. Do not patch around manifest
verification or change the exclusive source ownership fingerprint. A new
sealed-package review, full offline test qualification (including legacy
preparation/ownership/health tests), controlled approval and rollback are
required before any worker restart. Preserve the original package.
The E08 release remains separate and disabled until all safety gates pass.
