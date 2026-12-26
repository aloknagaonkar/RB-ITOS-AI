# Independent combined E08: capture-only qualification stage

The 2026-12-17 VM qualification verified 125/125 native candle decisions,
20 warm-up sessions / 2,500 bars, and a 5,464-record market evidence chain.
No intrabar spot tape was verified by that qualification.

This step records the existing policy observer's NIFTY spot stream for
2026-12-18. It does not start the independent combined strategy. It adds no
Upstox client, order route, subscription, or broker service. A nonblocking
local datagram sender carries timestamps and counters to a separate user
service. The receiver owns a private, bounded, hash-chained tape and expires
at 15:31 IST. A missing receiver cannot block native policy observation.

Run only after the previous session is flat and before 08:00 IST on the
reviewed session, with the exact paused preparation controller and current
source-worker health confirmed. No safety limit or controller mode is
changed. A mismatch blocks; investigate separately. Only the existing
manual policy observer may be restarted. Other Hilega service identities,
native audit prefix, and sandbox control/order journals must remain unchanged.

The standalone launcher embeds the pinned prior release, reviewed source,
mandatory tests and preflight/rollback checks. The original publisher is
backed up before activation. The capture marker is session-specific; a later
publisher startup ignores the expired marker. If activation fails, restore
the original publisher, remove only the new module/marker, and check the
restored observer. Capture reports and evidence are retained.

Local verification: the prior 76 regression tests and 5 pure capture and
publisher-isolation tests passed. The execution workspace disallows AF_UNIX
socket creation; the 9 actual socket tests must pass on the VM before any
installation. A handshake does not certify full-session continuity.
After capture, verify the chain and exact timestamps, duplicate/conflicting
ticks, sequence/epoch changes, disconnects, freshness, and session coverage.
These gates must pass before replaying combined exits against the legacy
benchmark; no independent live activation is authorized by this step.
