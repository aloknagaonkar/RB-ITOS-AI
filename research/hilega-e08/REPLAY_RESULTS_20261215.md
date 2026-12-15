# 15 December 2026 E08 observation research replay

Operator VM supplied output: verified 375 target minute candles, 20 warmup sessions. Same-day historical endpoint 0 rows; intraday endpoint 385 rows, 375 regular session, no missing/duplicates. Native modeled entry in both variants, E08 evaluated only at minute closes and modeled at next minute-close observation if earlier than native exit. NOT actual tick replay, deployed delayed-reference reproduction, option fills, costs or trading performance certification.

| Metric | Native | E08 proxy |
|---|---:|---:|
| Trades | 7 | 7 |
| Winners | 4 | 4 |
| Losers | 3 | 3 |
| Net NIFTY points | 75.70 | 69.80 |
| Reported peak-positive points | 307.30 | 261.70 |
| Reported giveback | 231.60 | 191.90 |
| Gross winning points | 135.15 | 129.25 |
| Gross losing points | 59.45 | 59.45 |

Matched-entry and chronological replay agree on count and net. Native compared to proxy: -5.90 NIFTY points. No new trades in this session. Peak/giveback not strictly comparable: native uses candle extrema and E08 early exits minute-close MFE, and holding durations differ.

| Side | Entry IST | Native exit IST | E08 proxy exit IST | Native points | E08 points | Delta |
|---|---|---|---|---:|---:|---:|
| PE | 09:39 | 10:21 | 09:58 | 52.60 | 85.40 | 32.80 |
| CE | 10:48 | 11:03 | 11:03 | -22.15 | -22.15 | 0 |
| CE | 11:27 | 11:48 | 11:48 | -20.70 | -20.70 | 0 |
| PE | 11:48 | 12:18 | 12:18 | -16.60 | -16.60 | 0 |
| CE | 12:21 | 13:45 | 12:42 | 52.25 | 11.60 | -40.65 |
| PE | 13:45 | 14:30 | 14:24 | 18.65 | 20.60 | 1.95 |
| CE | 15:21 | 15:30 | 15:30 | 11.65 | 11.65 | 0 |

Chronological output prints three E08 exit timestamps in UTC; converted to IST above. Original six post-deployment live captures failed; corrected install and 6/6 simulated entry regressions passed. Seven-trade full-session historical proxy includes pre-deployment 09:39 position. Neither tick evidence nor actual live E08 exit demonstrated. No broker execution, no strategy changes. Next: fresh live signal capture, recorded spot chronology and reference delay verification, broader historical sensitivity and matched-entry parity with identical extrema sampling. No parameter selection based on one session.
