# Independent Hilega + E08 combined exit review

Status: **review implementation, not installed/activated**. Existing matched E08
shadow remains independently deployed; no installed files, broker APIs,
production controller, sandbox or shared native journal are changed by this review.

## Ownership and exits

The review instantiates the exact current `market_lab.hilega_rsi_two_route_v1.engine.Engine`
for every independent session. It does not consume accepted native entry events
as its own entries. Only the policy's qualified entries at completed causal
three-minute boundaries can open a position. Its IDs are session-scoped
`YYYY-MM-DD-E08C-NNN`, never native or broker order IDs.

The route-owned legacy exits, RSI checks, midpoint and opposite-entry handling,
same-boundary sequencing and exact 15:29 close at cutoff are unchanged. A fresh
spot reference and 40/20 trigger use the already-reviewed `NativeE08` and
`NativeGate.accept_e08_candidate` against **only the private model**. The original
entry-confirmation state is preserved after a valid intrabar E08 close, so the
next fully qualified boundary may independently enter. No immediate tick
re-entry or artificial entry is created. A due-but-unprocessed boundary,
disconnect, stale/dropped/gapped ticks or missed reference blocks E08 for that
owner; legacy model exits remain available. No actual option fill is assumed.
An explicit isolated manual reset records an unpriced end and clears pending
setup state; it is not linked to any broker or native manual control.

## Isolated review ledger

A private SQLite database named `e08-independent-review.sqlite3` records
ordered input + output in a single transaction, with a hash chain rooted in the
exact warmup and policy version. It rejects foreign databases, second writers,
clock regression, incomplete/changed candle history and future H/L/C. After a
failed transaction, the process is unusable until verified replay. Restart
replays committed inputs and verifies deterministic outputs; an open owner's
spot continuity is then blocked and no previously closed owner is resurrected.
The chain detects corruption but is not signed or tamper-proof WORM storage.

## Qualification

Run the standalone qualification launcher with the existing E08 qualification
worktree (tree `01226c8d912f17295f26ca0f79679da90806cd26`). The runner creates a
new private report directory, loads new review code there, and runs 20 tests
without changing the runtime repo. It then reads the 20 required warmup sessions
with `source=None`, takes a fixed byte prefix of the recorded underlying
market acquisition journal, verifies all its hashes, and extracts completed
causal boundaries with the next minute's OPEN only. Trailing is disabled for
this candle-only replay: no spot values are invented. Independent disabled
policy outputs are compared with a second pure Engine and with all 125
hash-verified, processed native decision records for the requested regular day.
Missing/conflicting/recovered-only decisions or manual-reset divergence cannot
be reported as exact live parity. The comparison is informational if the native
session used different activation/control state.

Local results:
- 56 existing E08 + 20 independent review tests = 76 passing.
- Synthetic, full 125-boundary recorded evidence and native audit qualification
  fixture passed (not actual VM market data).
- CE and PE same-direction re-entry after E08 exit demonstrated using the real
  Engine on synthetic price observations; the original owner remains open.
- Legacy exit, cutoff, no-fill manual reset, stale/gapped feed, boundary
  priority, restart, journal tamper and commit-failure tests passed.

## Explicit remaining live blockers

1. Prove candle and native parity against the VM's actual recorded session.
2. Build/review a bounded, nonblocking, separately sequenced spot feed tap from
   the observation publisher (no extra broker connection); qualify full-session
   coverage beyond the native owner's lifetime. The currently deployed matched
   ledger alone cannot provide complete spot coverage for independent entries.
3. Join that tap to a read-only acquisition reader using actual acquisition,
   receipt and processing clocks. Exercise ordering, gap detection, recovery,
   fresh startup, day rollover, cutoff and resource/latency tests.
4. Add separate read-only status and optional isolated UI/workspace. Stage a
   service that cannot write original journals or send orders, default OFF.
   Qualify representative VM live evidence and obtain deployment approval.

There is no live activation marker or service implementation in this increment.
Do not point the review runner at an execution database or treat its modeled
results as broker execution or live option profitability.
