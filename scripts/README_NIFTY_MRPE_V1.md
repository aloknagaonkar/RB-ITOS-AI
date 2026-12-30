# Independent Market Regime & Pattern Recognition Engine — V1

Observation only, no broker execution. First qualified registry member is MP-001 (V2D, Pure OI, maximum two attempts, no new ACK1 after 13:30 IST). Existing FEC and CEC are not changed. The separate comparator and A-or-baseline union each maintain an independent modeled position and sampled TRAIL40_20 exit. Baseline priority at simultaneous admission; no guarantee of preserving every baseline trade.

## Architecture
* Separate user service `nifty-oi-mrpe-v1.service`, loopback-only port 8124, low-priority CPU/memory limits.
* Package under `~/.local/share/nifty-oi-mrpe-v1`, dated state under `~/.local/state/nifty-oi-mrpe-v1`. No modifications to project source, DB, existing state or journal. SQLite mode=ro with query_only.
* Uses authenticated recorded exchange OHLC, causal nearest-expiry source and fixed opening-basket reconstruction; no historical entries. Start mid-session/restart skips boundaries and resets detector continuity; entries only within 60s and quote age <=25s. Actual live observation selection is not identical to retrospective earliest-available-pair replay. Missing, delayed, or stale data may reduce coverage. Sampled positions may have unresolved or unpriced exit; no synthetic fills.
* MP-001 only, not a general trend classifier. Bullish and neutral registries show no qualified patterns until independently implemented.
* `/` full monitor, `/compact` compact read-only context, `/api/mrpe/status` shared read-only API. Green completed steps, invalidation history, actual evidence timestamp/wall/observation ID. Existing OI page integration deferred until VM and forward validation; do not expose port publicly or change existing API routes. Use local SSH port forwarding where needed.
* Historical research is not proof of live profitability. No live rules or order routing changed.

## Qualification and installation
Run `bash scripts/deploy_nifty_oi_mrpe_v1.sh --check` from the complete pinned package (not an unverified working tree). This checks archived sources, frozen unit tests, VM runtime hashes, readonly schema and port. Apply only outside session: same command with `--apply`. No existing service restarts; rollback stops/disables only the new unit if installation fails. No overwrite of existing install. Stop the independent service if needed with `systemctl --user disable --now nifty-oi-mrpe-v1.service`; retain state for audit.

Forward acceptance: verify no restart of protected services, current-session fresh quote and journal, first qualified boundaries, actual ACK time/attempt and independent candidate/exit audit. Compare paired session results with existing original FEC separately; only then consider adding a compact context panel to existing OI. No production promotion authorized.
