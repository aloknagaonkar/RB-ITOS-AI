# Nifty Three-Strike OI commentary v1

Display-only analysis on the existing read-only PCR source. No new Upstox queries, broker actions, routes, or PCR/HILEGA/E08/Sandbox logic changes. The existing 3-minute cadence, locked base, IST session reset, and expiry selection remain unchanged.

## Decisions

- At least 10 lakh OI, nearest within 150 points; fallback to highest qualifying OI when no near wall exists. The major positional wall is the highest OI strictly farther on the same side, if present. Retain prior tactical break context only within contiguous same-base/expiry directional snapshots.
- Cricket uses signed change in difference; precedence six, two fours, three singles; then one-four, two-single, one-single, dot. Missing comparisons remain unavailable, not zero. Thresholds use exact share quantities. Directional net confirmation is defined as at least 6 lakh in the setup direction; opposing unwind is checked on the broken wall when possible. Two strengthening walls mid-range are neutral.
- Entry windows within 25 points are **conditional** even with 3/3 gates: OI snapshots contain no verified 3-minute OHLC. A snapshot break is not a confirmed candle-body close. The guide identifies the relevant candle window and requires manual chart verification. `candle_close_verified` is false. No automatic trade execution. Hits beyond 25 points show late/do-not-chase (watchlist). 09:30 opening guardrail and 15:30 end-of-session guard remain.
- Both ITM and ATM guidance are generated from the same row; historical notes are mode-independent. Current position information is not assumed.
- Existing history is enriched chronologically from stored ladder and OI fields only; raw observation IDs, strike ranges, OI quantities, differences, timestamps and rows remain unchanged. GET performs in-memory enrichment, the next independent worker capture persists it atomically under the existing lock. Normal replacement of the current slot is unchanged; historic gaps are not invented.

## Tests and deployment

`tests/test_nifty_three_strike_oi_commentary_v1.py` tests tactical/fallback/positional walls, bullish/bearish breaks, target/stop, hit/building thresholds, early/late/gap/missing/neutral guards, and migration. The original 21 OI tests must also pass. Run the installer only from the pinned extracted package: `scripts/deploy_nifty_three_strike_oi_commentary_v1.py --package <extracted-root> --apply`. It stages against the actual VM source, qualifies backend tests, real-history backfill and Vite, backs up source/dist/history, and restarts only the API and independent OI worker. It has no deployment time-of-day block. The API restart briefly interrupts HTTP access. Protected service PIDs are checked; failure restores source/dist and restarts the two targets, but never rolls intraday history backwards. No merge/checkout/reset is required.
