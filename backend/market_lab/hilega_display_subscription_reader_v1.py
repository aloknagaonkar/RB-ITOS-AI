"""Bounded, append-incremental *display-only* projection.

The journal is not an execution authority. As with the previous UI cache,
cooperative append-only writers are assumed; this is not a hash-chain verifier.
"""
import json
import os
import stat
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .hilega_directional_trade_dashboard_v1 import project_directional_shadow_dashboard
from .hilega_three_minute_v1.lifecycle_view import current_view

IST = ZoneInfo("Asia/Kolkata")
MAX_LINE = 16 * 1024 * 1024
MAX_RETAINED = 8 * 1024 * 1024
MAX_ROWS = 10000
KINDS = {"START", "ENTRY_RETRY", "UPDATE", "EXIT", "EXIT_RETRY", "RECOVERY"}
STAGES = {f"{side}_OPTION_SHADOW_{kind}" for side in ("BULLISH", "BEARISH") for kind in KINDS}
RELEASES = {"BULLISH_OPTION_MANUAL_RELEASE", "BEARISH_OPTION_MANUAL_RELEASE"}
FIELDS = ("status", "signal_bar", "strategy_version", "signal_boundary", "expiry")
LEG_FIELDS = ("instrument_key", "relation_to_atm", "entry_open", "exit_open", "realized_points")


def compact(row, day):
    if not isinstance(row, dict):
        raise ValueError("INVALID_DISPLAY_ROW")
    stage = row.get("stage")
    if stage not in STAGES and stage not in RELEASES:
        return None
    p = row.get("payload") or {}
    if not isinstance(p, dict):
        raise ValueError("INVALID_DISPLAY_PAYLOAD")
    if stage in RELEASES:
        prior = p.get("prior_snapshot") or {}
        if not isinstance(prior, dict):
            raise ValueError("INVALID_DISPLAY_RELEASE")
        if str(prior.get("signal_bar") or "")[:10] != day:
            return None
        return {"stage": stage, "payload": {"prior_snapshot": {"signal_bar": prior.get("signal_bar")},
                                            "strategy_version": p.get("strategy_version")}}
    if str(p.get("signal_bar") or "")[:10] != day:
        return None
    result = {k: p.get(k) for k in FIELDS}
    result["legs"] = [{k: leg.get(k) for k in LEG_FIELDS} for leg in p.get("legs", [])]
    return {"stage": stage, "status": row.get("status"), "payload": result}


class CompactDisplayReader:
    def __init__(self, version):
        self.version = version
        self.reset()

    def reset(self):
        self.path = self.day = self.identity = self.stamp = None
        self.offset = self.bytes_retained = 0
        self.rows = []
        self.anchor = b""

    def read_dashboard(self, path, current=None):
        day = (current or datetime.now(IST)).astimezone(IST).date().isoformat()
        path = Path(path).absolute()
        if self.day != day or self.path != path:
            self.reset()
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as f:
                s = os.fstat(f.fileno())
                identity = (s.st_dev, s.st_ino)
                stamp = (s.st_mtime_ns, s.st_ctime_ns)
                if not stat.S_ISREG(s.st_mode):
                    raise ValueError("DISPLAY_JOURNAL_NOT_REGULAR")
                if self.identity is not None:
                    if identity != self.identity or s.st_size < self.offset:
                        raise ValueError("DISPLAY_JOURNAL_REPLACED_OR_TRUNCATED")
                    if s.st_size == self.offset and stamp != self.stamp:
                        raise ValueError("DISPLAY_JOURNAL_REWRITTEN")
                    if self.anchor:
                        f.seek(self.offset - len(self.anchor))
                        if f.read(len(self.anchor)) != self.anchor:
                            raise ValueError("DISPLAY_JOURNAL_BOUNDARY_CHANGED")
                f.seek(self.offset)
                rows = list(self.rows)
                retained = self.bytes_retained
                while f.tell() < s.st_size:
                    remaining = s.st_size - f.tell()
                    raw = f.readline(min(MAX_LINE + 1, remaining))
                    if not raw or len(raw) > MAX_LINE or not raw.endswith(b"\n"):
                        raise ValueError("DISPLAY_JOURNAL_INCOMPLETE_OR_OVERSIZE")
                    if raw.strip():
                        row = compact(json.loads(raw), day)
                        if row is not None:
                            retained += len(json.dumps(row, allow_nan=False))
                            rows.append(row)
                            if retained > MAX_RETAINED or len(rows) > MAX_ROWS:
                                raise ValueError("DISPLAY_COMPACT_LIMIT")
                end = f.tell()
                f.seek(max(0, end - 4096))
                anchor = f.read(min(4096, end))
                after = os.fstat(f.fileno())
                named = path.lstat()
                if (named.st_dev, named.st_ino) != identity or after.st_size < end:
                    raise ValueError("DISPLAY_JOURNAL_CHANGED_DURING_SCAN")
                if after.st_size == s.st_size and (after.st_mtime_ns, after.st_ctime_ns) != stamp:
                    raise ValueError("DISPLAY_JOURNAL_REWRITTEN_DURING_SCAN")
                dashboard = current_view(project_directional_shadow_dashboard(rows), day, self.version)
                self.path, self.day, self.identity, self.stamp = path, day, identity, stamp
                self.offset, self.rows, self.bytes_retained, self.anchor = end, rows, retained, anchor
                return dashboard
        except Exception:
            # Never return cached subscriptions after an invalid or incomplete scan.
            self.reset()
            raise
