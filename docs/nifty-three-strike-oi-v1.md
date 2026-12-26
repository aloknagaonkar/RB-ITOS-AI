# NIFTY Three-Strike OI Analysis v1

Independent, advisory-only workspace at `/nifty-three-strike-oi`.
The existing PCR collector's normalized Upstox observations provide contract catalog,
OI, previous OI, LTP, volume, spot, expiry and timestamps. Where the raw chain
contains a consistent underlying spot, use that; otherwise use the validated PCR
snapshot spot. No Upstox request/token access, broker order, collector control or
database write is performed by the feature. Among available same-day PCR
observations the nearest non-expired collected expiry is selected; this cannot
establish coverage of an expiry the PCR collector does not collect.

## Run locally / qualification

From the repository root with the existing application dependencies:

```sh
PYTHONPATH=backend python -m pytest -q tests/test_nifty_three_strike_oi_v1.py
cd frontend && npm ci && npm run build
```

## Independent scheduler (opt-in; not started by API import)

Run from the repository root in a separate service/process using the same
environment as PCR; do **not** restart or reconfigure PCR to run this worker.

```sh
PYTHONPATH=backend .venv/bin/python -m market_lab.nifty_three_strike_oi_worker_v1
```

Use exactly one worker for the feature. It connects to the existing database
without calling storage initialization; SQLite is opened read-only. On weekdays
it attempts a snapshot in each 3-minute IST bucket (09:15 through 15:30).
It retries a failed or stale capture within that bucket, and logs sanitized
errors. No exchange holiday calendar is added; missing same-day fresh data
prevents capture on holidays. Manual refresh can replace the current bucket,
never append a duplicate, and never retrospectively modify earlier buckets.
The first successful capture locks the floor-100 base; manual changes invalidate
cross-range comparisons. Expiry changes and missing intervals invalidate
comparison windows. New date logically resets the session and replaces the
runtime JSON when the next capture is attempted.

The private runtime file `data/nifty_three_strike_history.json` is automatically
created on first successful capture, using atomic replacement and a bounded
process lock. It is intentionally not tracked, consistent with the existing
repository's ignored data directory. No DB migrations or runtime secrets.

The UI independently polls lightweight PCR observation freshness. A lagging
scheduler, absent/stale data, closed market, or failed UI request suppresses
the active recommendation; recorded historical values remain visible.
Receive age (120 seconds) is not exchange OI publication age. No trading
orders are dispatched. Confidence labels are rule classifications, not
validated probabilities.

ITM strike calculation follows the specification's explicit formula;
ATM rounds to the nearest 50 (half-up). A hypothetical target uses the specified
fallback if a secondary wall is absent or not ahead of spot. An active
recommendation requires both current wall sets and fresh selected OI.
