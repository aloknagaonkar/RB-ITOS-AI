# E08 native-owner exit — staged review, 17 December 2026

Base: `feature/pcr-foundation`, commit `56438e223590eb4a468b9c290a0af62d8978194a`.
The live native strategy on this branch is `rsi-two-route-1.4.0-3m-body60-zone-followup-old-directional`.
This review branch is NOT an activation or deployment package.

## Changes ready for code review

- Native `DIRECTIONAL_DECISION` entry audit now records `native_publish_started_at` from the actual clock immediately before append; the modeled three-minute decision timestamp is unchanged.
- The existing advisory publisher adds an `ENTRY_HANDOFF_TIMING` row to its existing `capture-events.jsonl`, including signal-to-publish-start, publish-start-to-publisher-receipt and publisher-routing durations, native trade ID and clock-order validity. Older audit records explicitly have unavailable publish timestamps. The publish time is an append-start measurement, not an fsync-completion measurement. No existing advisory guard is changed.
- `NativeE08` is an isolated staged in-process tracker binding a fresh **native owner** to the existing tested 40/20 calculation. It does not require the modeled signal to be 90 seconds old or less; reference is the first fresh spot after acceptance. It rejects recovered entries, marks gaps/disconnects as blocked and does not rebind the same trade ID. The first reference attempt expires after 15 seconds; every spot has a 5-second freshness/gap requirement.
- `NativeGate.accept_e08_candidate` checks owner ID/side/entry timestamp, trigger evidence, freshness, session and boundary order before closing the native model once. Default argument is disabled. Same/earlier completed-candle decisions must be processed first; if a new boundary is due but unprocessed the candidate is rejected. Uses the existing gate close and updates the model's trade history without clearing the native entry-confirmation state. Trigger spot is a MODELED fill, not an option fill. Excursion metrics cover observed spots only from the reference.
- No order transport, broker execution, option-lifecycle mutation, environment flag, service restart or existing strategy activation.

## Remaining activation blockers

1. The tick feed is in a separate publisher process. Implement bounded, sequenced native-worker delivery with exact exchange time, receipt time, position binding and gap/disconnect handling. Existing worker runs after the first 30 seconds of a minute and can block on candle/option calls; simply polling it cannot guarantee prompt intrabar handling.
2. Introduce a distinct hashed **intrabar** exit audit record, persist it and replay in chronological order during bootstrap. Current `native_inputs.consume` reconstructs from candle decisions and can resurrect a position otherwise. Journal commit/recovery and exception handling must be atomic/idempotent with owner retirement.
3. Reconcile observation and execution consumers explicitly. `hilega_policy_live/native_contract.py` and `native_routing.py` require exact completed-three-minute timestamps; do not forge candle timestamps. `hilega_sandbox_event_bridge_v1.py` and other lifecycle consumers only recognize existing candle/cutoff stages; they can retain a position if the new event is invisible. Existing option-shadow economics use exact minute-open boundaries; intrabar modeled spot must not be represented as a same-minute option fill. Implement deliberate shadow-only isolation and a future separately reviewed execution contract.
4. Integrate manual reset, cutoff, option-shadow lifecycle, dashboard and parity readers. Validate journal/restart recovery, all position and execution paths, and disabled parity before creating a configurable native activation switch. No actual broker execution is part of this release.
5. Verify deployed VM branch, fresh spot connectivity, captured handoff times, and no active position; deploy diagnostics only in an approved maintenance window. Reconcile exact recorded tick coverage and prove native shadow exit/recovery before enabling.
6. Rollback diagnostics by restoring the reviewed previous source while services are stopped in a maintenance window; preserve all existing audit and capture journals. Do not restore an old audit offset or erase trade history.

## Local validation

```bash
PYTHONPATH=backend python -m unittest discover -s research/hilega-e08/tests -v
```

35 tests passed: 23 prior tests and 12 new tests. The wider legacy integration suite could not be loaded here because `filelock` is not installed; full VM regression and live evidence remain outstanding.
