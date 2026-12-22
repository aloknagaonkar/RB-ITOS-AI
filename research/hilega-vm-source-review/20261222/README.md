# VM-only source review, 2026-12-22

Source export obtained from a VM checkout at 56438e2 after the integrated E08
foundation merge e00b9af. The supplied ZIP SHA-256 was
`eee3ba5db4cbb5366f5eb11a896ab7336ecdde1245f1f33d761072d52f59788d`.
All 34 source byte hashes and Git blob identities match the export manifest;
`SOURCE_MANIFEST.json` maps each exported path to its preserved repository path.

## Publication scope

- 13 OI research/acquisition scripts at their original repository paths. These
  are historical-analysis and market-data acquisition tools. Their fixed
  input paths, data dependencies, and guards remain unchanged. Some scripts
  perform research actions at import time, so run only deliberately with the
  necessary historical data and an isolated workspace. Downloader scripts
  can use credentials from the operator's environment for market-data
  requests. Nothing here authorizes order execution or new data acquisition.
- 17 earlier E08 scripts archived under
  `research/hilega-e08/releases/superseded/` for release provenance. These
  artifacts were superseded by the already qualified releases; retaining
  their source is not an instruction to execute them.
- 4 lifecycle/closed-bridge VM sources preserved byte-for-byte in
  `lifecycle-binding-snapshot/`. **Do not install this snapshot as a live
  binding.** The working CLI, reference service and closed worker launcher
  in the VM are release-specific and separately managed. No root live
  lifecycle or worker entrypoint has been replaced by this commit.

## Why the four lifecycle sources are archived

The VM lifecycle CLI change is only a new expected manifest digest, and the
reference service change is only a new CLI digest. These two pins and all
eight package module hashes agree internally. The uploaded manifest has
459 runtime source pins; 453 match the integrated foundation checkout.
The other six do not match:

- backend/market_lab/api.py
- backend/market_lab/hilega_production_workspace_v1.py
- backend/market_lab/hilega_rsi_two_route_v1/api.py
- backend/market_lab/hilega_three_minute_v1/hilega_alignment_dual_exit_live_v1.py
- backend/market_lab/hilega_three_minute_v1/hilega_combined_policy_v1.py
- backend/market_lab/hilega_verified_audit_snapshot_v1.py

The exact uploaded CLI, placed in a disposable package copy, correctly
rejects this inconsistent source graph. No manifest pins were rewritten
to suppress those failures. The fourth file, the closed simulator bridge
launcher, differs only in the absolute sealed-release location and
corresponding pinned manifest digest (the separately deployed heartbeat
release 4d8bb0d8). That runtime release is intentionally not bundled into
GitHub, and the launcher is preserved as a VM binding snapshot rather than
a portable executable replacement.

A separately qualified lifecycle pin successor and host-specific sealed worker
binding would be needed for a future live deployment. Never bypass the
integrity guards. The existing deployed VM services were not changed.

## Qualification

- All 34 source SHA-256 and git blob hashes match; all Python files compiled;
  the JSON manifest parsed; no common credential-pattern hits.
- All 12 referenced project import paths in OI scripts exist.
- Historical execution adapter v8a: 17 built-in synthetic checks passed.
- Additional synthetic checks for strike ties, session minute coverage, time
  conversion, duplicate candles, and invalid OHLC passed.
- Archived lifecycle manifest/CLI/reference internal pin chain verified;
  guarded CLI correctly rejected the six mismatching runtime pins.
- Existing historical replay and heartbeat integrity tests: 5 + 31 passed.
- Full historical OI acceptance/execution/acquisition runs were not rerun:
  they require private frozen input datasets, market-data provider access,
  or output files that are purposefully not included.
- No live data, credential files, account pins, broker reads, orders,
  application service changes, or active deployment markers were included
  or executed in this source review.

To repeat the offline checks from repository root:

```sh
PYTHONDONTWRITEBYTECODE=1 python research/hilega-vm-source-review/20261222/qualify_source_archive.py
```

No VM deployment is performed by this merge.
