# E08 deployment checklist — 2026-12-15

VM user-supplied installer receipt: E08_OBSERVATION_RELEASE_INSTALLED
Installer: 4fcec327bbec63b821e15aa8acc122026262aa30
Backup: data/recovery/e08-observation-__cr6if_
Native version: rsi-two-route-1.4.0-3m-body60-zone-followup-old-directional

- [x] 21 candidate automated tests passed on VM before deployment.
- [x] Exact previously deployed frontend baseline reproduced and E08 frontend built.
- [x] E08 feature flag enabled through dedicated default-off observation marker.
- [x] Both E08 API routes registered in served OpenAPI.
- [x] Native strategy readiness verified, execution settings preserved.
- [x] Observation-only shadow and replay release installed; existing bearish owner accepted under explicit operator override. No retroactive E08 entry reference.
- [x] Broker execution unchanged; no order transport added.
- [ ] Verify collector heartbeat e08_shadow_attached, e08_shadow_error, stream connection and freshness.
- [ ] Observe first eligible fresh native entry, subsequent exchange-timestamped spot samples, and E08 threshold/ratchet/trigger.
- [ ] Browser visual verification.
- [ ] Historical replay with verified spot data and baseline parity; deferred by operator.
- [ ] Actual option P&L/fills and authoritative execution arbitration, latency, broker idempotency, restart reconciliation; not implemented or certified for broker execution.
- [ ] Live E08 is advisory, does not change native strategy ownership; chronological modeled replay can exercise independent E08 exits. No claim of actual broker exit or native live closure.
- [ ] Original full regression and historical comparison remain outstanding. No session cutoff change.

E08 status returned RECORDED_MODEL_STATE_NOT_EXECUTION_CERTIFIED; publisher_feed_certification PENDING_FIRST_FRESH_OBSERVATION. Installation is successful, not evidence of working spot-based exit in the current market session.
