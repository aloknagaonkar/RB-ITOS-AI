# Phase 9A — visibility-aware E08 frontend polling and SQLite query plan

- [x] Audit the three requested polling loops and observation table schema.
- [x] Implement hidden-tab cancellation/resume and non-overlapping polling.
- [x] Set combined 2.5s, native and workspace 5s; closed 30s; explicit closed status and reviewed 2026 IST trading calendar fallback. Unknown years use regular IST hours and explicit status. No additional API requests.
- [x] Fixture tests for polling, lifecycle cleanup, index shape, idempotence, transaction rollback and unchanged data.
- [ ] VM production frontend build and regression qualification (installer runs npm ci, npm run build and tests in private stage).
- [ ] VM timestamped source/dist backup, real query plan and transactional index/PRAGMA optimize, HTTP verification.
- [ ] Post-apply resource comparison, same protected service PIDs.

No change to strategies, service configuration, E08 lifecycle or monitor; no service restart. The database maintenance step is restricted outside regular weekday 09:05–15:40 IST because CREATE INDEX locks writers even in WAL mode. The index is additive and SQLite DDL is rolled back on failure; we retain schema/index/plan metadata, not a 30GB database copy. No VACUUM. The existing session_date index may already support id ordering through rowid, so actual speedup is not assumed. The user may explicitly choose to skip the extra index if the plan is unchanged before applying. Successful deployment does not imply reduced CPU until measured.

Backup includes the original two source files and entire published dist. The old hashed assets remain available after publish. The frontend is published with an atomic directory exchange; no API restart is needed. Previous browser tabs need a reload to use the new assets.
