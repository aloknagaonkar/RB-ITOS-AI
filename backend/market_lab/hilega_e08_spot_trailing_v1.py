"""Independent E08 decision/state module. No broker transport or live activation."""
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from decimal import Decimal
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

REASON = "E08_SPOT_TRAILING"
MODES = ("A", "B", "C")
BASELINE_PROFILE = "40/20"
VALIDATION_PROFILE = "20/20"
PROFILES = {BASELINE_PROFILE: ("40", "20"), VALIDATION_PROFILE: ("20", "20")}
PROFILE_MARKER = Path("config/hilega-e08-validation-profile.enabled")
PROFILE_CONTENT = b"E08_VALIDATION_PROFILE_V1\n20/20\n"


def profile_config(profile=BASELINE_PROFILE, *, enabled=True, mode="C"):
    if profile not in PROFILES:
        raise ValueError("UNREVIEWED_E08_PROFILE")
    a, d = PROFILES[profile]
    return Config(enabled, mode, activation=a, distance=d)


def configured_profile(root):
    """Explicit marker, default legacy. Never mutate position configuration."""
    path = Path(root) / PROFILE_MARKER
    if path.is_symlink():
        raise ValueError("E08_PROFILE_SYMLINK")
    if not path.exists():
        return BASELINE_PROFILE
    if not path.is_file() or path.read_bytes() != PROFILE_CONTENT:
        raise ValueError("E08_PROFILE_MARKER_INVALID")
    return VALIDATION_PROFILE


def profile_details(profile):
    cfg = profile_config(profile)
    return dict(profile=profile, activation_points=int(cfg.activation), trailing_distance_points=int(cfg.distance))
SAFETY = ("EMERGENCY_EXIT", "MANUAL_EXIT", "SESSION_CLOSE", "INITIAL_STOP")
def number(v):
    if isinstance(v, bool):
        raise ValueError("INVALID_NUMBER")
    try:
        d = Decimal(str(v))
    except Exception as exc:
        raise ValueError("INVALID_NUMBER") from exc
    if not d.is_finite():
        raise ValueError("INVALID_NUMBER")
    return d

def positive(v):
    d = number(v)
    if d <= 0:
        raise ValueError("NONPOSITIVE")
    return d

def stamp(v):
    d = datetime.fromisoformat(v) if isinstance(v,str) else v
    if not isinstance(d,datetime) or d.tzinfo is None or d.utcoffset() is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return d.astimezone(timezone.utc)

@dataclass(frozen=True)
class Config:
    enabled: bool = False
    mode: str = "A"
    activation: str = "40"
    distance: str = "20"
    max_age_seconds: str = "5"
    def __post_init__(self):
        if type(self.enabled) is not bool or self.mode not in MODES:
            raise ValueError("INVALID_CONFIG")
        for field in ("activation","distance","max_age_seconds"):
            object.__setattr__(self,field,str(positive(getattr(self,field))))
        if self.mode != "A" and not self.enabled:
            raise ValueError("E08_DISABLED")

class Store:
    """Durable position-scoped state + one atomic exit intent; NOT an order sender."""
    def __init__(self,path):
        self.db = sqlite3.connect(path, timeout=10, isolation_level=None)
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS e08(position_id TEXT PRIMARY KEY, body TEXT NOT NULL)")
    def close(self):
        self.db.close()
    @contextmanager
    def tx(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
    def get(self,pid):
        row=self.db.execute("SELECT body FROM e08 WHERE position_id=?",(pid,)).fetchone()
        return json.loads(row[0]) if row else None
    def save(self,s):
        self.db.execute("INSERT INTO e08 VALUES(?,?) ON CONFLICT(position_id) DO UPDATE SET body=excluded.body",(s["position_id"],json.dumps(s,sort_keys=True)))
    def open(self,pid,side,entry_spot,filled_at,spot_at,observed_at,config=Config(),*,native_reference=None):
        """Call on confirmed actual position only; spot captured at or before fill."""
        if not isinstance(pid,str) or not pid or side not in ("CE","PE"):
            raise ValueError("INVALID_POSITION")
        entry=positive(entry_spot); fill=stamp(filled_at); quote=stamp(spot_at); received=stamp(observed_at)
        if not quote <= fill <= received or number((fill-quote).total_seconds())>number(config.max_age_seconds) or number((received-quote).total_seconds())>number(config.max_age_seconds):
            raise ValueError("ENTRY_SPOT_NOT_FRESH")
        s=dict(position_id=pid,side=side,config=asdict(config),entry_spot=str(entry),entry_at=fill.isoformat(),entry_spot_at=quote.isoformat(),last_at=quote.isoformat(),current_spot=str(entry),highest=str(entry),lowest=str(entry),mfe="0",mae="0",active=False,trail=None,phase="OPEN",intent=None,closed_at=None,peak_option_pnl=None,current_option_pnl=None,option_pnl_at=None)
        if native_reference is not None:
            signal=stamp(native_reference["signal_at"]); seen=stamp(native_reference["received_at"])
            if not signal<=seen<=quote:raise ValueError("INVALID_NATIVE_REFERENCE_TIMES")
            s.update(reference_basis="FIRST_FRESH_SPOT_AFTER_NATIVE_SIGNAL",native_signal_at=signal.isoformat(),
                     native_signal_spot=str(positive(native_reference["signal_spot"])),native_signal_received_at=seen.isoformat(),
                     entry_delay_seconds=(fill-signal).total_seconds(),pre_reference_excursion_known=False)
        with self.tx():
            old=self.get(pid)
            if old is not None:
                if any(old[k]!=s[k] for k in ("side","entry_spot","entry_at","entry_spot_at","config")):
                    raise ValueError("POSITION_ID_CONFLICT")
                return old
            self.save(s)
        return s
    def _claim(self,s,reasons,at):
        if s["phase"]!="OPEN" or not reasons:
            return None
        # Higher-priority safety > trailing > existing discretionary exits.
        ordered=[r for r in SAFETY if r in reasons]
        if REASON in reasons:
            ordered.append(REASON)
        ordered += sorted(set(reasons)-set(ordered))
        s["intent"]=dict(intent_id="E08-EXIT:"+s["position_id"],reason=ordered[0],all_reasons=ordered,trigger_at=at.isoformat(),trigger_spot=s["current_spot"])
        s["phase"]="EXIT_PENDING"
        return s["intent"]
    def evaluate(self,pid,*,now,spot=None,spot_at=None,safety=(),existing=(),allow_trailing_claim=True):
        """Safety/legacy decisions are independent of spot validity. Return newly claimed intent only."""
        if type(allow_trailing_claim) is not bool:raise ValueError("INVALID_TRAILING_CLAIM_SWITCH")
        at=stamp(now)
        if any(r not in SAFETY for r in safety) or any(not isinstance(r,str) or not r or r in SAFETY or r==REASON for r in existing):
            raise ValueError("UNCLASSIFIED_EXIT_REASON")
        with self.tx():
            s=self.get(pid)
            if s is None:
                raise ValueError("UNKNOWN_POSITION")
            if s["phase"]=="CLOSED":
                return {"status":"CLOSED","intent":None}
            cfg=Config(**s["config"]); status="NO_SPOT"
            reasons=list(safety)
            if cfg.mode in ("A","C"):
                reasons+=list(existing)
            if spot is not None or spot_at is not None:
                try:
                    p=positive(spot); t=stamp(spot_at)
                    if t<stamp(s["entry_at"]) or t<=stamp(s["last_at"]):
                        raise ValueError("OUT_OF_ORDER")
                    age=number((at-t).total_seconds())
                    if age<0 or age>number(cfg.max_age_seconds):
                        raise ValueError("STALE_OR_FUTURE")
                    s["last_at"]=t.isoformat(); s["current_spot"]=str(p)
                    hi=max(number(s["highest"]),p); lo=min(number(s["lowest"]),p)
                    e=number(s["entry_spot"]); bull=s["side"]=="CE"
                    s.update(highest=str(hi),lowest=str(lo),mfe=str(hi-e if bull else e-lo),mae=str(e-lo if bull else hi-e))
                    status="FRESH"
                    if cfg.enabled and cfg.mode in ("B","C"):
                        if number(s["mfe"])>=number(cfg.activation):
                            s["active"]=True
                        if s["active"]:
                            trail=hi-number(cfg.distance) if bull else lo+number(cfg.distance)
                            if s["trail"] is not None:
                                trail=(max if bull else min)(trail,number(s["trail"]))
                            s["trail"]=str(trail)
                            if allow_trailing_claim and (p<=trail if bull else p>=trail):
                                reasons.append(REASON)
                except (ValueError,TypeError,AttributeError) as exc:
                    status=str(exc)
            # Even if already pending, preserve monitoring and never create another intent.
            intent=self._claim(s,reasons,at)
            self.save(s)
            return dict(status=status,intent=intent)
    def mark_option_pnl(self,pid,pnl,quote_at,now):
        p=number(pnl); t=stamp(quote_at); at=stamp(now)
        with self.tx():
            s=self.get(pid)
            if not s or s["phase"]=="CLOSED":
                raise ValueError("NO_OPEN_POSITION")
            if t<stamp(s["entry_at"]) or (s["option_pnl_at"] and t<=stamp(s["option_pnl_at"])) or not 0<=number((at-t).total_seconds())<=number(s["config"]["max_age_seconds"]):
                raise ValueError("INVALID_OPTION_MARK_TIME")
            peak=max(number(s["peak_option_pnl"]),p) if s["peak_option_pnl"] is not None else max(Decimal(0),p)
            s.update(current_option_pnl=str(p),peak_option_pnl=str(peak),option_pnl_at=t.isoformat())
            self.save(s)
    def confirm_closed(self,pid,closed_at,*,remaining_quantity,confirmation_id):
        if type(remaining_quantity) is not int or remaining_quantity!=0 or not confirmation_id:
            raise ValueError("CLOSURE_NOT_CONFIRMED")
        t=stamp(closed_at)
        with self.tx():
            s=self.get(pid)
            if not s or not s["intent"] or t<stamp(s["intent"]["trigger_at"]):
                raise ValueError("INVALID_CLOSURE")
            if s["phase"]=="CLOSED":
                if s["closed_at"]!=t.isoformat() or s["closure_id"]!=confirmation_id:
                    raise ValueError("CLOSURE_CONFLICT")
                return s
            s.update(phase="CLOSED",closed_at=t.isoformat(),closure_id=confirmation_id)
            self.save(s)
            return s
    def dashboard(self,pid):
        s=self.get(pid)
        if s is None: return None
        e=number(s["entry_spot"]); sign=1 if s["side"]=="CE" else -1
        intent=s["intent"] or {}
        return dict(s,current_favourable_movement=str(sign*(number(s["current_spot"])-e)),
            protected_nifty_points=str(sign*(number(s["trail"])-e)) if s["trail"] is not None else None,
            profit_giveback=str(number(s["peak_option_pnl"])-number(s["current_option_pnl"])) if s["current_option_pnl"] is not None else None,
            exit_trigger_timestamp=intent.get("trigger_at"),actual_exit_timestamp=s["closed_at"],
            exit_execution_latency_seconds=(stamp(s["closed_at"])-stamp(intent["trigger_at"])).total_seconds() if s["closed_at"] else None,
            exit_reason=intent.get("reason"))
