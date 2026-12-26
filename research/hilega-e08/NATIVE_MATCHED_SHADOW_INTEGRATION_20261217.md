# E08 native matched-entry Live Shadow integration (review only)

**Branch:** `feature/hilega-e08-native-exit-review` (base `f08d385`).
**Status:** locally implemented and E08 regression tested; default OFF; not
deployed or activated. This release takes the conservative, matched-entry
approach because the current native decision journal is also an execution input.

## Scope and behavior

- The existing native strategy, route-owned exits, entry rules, option-shadow
  lifecycle, sandbox/production execution, contract selection, order transport
  and native step-audit journal are untouched. The existing E08 advisory mode
  retains its separate switch and data.
- The read-only policy publisher consumes its already-verified native decisions,
  binds the exact native trade ID / CE or PE and observes actual NIFTY index
  exchange trade timestamps. It records a separate modeled position, not a
  new broker or native strategy position.
- First fresh spot after receipt of a freshly published native entry becomes the
  E08 reference (up to 15s). Fresh publication and spot/receipt/processing clocks
  are required; the candle boundary itself is not a substitute. CE arms at
  reference +40, trails the high by 20; PE arms at reference -40, trails the
  low by 20. Trigger spot is a modeled close, not an executable option fill.
- The accepted native 3m boundary must still be current at trigger time. If a
  boundary is due but not processed, block that position rather than assume
  E08 won. Normal native exits, manual reset and 15:30 cutoff retire the
  matching baseline. A late manual exit preceding the modeled E08 close
  invalidates that modeled outcome while retaining its original evidence.
- Position state and hashed intrabar evidence are committed together in a
  separate SQLite ledger:
  `data/live-observation/hilega-e08-native-shadow-v1/ledger.sqlite3`.
  No entry/exit event is appended to the shared native or execution journal.
  One modeled close per position; the original native owner stays open until its
  original exit. Existing manual exits without a price are not fabricated fills.
- A restart, stream interruption, dropped feed, missed reference or >5s tick
  gap blocks E08 for the affected position. Subsequent native entries can arm
  normally. No historical backlog or recovered extrema are retroactively armed.
- Status: GET `/api/live-shadow/hilega-rsi-two-route/e08/native-shadow/status`.
  The Live Shadow E08 panel displays its own ledger, exit reasons and baseline
  outcomes. Historical replay routes are unchanged. The modeled NIFTY points
  are relative to native modeled entry, while trailing distance is relative
  to the fresh spot reference.

**Important limitation:** this is a matched-native-entry shadow overlay, not a
fully independent stateful strategy. Closing a shadow position does not permit
an additional entry while the original native owner remains open. Full independent
entry recomputation requires a separate native model instance, an isolated
source/decision contract and restart replay, and parity qualification. Do not
change the shared coordinator's owner or reuse a broker-facing candle-exit event
to obtain that behavior. No option P&L, actual fill or actual order is implied.

## Configuration and rollback

The exact marker `config/hilega-e08-native-shadow.enabled` is read by the
publisher at startup; absent or incorrect contents means OFF. The checked-in
`.enabled.example` is not an active switch. Keep it OFF until VM regression
tests, frontend build, live read-only spot/source validation, and maintenance
window approval are all complete. The older E08 advisory flag is unrelated.

After approval, deploy the reviewed code to the relevant branch, build the UI,
verify live strategy publication timestamps/spot stream and that no owner is
open, then copy the example to the exact marker and restart only the identified
read-only publisher in a maintenance window. Restart the API only if needed
for the new read endpoint (ensure existing service ownership first). Do not
restart or reconfigure execution, sandbox, native strategy or broker services.
Check the status endpoint and publisher health, native audit continuity and
existing execution-intent journal. A marker alone cannot certify that the
publisher is running. Rollback by removing the marker and restarting the
publisher in a maintenance window; preserve the separate ledger and all native
and broker journals. Never overwrite offsets, delete audit logs or reset actual
positions.

## Local verification

```bash
PYTHONPATH=backend python -m unittest discover -s research/hilega-e08/tests -v
```

56 tests passed (35 pre-existing E08 + 21 new tests). Includes CE/PE, delayed
native publication, stale feed, disconnect, boundary priority, same-boundary
exit/reversal, manual reset, 15:30 cutoff, restart, duplicate records, hash
integrity, atomic transaction rollback, read-only API and byte-identical
original native audit after a modeled E08 close.

The broader legacy alignment/sandbox test module cannot load here because
`filelock` is missing; `pytest` and frontend dependencies are also absent.
Run full relevant tests/build on the VM before enabling. Synthetic tests do not
establish live fill reliability, feed coverage, execution or backtest results.
The publisher does synchronous SQLite journal writes; verify live queue
latency/drop metrics and baseline observation parity during qualification.
