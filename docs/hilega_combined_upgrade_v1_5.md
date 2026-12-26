# HILEGA combined 1.5.0 candidate — qualification only

- Entry decisions and modeled next-minute-open fills: 09:30 inclusive, 14:00 exclusive IST.
- Both routes, both directions; original completed-candle setups may lead to a confirmation within the window. After cutoff, keep evaluating exits, including an opposite-qualified closure without a new reverse entry. Mandatory 15:30 exact 15:29 close remains.
- Combined old route: on its completed signal AND confirmation candle require signed EMA3(RSI9) minus WMA21(RSI9) >= 2 and signed WMA21 minus prior WMA21 >= 1.5. This replaces the old CE-only gap/full-WMA gate in the combined path; standalone frozen old policy remains unchanged. All other old confirmation, zone and exit criteria retained.
- v1.5 replay data goes under replay/<VERSION>/<date>/; old v1.4 files and old latest pointers remain intact. The previous-combined-session endpoint defaults to frozen 1.4; explicit version=1.3.0 retains prior selection. No old ledger may be reinterpreted as v1.5. Verified historical E08 replay remains a recorded-rule replay; it is not the v1.5 OHLC simulation.
- Qualification: compare 20/20, 15/15 and 20/12 independently for both O-H-L-C and O-L-H-C. Each profile recomputes entries and owner state. Native boundary takes priority, trailing follows the simulated intraminute path, gaps fill at open; no invented tick times, costs, option premium or execution outcomes. Report spot points x 65 (modeled INR), wins including breakevens in denominator, gross profit / gross loss, and both intrabar marked and closed-trade drawdown. A null profit factor means no losing trades. Complete 38 reviewed sessions including the special 8 Nov session (no allowed entries) plus exactly 20 verified warmup sessions per day; missing input blocks. No network or broker requests.
- The profile-enabled adapter in upgrade_v15_stage is a candidate ONLY; do not overwrite primary_stage, the active report, or an existing archived session. Existing E08 continuity V2 rollout on 28 Dec remains untouched. Do not select a trailing profile until real qualification results are reviewed.

## Activation prerequisites (not an installer)

1. Full isolated regression and real 38-session results, including path sensitivity; review any legacy tests that assumed pre-09:30 entries or post-14:00 reversals. Do not weaken existing safety assertions.
2. Monday morning E08 V2 rollover verification, then finalized Monday session; flat owner and no pending/uncertain state.
3. Inspect active runtime release and exact registry/version allowlists, register 1.5.0 while preserving old versions, stage and re-pin the new policy adapter and the existing continuity V2 validated graph. Verify consumer, archived replay and old/new identity parity; use backup/rollback and explicit approval. No automatic activation.
4. Preserve everything from v1.4 and continuity V2 until a separately qualified release cutover. Never change archived evidence.

The repository snapshot and fixture tests alone do not qualify real sessions or the VM runtime. Do not treat the OHLC path reconstruction as verified tick-tape continuity.
