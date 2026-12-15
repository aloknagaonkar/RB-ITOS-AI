# E08 integration master checklist addendum — 2026-12-15

**Status: isolated research candidate; disabled by default; NOT wired to execution, NOT deployed.**

## Architecture inspection
- Current version reported by VM: rsi-two-route-1.4.0-3m-body60-zone-followup-old-directional. Reinspect VM before integration.
- backend/market_lab/hilega_rsi_two_route_v1/owned_exit.py: normal owner uses RSI momentum, midpoint+momentum, all-three, opposite entry and 15:30; old owner has separate RSI9/EMA3/WMA21 exits. Do not replace either in A/C. An explicit independent initial stop (as distinct from discretionary exit) must be verified; no invented stop.
- engine.py/live.py/native_replay.py: candle engine/recovery and replay; not a tick-level actual fill owner. Preserve existing historical versions.
- hilega_policy_live/publisher.py: GET/stream-only observations, queues SDK messages but caches latest timestamped feed, marks every five seconds; does not guarantee every NIFTY spot tick and does not own actual positions. E08 needs per-instrument exchange timestamp and loss/drop detection; do not attach to cached dashboard marks.
- hilega_production_simulator_bridge_v1.py has ownership/exit routing; hilega_manual_buy_v1.py and hilega_production_workspace_v1.py separate actual manual lifecycle; sandbox worker separate. The authoritative position ledger and existing execution coordinator must own exit arbitration, including partial closure/reconciliation. A local SQLite intent alone is not a broker idempotency guarantee.

## Checklist
- [x] Repository architecture inspected (feature/pcr-foundation).
- [x] Independent module: 40/20 defaults; default disabled A; B/C explicit; decimal points, CE/PE; monotonic trail; fresh timestamp validation.
- [x] Durable position-scoped SQLite state; transactional single intent; explicit confirmed zero remaining quantity closure; fresh entry quote required; retained closed audit state.
- [x] Dashboard data projection: spot, favorable excursion, MAE (positive adverse magnitude), trail, protected points, option P&L peak/current/giveback, trigger/close/latency.
- [x] 15 local unit/replay tests including synthetic parity failure.
- [x] Matched-entry and frozen-candidate chronological replay harness. NOT full live-engine replay.
- [ ] Verify initial SL classification and route policy in actual deployed code; preserve independent safety SL even after activation unless deliberately specified otherwise.
- [ ] Bind to confirmed actual entry fills and exact contract/quantity; use freshest spot at or before fill; no signal price substitute.
- [ ] Wire authoritative fresh per-tick spot stream; never use cached publisher timestamp or OHLC ordering; monitor disconnect/drop/staleness; define safe degraded handling without changing mandatory exits.
- [ ] Integrate central exit arbiter for manual, emergency, initial SL, session close, legacy exits, E08; use durable idempotency key/provider reconciliation; pending/partial fills retain state; do not independently send orders from module.
- [ ] Integrate restart rehydration from authoritative ledger; prove no missed MFE on feed gaps; do not recreate state from current quote.
- [ ] Wire read-only dashboard view; preserve current option P&L basis and quote freshness.
- [ ] Obtain actual current Hilega baseline entry/exit ledger and complete spot/option observation paths, including every eligible subsequent entry candidate. Confirm fees, lot sizes, slippage, time/session coverage, exact baseline parity individually.
- [ ] Run matched-entry A/B/C and full stateful chronological engine replay with recomputation after exits (not simply fixed candidates).
- [ ] Report trade/daily P&L, PF, win rate, chronological closed-trade drawdown and mark-to-market drawdown separately; compare out-of-sample.
- [ ] Run all existing regressions and integration tests in actual repository/VM. No production deploy or restart absent explicit approval.
- [ ] Keep current 15:30 strategy cutoff and actual workspace safety window unchanged; research 15:14 not imported.
- [ ] Prior warmup checklist: persistent timer/recovery verified 15 Dec; native warmup deployment and 2027 calendar remain pending, unrelated to E08.

## Offline replay
Run from repository root:
  PYTHONPATH=backend python -m unittest discover -s research/hilega-e08/tests -v
  python research/hilega-e08/replay.py --input /path/to/normalized.json --output /new/report-dir

Input JSON: candidates[] (id, side CE/PE, contract, quantity integer, entry_at, entry_spot_at, entry_spot, option_entry_fill, roundtrip_cost_rupees, observations[]); observations chronological (at, spot, spot_at, option_bid, option_quote_at, option_exit_fill, safety[], existing[]). All timestamps aware, all quotes tied to exact contract; option_exit_fill is a documented executable replay assumption, not a live fill. safety labels INITIAL_STOP, MANUAL_EXIT, EMERGENCY_EXIT, SESSION_CLOSE; existing reasons are discretionary only. baseline_reference maps baseline candidate id to exit_at, reason, net_pnl. Default max_age_seconds=5, configurable; research sampling slower than that requires explicit evidence and policy choice. Include mandatory session close as provided by current baseline adapter; never infer from research cutoff. For cutoff fill modeled after trigger, adapter needs subsequent execution evidence, else reject as unresolved. Baseline parity gate checks entry IDs, exit timestamp, reason, net points in rupees; no real-data results reported until inputs exist. Harness uses same precomputed candidates and exit reasons, not stateful entry recomputation; no claim of full chronological strategy parity. Peak P&L marked using option bid; realized costs same all variants. Closed-trade drawdown is not mark-to-market drawdown.

Historical OI results are separate research, not a validation of E08 in the current application. Actual datasets reside on VM; no tick-level baseline inputs present in this workspace. Existing master checklist durable current file not conclusively located; this additive checklist preserves all earlier checklist items rather than overwrite an older handoff.

## Native workspace integration update — 2026-12-15
- [x] Added native model observer, publisher hook (default OFF), separate read-only API and frontend panels in Live shadow and Historical replay on research branch.
- [x] Added chronological native engine wrapper (A/C) with explicit timestamped spot observations and next fresh modeled exit; existing native route logic not rewritten. Reject missing/gapped/unordered evidence. Original replay endpoints unchanged.
- [x] 21 local unit/synthetic tests (15 previous + 6 native/continuity tests). Actual native engine VM integration and frontend build still pending. Previous 15 tests passed VM; this expanded suite has not.
- [x] User deferred historical performance testing; no backtest reported.
- [ ] Verify deployed publisher/native API/frontend source parity; current native contract on GitHub may differ from VM. Do not replace VM wholesale.
- [ ] Verify feature flag in publisher and API environment; default HILEGA_E08_SHADOW_ENABLED=0. No restart/deployment performed.
- [ ] Live shadow E08 records advisory modeled trigger only; does NOT change native owner, does NOT submit orders. Current option P&L/actual fill/exit latency remain unavailable in advisory model. Persist state and block on restart, disconnect, or observation gap rather than fabricate extrema. Native model entry is not a broker fill.
- [ ] Replay C input: data/research/hilega-e08-v1/verified-spot/YYYY-MM-DD.json with session_date, instrument NSE_INDEX|Nifty 50, basis RECORDED_SPOT_EXCHANGE_TIMESTAMP, observations [{spot,exchange_at,received_at}]; verify provenance externally. Endpoint refuses missing observations. Existing A and C are separate from previous history. Full build and baseline native replay verification before activation.
- [ ] Deploy only with approved release and out-of-session safety; no production execution changes.
