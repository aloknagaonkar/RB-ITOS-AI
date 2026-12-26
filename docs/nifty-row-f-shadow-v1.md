# NIFTY Row F shadow candidate
The existing Row E backtest ledger and recommendation rules remain unchanged.
Row F adds a decreasing traded ITM OI filter. The separate qualification
artifact is accepted only if bound to the original ledger SHA-256 and fresh
sequential parity: 80 Row E trades and 72 Row F trades, INR 31596.50 gross.
The historical comparison has already been inspected; it is not unseen OOS.

Forward shadow is modeled separately, with independent positions and real
recorded option exit quotes. Missing exit quote yields null P&L. It requires
three completed exchange minute candles from the hash-verified local HILEGA
market evidence journal, acquired no later than the entry observation. No
sampled OHLC is passed off as an exchange body, no backdated entry after
attachment, no new broker requests or orders. This deliberately stricter
forward adapter can produce fewer signals than the historical fallback.
Verify actual market evidence availability in the next session. On a new
date the previous dated state is retained, including any unresolved position;
no inferred exit or cross-day position mutation. A missing final sample
requires review, not a synthetic fill.

The UI is additive and labels the Row E comparison as a reference model.
Historical archives without persisted quadrant evidence show unavailable.
Existing Row E directional PCR / time and distance semantics, as well as
displayed versus replay exit differences, are not corrected in this change.

Run the pinned installer in check mode to confirm live source hashes. Apply
runs isolated regression, historical parity, production build and route
smoke tests before publishing; only hilega-api and nifty-three-strike-oi-worker
are restarted. An actual forward session has not yet been qualified.
