# Mandatory EMA-zone clearance follow-up — native Hilega v1.2.0

Updates the existing Hilega Live Shadow and Historical Replay strategy in place. ID stays `HILEGA_RSI_TWO_ROUTE_CONFIRMED_MIDPOINT`; version becomes `rsi-two-route-1.2.0-3m-zone-clearance-followup`. No separate service/workspace is added. SMA20 and 5m/15m research are not part of this update.

## Mandatory confirmation

Decisions use completed 3m candles. A clearance candle touches/crosses either inclusive EMA zone and closes directionally outside BOTH zones. A transition from the previous completed close inside a zone to the current close outside is also clearance, including a gap. Zones are unordered min/max intervals EMA10 High / EMA30 Low and EMA10 Low / EMA30 High, evaluated from the corresponding completed indicator frame.

- Clearance does not enter. It records the original candle high, low, midpoint and timestamp.
- Exactly the next completed 3m confirms CE only if close > the clearance candle high; PE only if close < its low. Equality and wick-only breakout fail.
- The confirmation candle must pass all current entry gates: directional colour, BODY50/wick rules, Normal Route or WMA_bypass, EMA30 price gate and close outside both zones.
- A failed next candle cancels that setup and cannot re-arm it on the same candle. A later fresh candidate is evaluated under its own rules. An entirely outside candle, without a clearance event or pending follow-up, retains the existing direct-entry path.
- Clearance is recorded even if its original RSI/body gates fail; all entry requirements must pass on the confirmation candle. This makes confirmation mandatory after any clearance, rather than carrying an earlier failed entry as an accepted signal.
- Confirmation can itself touch a zone if it closes outside both and all gates pass. It completes the original pending setup without requiring an infinite chain of follow-ups.
- The fixed midpoint for an accepted follow-up entry belongs to the original clearance candle. Actual entry time/price belong to confirmation; both frames are retained in the audit.
- Both CE and PE use the same mirrored process. Opposite entries require confirmation before they can reverse a position. Existing independent RSI/midpoint/full/session exits continue to work while an opposite setup waits.
- Same-direction active trades are not delayed or closed merely by a zone touch. External activation/manual entry blocks cancel pending setups. Pending state survives same-version engine snapshot/restore.

BODY50, the five RSIs, WMA, routes and existing exit rules are otherwise unchanged. Standalone RSI exit remains CE RSI5 and RSI9 both <50 / PE both >50. No SMA20, higher-timeframe alignment, BODY60, trailing stop or new session-entry window is added.

## Evidence

See `validation.json`: 30 deterministic rule/lifecycle/rollout tests, native historical/live-ingestion parity on two archived sessions, full application HTTP checks without starting lifespan, and TypeScript/Vite build. The 17-session archived November comparison is research NIFTY points, not executed option P&L, with no fees or slippage:

| Configuration | Trades | Wins | Losses | Net points | Peak sum | Giveback |
|---|---:|---:|---:|---:|---:|---:|
| Previous v1.1 BODY50 strategy | 84 | 43 | 41 | +1,305.70 | 5,079.25 | 3,773.55 |
| Mandatory clearance follow-up | 60 | 32 | 28 | +717.50 | 3,698.85 | 2,981.35 |

The filter reduced losing-trade count but also reduced net points by 588.20. These are archived sessions through 25 November, not a fresh run of today's or last week's full candles. No claim of improved profitability is made. Exact per-day summaries are in `validation.json`.

## Prepare on the VM

```bash
cd ~/RB-ITOS-AI
.venv/bin/python -u -B hilega-zone-clearance-followup-v1/manage.py --prepare
```

Preparation checks the exact installed v1.1 source and dependency hashes, stages the candidate, runs tests/API/frontend build and regenerates closed-authority companion pins. It does not install code, stop services or send orders. If local files differ, it fails without overwriting them. Review the path it prints for `prepared.json`, `changes.diff` and check logs.

## Install after preparation

```bash
.venv/bin/python -u -B hilega-zone-clearance-followup-v1/manage.py --apply --stage /tmp/ACTUAL-STAGE-FROM-PREPARE
```

`--install` is the prepare-and-apply shortcut. Installation requires flat current native ownership and flat local order/legacy/manual/observer ledgers, validates execution/source leases twice under the existing basket lock, saves originals, updates source/assets/version-bound companion anchors, restarts importing services, verifies the API identity and commits a future completed-candle activation boundary. It does not close open positions. Existing execution settings, lots, strikes, manual controls, broker transports and append-only evidence remain unchanged. No arming or production execution enablement is performed. The installer has existing optional native-owner cutover support, but this update's normal commands do not use it.

Historical caches get new version/source signatures, while old journals and executed records remain intact. The API install receipt, not preparation, establishes that the VM has changed. Failed installation restores originals. Explicit rollback uses `manage.py --rollback /path/to/receipt.json` with flat-state and source checks.

## Verify

```bash
curl -fsS 'http://127.0.0.1:8123/api/live-shadow/hilega-directional/status?fast=true' | .venv/bin/python -c 'import json,sys; d=json.load(sys.stdin); print(json.dumps({k:d.get(k) for k in ("active_strategy_id","strategy_version","current","worker_component_health")},indent=2))'
```

Expected audit phases: `WAIT_NEXT_COMPLETED_3M`, `FOLLOWUP_CONFIRMED`, `FOLLOWUP_FAILED_CANCELLED`, `DIRECT_OUTSIDE_ZONES`, or `ACTIVE_POSITION`. The table also exposes original clearance time, mandatory confirmation PASS/FAIL and each next-candle gate.
