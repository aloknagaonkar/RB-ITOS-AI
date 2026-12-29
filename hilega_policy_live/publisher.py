"""Separate-process, GET/stream-only HILEGA policy observation integration.

The SDK callback only enqueues decoded messages. Disk, REST and evaluation
run in this process's main thread, never in the Sandbox worker.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import os
import queue
import signal
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from dotenv import dotenv_values
from filelock import FileLock
from observer import Config, Evaluator, Store, MODEL, POLICY, dumps, fingerprint, stamp
from active_marks import display_keys, publish as publish_active_marks
from reconnect_policy_v1 import ReconnectPolicy

IST = ZoneInfo('Asia/Kolkata')
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data/live-observation/hilega-strike-observation-v1'
AUDIT = ROOT / 'data/live-observation/hilega-directional-v1/step-audit.jsonl'
UNDERLYING = 'NSE_INDEX|Nifty 50'
ENTRIES = {
    'ENTRY_OPENING_BULLISH_CONFIRMED': 'BULLISH',
    'ENTRY_PATH1_ROUTE_A_CROSS_RSI50_ABOVE_WMA21': 'BULLISH',
    'ENTRY_PATH1_ROUTE_B_STRUCTURAL': 'BULLISH',
    'ENTRY_OPENING_BEARISH_CONFIRMED': 'BEARISH',
    'ENTRY_BEARISH_ROUTE_A_CROSS_RSI50_BELOW_WMA21': 'BEARISH',
    'ENTRY_BEARISH_ROUTE_B_STRUCTURAL': 'BEARISH',
}


def now():
    return datetime.now(timezone.utc)


def atomic(path, value):
    temporary = path.with_suffix('.tmp')
    with temporary.open('w') as f:
        f.write(dumps(value))
        f.flush()
        os.fsync(f.fileno())
    os.replace(temporary, path)


def append(path, value):
    with path.open('a') as f:
        f.write(dumps(value) + '\n')
        f.flush()
        os.fsync(f.fileno())


def load_settings(path):
    raw = json.loads(path.read_text())
    missing = []
    try:
        limits = Config(raw.get('limits') or {})
    except (ValueError, TypeError, KeyError):
        limits = None
        missing.append('VALID_POLICY_LIMITS_AND_CONFIRMED_GREEK_UNITS')
    required = ('holding_minutes', 'expected_move_points', 'iv_change_percentage_points',
                'invalidation_distance_points')
    scenario = raw.get('scenario') or {}
    for name in required:
        v = scenario.get(name)
        if isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v) or (name != 'iv_change_percentage_points' and v <= 0):
            missing.append('SCENARIO_' + name.upper())
    velocity = raw.get('velocity') or {}
    minutes = velocity.get('lookback_minutes')
    minimum = velocity.get('min_directional_points_per_minute')
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= 30:
        missing.append('VELOCITY_LOOKBACK_MINUTES_1_TO_30')
    if isinstance(minimum, bool) or not isinstance(minimum, (float, int)) or not math.isfinite(minimum) or minimum <= 0:
        missing.append('VELOCITY_MIN_DIRECTIONAL_POINTS_PER_MINUTE')
    if raw.get('iv_unit') not in ('FRACTION', 'PERCENTAGE_POINTS'):
        missing.append('CONFIRMED_UPSTOX_FEED_IV_UNIT')
    return raw, limits, missing


def velocity_context(closes, at, direction, rule):
    steps = rule['lookback_minutes']
    keys = [(at - timedelta(minutes=i)).isoformat() for i in range(steps+1)]
    # Decisions are stored with timezone-normalized UTC keys.
    if any(key not in closes for key in keys):
        return False, dict(reason='EXACT_COMPLETED_MINUTE_PATH_MISSING', required=keys)
    sign = 1 if direction == 'BULLISH' else -1
    rate = sign * (closes[keys[0]] - closes[keys[-1]]) / steps
    return rate >= rule['min_directional_points_per_minute'], dict(
        method='COMPLETED_NIFTY_CLOSE_CHANGE_PER_MINUTE', directional_rate=rate,
        required=rule['min_directional_points_per_minute'], lookback_minutes=steps)


def manifest(catalog, spot, direction, day):
    valid = [c for c in catalog if str(c.get('expiry', '')) >= day]
    if not valid:
        raise ValueError('NO_NONEXPIRED_OPTION_CATALOG')
    expiry = min(c['expiry'] for c in valid)
    lower = math.floor(spot / 50) * 50
    atm = min((lower, lower+50), key=lambda x: (abs(x-spot), x))
    side = 'CE' if direction == 'BULLISH' else 'PE'
    result = []
    for role in range(-5, 6):
        rows = [c for c in valid if c['expiry'] == expiry and c.get('instrument_type') == side and float(c['strike_price']) == atm+50*role]
        if len(rows) != 1:
            raise ValueError('EXACT_ELEVEN_CONTRACTS_UNAVAILABLE')
        c = rows[0]
        lot = int(c['lot_size'])
        if lot <= 0:
            raise ValueError('INVALID_LOT_SIZE')
        result.append(dict(instrument_key=c['instrument_key'], strike=atm+50*role,
                           option_type=side, expiry=expiry, lot_size=lot,
                           expiry_close_timestamp=expiry+'T15:30:00+05:30'))
    if len({c['instrument_key'] for c in result}) != 11:
        raise ValueError('DUPLICATE_CONTRACT_IDENTITY')
    return result


def feed_body(feed):
    return feed.get('firstLevelWithGreeks') or feed.get('fullFeed', {}).get('marketFF') or {}


class BlockedEvaluator:
    c = {'max_open_observations': 1}
    def __init__(self, missing):
        self.missing = missing
    def evaluate(self, event, current):
        return dict(model=MODEL, policy_version=POLICY, timestamp=current.isoformat(),
                    entry_timestamp=event['context']['signal_timestamp'], event_id=event['event_id'],
                    observation_id=event['observation_id'], signal=event['context']['direction'],
                    spot=event['context']['spot'], verdict='NOT_EVALUABLE',
                    reason='CONFIGURATION_REQUIRED', missing_inputs=self.missing,
                    top5=[], rejections=[], observation_only=True, order_enabled=False)


class Publisher:
    def __init__(self, config_path):
        DATA.mkdir(parents=True, exist_ok=True)
        self.raw, self.limits, self.missing = load_settings(config_path)
        self.engine = BlockedEvaluator(self.missing) if self.missing else Evaluator(self.limits)
        self.state_path = DATA/'publisher-state.json'
        self.state = json.loads(self.state_path.read_text()) if self.state_path.exists() else dict(
            offset=0, sequence=0, previous_hash=None, closes={}, pending={}, deliveries={})
        self.store = Store(DATA/'observer.sqlite3', DATA/'shadow_strike_obs.jsonl')
        self.cache = {}
        self.messages = queue.Queue(maxsize=2048)
        self.drops = 0
        self.streamer = None
        self.connected = False
        self.reconnect = ReconnectPolicy(time.monotonic)
        self.stream_lock = threading.RLock()
        self.tap_refresh_at = 0.0
        self.tap_activated_at = None
        self.subscribed = set()
        self.catalog = []
        self.catalog_at = 0
        self.last_mark = 0
        self.stopping = False
        self.last_report = 0
        self.e08 = None
        self.e08_error = None
        self.e08_disconnect = threading.Event()
        self.e08_seen_drops = 0
        self.native_e08 = None
        self.native_e08_error = None
        self.native_e08_failed = False
        self.independent_feed_tap = None
        self.independent_feed_error = None
        self.independent_stream_epoch = 0
        self.refresh_independent_tap(force=True)
        # Separate flag, separate ledger: this path never changes native
        # routing, strike observations, option lifecycles or broker intents.
        if (ROOT/'config/hilega-e08-native-shadow.enabled').is_file():
            try:
                from market_lab.hilega_e08_native_shadow_ledger_v1 import (
                    NativeShadowLedger, LEDGER, enabled as native_shadow_enabled)
                if native_shadow_enabled(ROOT):
                    from market_lab.hilega_e08_spot_trailing_v1 import configured_profile
                    from market_lab.hilega_e08_native_exit_candidate_v1 import configured_boundary_policy
                    self.native_e08 = NativeShadowLedger(ROOT / LEDGER, profile=configured_profile(ROOT),
                                                         boundary_policy=configured_boundary_policy(ROOT))
            except Exception as exc:
                self.native_e08_error = type(exc).__name__
                self.native_e08_failed = True
        if (ROOT/'config/hilega-e08-observation.enabled').is_file() and (ROOT/'config/hilega-e08-observation.enabled').read_bytes()==b'E08_OBSERVATION_ONLY_V1\n':
            try:
                from market_lab.hilega_e08_publisher_adapter_v1 import PublisherE08
                from market_lab.hilega_e08_spot_trailing_v1 import configured_profile, profile_config
                self.e08 = PublisherE08(ROOT/'data/live-observation/hilega-e08-v1',
                                        profile_config(configured_profile(ROOT)))
            except Exception as exc:
                self.e08_error = type(exc).__name__

    def e08_call(self, method, *args):
        if self.e08 is None: return
        try:
            getattr(self.e08, method)(*args)
        except Exception as exc:
            self.e08_error = type(exc).__name__
            try: self.e08.block('E08_OBSERVATION_ERROR')
            except Exception: pass

    def native_e08_call(self, method, *args):
        if self.native_e08 is None or self.native_e08_failed:
            return
        try:
            getattr(self.native_e08, method)(*args)
        except Exception as exc:
            self.native_e08_error = type(exc).__name__
            self.native_e08_failed = True
            try:
                self.native_e08.block('NATIVE_SHADOW_ERROR')
            except Exception:
                pass

    def independent_tap_call(self, method, *args):
        # The capture attachment cannot stop or delay native observation on
        # receiver loss. No logging/REST/disk I/O is added to this call.
        if self.independent_feed_tap is None:
            return
        try:
            getattr(self.independent_feed_tap, method)(*args)
        except Exception as exc:
            self.independent_feed_error = type(exc).__name__

    def save(self):
        atomic(self.state_path, self.state)

    def report(self, status, **extra):
        atomic(DATA/'collector-status.json', dict(timestamp=now().isoformat(), pid=os.getpid(),
               status=status, observation_only=True, execution_enabled=False,
               config_missing=self.missing, stream_connected=self.connected,
               cached_instruments=len(self.cache), dropped_feed_messages=self.drops,
               pending_entries=len(self.state['pending']), e08_shadow_attached=self.e08 is not None,
               e08_shadow_error=self.e08_error,
               e08_native_shadow_attached=self.native_e08 is not None and not self.native_e08_failed,
               e08_native_shadow_error=self.native_e08_error,
               e08_native_shadow_profile=(self.native_e08.profile if self.native_e08 is not None and not self.native_e08_failed else None),
               e08_native_boundary_policy=(self.native_e08.boundary_policy if self.native_e08 is not None and not self.native_e08_failed else None),
               e08_advisory_profile=(str(self.e08.observer.config.activation)+'/'+str(self.e08.observer.config.distance)
                   if self.e08 is not None else None),
               e08_independent_feed_capture=(self.independent_feed_tap.summary()
                   if self.independent_feed_tap is not None else None),
               e08_independent_feed_error=self.independent_feed_error, **extra))

    def prune(self):
        cutoff = now()-timedelta(hours=2)
        self.state['closes'] = {k:v for k,v in self.state['closes'].items() if stamp(k) >= cutoff}

    def emit(self, event):
        # Freeze before append. Replays reuse the exact event and event ID.
        eid = event['event_id']
        self.state['deliveries'].setdefault(eid, event)
        self.save()
        self.flush_deliveries()

    def flush_deliveries(self):
        for eid, event in list(self.state['deliveries'].items()):
            append(DATA/'input.jsonl', event)
            self.store.commit(event, {'integration_event_id': eid}, self.engine, now())
            del self.state['deliveries'][eid]
            self.save()

    def refresh_independent_tap(self, force=False):
        # Re-read only the capture marker, not strategy settings.
        t = time.monotonic()
        if not force and t < self.tap_refresh_at:
            return
        self.tap_refresh_at = t + 2
        try:
            from e08_independent_feed_tap import FeedTap, marker_session
            marker = ROOT/'config/hilega-e08-independent-feed.enabled'
            session = marker_session(marker.read_bytes(), now()) if marker.is_file() else None
            old = self.independent_feed_tap
            if old is not None and old.session == session and not old.closed:
                return
            if old is not None:
                self.independent_feed_tap = None
                old.close()
            if session is not None:
                self.tap_activated_at = now()
                self.independent_feed_tap = FeedTap(session=session)
            self.independent_feed_error = None
        except Exception as exc:
            self.independent_feed_error = type(exc).__name__
            # A malformed marker must never continue capture under a wrong day.
            old, self.independent_feed_tap = self.independent_feed_tap, None
            if old is not None:
                try: old.close()
                except Exception: pass

    def start_stream(self, generation):
        import upstox_client
        env = dotenv_values(ROOT/'.env')
        token = env.get('UPSTOX_ACCESS_TOKEN') or os.getenv('UPSTOX_ACCESS_TOKEN')
        if token:
            os.environ['UPSTOX_ACCESS_TOKEN'] = token
        if not token:
            raise ValueError('UPSTOX_ANALYTICS_TOKEN_MISSING')
        if hasattr(self,'rest'):
            self.rest.close()
        self.rest = httpx.Client(base_url='https://api.upstox.com',
                                 headers={'Authorization': 'Bearer '+token}, timeout=15)
        cfg = upstox_client.Configuration()
        cfg.access_token = token
        self.streamer = upstox_client.MarketDataStreamerV3(upstox_client.ApiClient(cfg), [], 'full')
        def message(value):
            with self.stream_lock:
                if not self.reconnect.accepts(generation):
                    return
                epoch = self.independent_stream_epoch
            try:
                self.messages.put_nowait((value, now(), epoch))
            except queue.Full:
                self.drops += 1
        self.streamer.on('message', message)
        self.streamer.on('open', lambda: self.stream_open(generation))
        self.streamer.on('close', lambda *args: self.stream_closed(generation))
        self.streamer.on('error', lambda *args: self.stream_closed(generation))
        # Exactly one retry owner; disable the SDK's independent retry loop.
        self.streamer.auto_reconnect(False)
        self.streamer.connect()

    def stream_open(self, generation):
        with self.stream_lock:
            if not self.reconnect.opened(generation):
                return
            self.independent_stream_epoch += 1
            self.connected = True
            self.subscribed = set()

    def stream_closed(self, generation):
        with self.stream_lock:
            if not self.reconnect.failed(generation):
                return
            self.connected = False
            self.independent_stream_epoch += 1
            self.e08_disconnect.set()
            # Existing E08 disconnect handlers remain authoritative.

    def retire_stream(self):
        old = self.streamer
        if old is None:
            return True
        feeder = getattr(old, 'feeder', None)
        if feeder is not None:
            ws = getattr(feeder, 'ws', None)
            if ws is not None and (getattr(ws, 'sock', None) is not None
                                   or getattr(ws, 'keep_running', False)):
                try:
                    old.disconnect()
                except Exception:
                    pass
                try:
                    ws.close()
                except Exception:
                    pass
                # A failed/slow close is not proof of retirement. Keep the
                # generation blocked until the old transport actually closes.
                current_ws = getattr(feeder, 'ws', None)
                if any(getattr(sock, 'sock', None) is not None or
                       getattr(sock, 'keep_running', False)
                       for sock in (ws, current_ws) if sock is not None):
                    return False
        self.streamer = None
        self.cache.clear()
        return True

    def maintain_stream(self):
        if self.missing:
            return
        with self.stream_lock:
            if self.reconnect.timed_out(now(), spot_expected=UNDERLYING in self.subscribed):
                self.stream_closed(self.reconnect.generation)
            due = self.reconnect.due()
        if not due or not self.retire_stream():
            return
        with self.stream_lock:
            generation = self.reconnect.begin()
        try:
            self.start_stream(generation)
        except Exception:
            self.stream_closed(generation)

    def drain(self):
        if self.independent_feed_tap is not None:
            self.independent_tap_call('status',now(),self.independent_stream_epoch,self.connected,self.drops)
        if self.e08_disconnect.is_set():
            self.e08_disconnect.clear()
            self.e08_call('block','SPOT_STREAM_DISCONNECTED')
            self.native_e08_call('block','SPOT_STREAM_DISCONNECTED')
        if self.drops != self.e08_seen_drops:
            self.e08_seen_drops = self.drops
            self.e08_call('block','SPOT_QUEUE_DROP')
            self.native_e08_call('block','SPOT_QUEUE_DROP')
        for _ in range(2048):
            try:
                raw = self.messages.get_nowait()
            except queue.Empty:
                break
            receipt = None
            message_epoch = None
            if isinstance(raw, tuple) and len(raw) == 3:
                raw, receipt, message_epoch = raw
            elif isinstance(raw, tuple) and len(raw) == 2:
                raw, receipt = raw
            if message_epoch is not None and message_epoch != self.independent_stream_epoch:
                continue
            message = json.loads(raw) if isinstance(raw, str) else raw
            if not isinstance(message, dict) or message.get('currentTs') is None:
                continue
            if message.get('type') not in ('live_feed', 0, 'live_feed_update', 1):
                continue
            at = datetime.fromtimestamp(float(message['currentTs'])/1000, timezone.utc)
            if at > now()+timedelta(seconds=1):
                continue
            for key, feed in (message.get('feeds') or {}).items():
                if key == UNDERLYING:
                    # A repeated stale LTP must not keep the watchdog alive.
                    ltpc = feed.get('ltpc') or (feed.get('fullFeed') or {}).get('indexFF', {}).get('ltpc') or {}
                    try:
                        exchange = datetime.fromtimestamp(float(ltpc['ltt'])/1000, timezone.utc)
                        fresh = 0 <= (now()-exchange).total_seconds() <= 5
                    except (ValueError, TypeError, KeyError, OverflowError, OSError):
                        fresh = False
                    with self.stream_lock:
                        if fresh and self.connected and message_epoch == self.independent_stream_epoch:
                            self.reconnect.fresh_spot(self.reconnect.generation)
                    if (self.independent_feed_tap is not None and receipt is not None
                            and receipt >= self.tap_activated_at):
                        self.independent_tap_call('spot',feed,receipt,now(),message_epoch,
                            self.independent_stream_epoch,self.connected,self.drops)
                    self.e08_call('tick',feed,now())
                    if self.e08_disconnect.is_set() or self.drops != self.e08_seen_drops:
                        self.native_e08_call('block','SPOT_STREAM_INTERRUPTED_DURING_DRAIN')
                    elif receipt is not None and self.connected:
                        self.native_e08_call('tick',feed,receipt,now())
                old = self.cache.get(key)
                if old and stamp(old['at']) > at:
                    continue
                body = feed_body(feed)
                if body:
                    self.cache[key] = dict(feed=feed, at=at.isoformat())

    def ensure_independent_spot_subscription(self):
        """Keep the capture-only index feed independent of policy evaluation."""
        if self.independent_feed_tap is None:
            return
        with self.stream_lock:
            if not self.connected or self.streamer is None or UNDERLYING in self.subscribed:
                return
            streamer = self.streamer
            epoch = self.independent_stream_epoch
        # The SDK may call a connection callback during subscription; never
        # hold the stream lock across the transport call.
        streamer.subscribe([UNDERLYING], 'full')
        with self.stream_lock:
            if (self.connected and self.streamer is streamer
                    and self.independent_stream_epoch == epoch):
                self.subscribed.add(UNDERLYING)

    def subscribe(self):
        if not self.connected:
            return
        keys = {c['instrument_key'] for p in self.state['pending'].values() for c in p.get('contracts', [])}
        for (raw,) in self.store.db.execute('SELECT frame FROM state WHERE is_open=1'):
            keys.update(r['instrument_key'] for r in json.loads(raw)['top5'])
        keys.update(display_keys(self))
        if (self.independent_feed_tap is not None or self.e08 is not None
                or (self.native_e08 is not None and not self.native_e08_failed)):
            keys.add(UNDERLYING)
        additions = keys-self.subscribed
        removed = self.subscribed-keys
        if additions:
            self.streamer.subscribe(sorted(additions), 'full')
        if removed:
            self.streamer.unsubscribe(sorted(removed))
            for key in removed:
                self.cache.pop(key, None)
        self.subscribed = keys

    def read_audit(self):
        if not AUDIT.exists():
            return
        with AUDIT.open('rb') as f:
            stat = os.fstat(f.fileno())
            identity = [stat.st_dev, stat.st_ino]
            if self.state.get('source_identity') not in (None, identity) or stat.st_size < self.state['offset']:
                raise ValueError('AUDIT_REPLACED_OR_TRUNCATED')
            self.state['source_identity'] = identity
            f.seek(self.state['offset'])
            for _ in range(500):
                line = f.readline(2*1024*1024+1)
                if len(line) > 2*1024*1024:
                    raise ValueError('AUDIT_RECORD_TOO_LARGE')
                if not line.endswith(b'\n'):
                    break
                row = json.loads(line)
                core = {k:v for k,v in row.items() if k != 'record_hash'}
                expected = hashlib.sha256(json.dumps(core, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str).encode()).hexdigest()
                if row.get('sequence') != self.state['sequence']+1 or row.get('previous_hash') != self.state['previous_hash'] or row.get('record_hash') != expected:
                    raise ValueError('AUDIT_CHAIN_INVALID')
                self.on_row(row)
                self.state.update(offset=f.tell(), sequence=row['sequence'], previous_hash=row['record_hash'])
            self.save()

    def on_row(self, row):
        from native_routing import on_row
        current=now()
        result=on_row(self, row, current=current)
        self.e08_call('audit',row,current,now())
        self.native_e08_call('audit',row,now(), self.connected and not self.e08_disconnect.is_set() and self.drops == self.e08_seen_drops)
        return result

    def request_exit(self, direction, at, reason):
        for pending in self.state['pending'].values():
            if pending['context']['direction'] == direction:
                pending['ended_before_selection'] = at
        exits = self.state.setdefault('exits', {})
        for oid, raw in self.store.db.execute('SELECT id,frame FROM state WHERE is_open=1'):
            if json.loads(raw)['signal'] == direction:
                exits[oid] = dict(requested_at=at, reason=reason)

    def prepare_entries(self):
        for oid, pending in list(self.state['pending'].items()):
            context = pending['context']
            age = (now()-stamp(context['signal_timestamp'])).total_seconds()
            if self.missing:
                self.emit(dict(type='SNAPSHOT', event_id=oid+'-ENTRY', observation_id=oid, context=context))
                del self.state['pending'][oid]
                self.save()
                continue
            if age < 0:
                continue
            if pending.get('ended_before_selection') or age > self.limits['max_signal_age_seconds']:
                context['observation_block_reason'] = ('STRATEGY_ENDED_BEFORE_SELECTION'
                    if pending.get('ended_before_selection') else 'STALE_SIGNAL_NO_RETROACTIVE_ENTRY')
                self.emit(dict(type='SNAPSHOT', event_id=oid+'-ENTRY', observation_id=oid, context=context))
                del self.state['pending'][oid]
                self.save()
                continue
            velocity, evidence = velocity_context(self.state['closes'], stamp(context['signal_timestamp']).astimezone(timezone.utc), context['direction'], self.raw['velocity'])
            context['velocity_confirmed'] = velocity
            context['velocity_evidence'] = evidence
            if not velocity:
                self.emit(dict(type='SNAPSHOT', event_id=oid+'-ENTRY', observation_id=oid, context=context))
                del self.state['pending'][oid]
                self.save()
                continue
            if 'contracts' not in pending:
                if time.monotonic()-self.catalog_at > 300:
                    response = self.rest.get('/v2/option/contract', params={'instrument_key': UNDERLYING})
                    response.raise_for_status()
                    body = response.json()
                    if body.get('status') != 'success':
                        raise ValueError('CONTRACT_CATALOG_REJECTED')
                    self.catalog, self.catalog_at = body['data'], time.monotonic()
                pending['contracts'] = manifest(self.catalog, context['spot'], context['direction'], now().astimezone(IST).date().isoformat())
                self.save()
                self.subscribe()
            keys = [c['instrument_key'] for c in pending['contracts']]
            if any(k not in self.cache for k in keys):
                continue
            if any(not 0 <= (now()-stamp(self.cache[k]['at'])).total_seconds() <= min(self.limits['max_quote_age_seconds'],self.limits['max_greeks_age_seconds']) for k in keys):
                continue
            scenario = self.raw['scenario']
            context.update(expected_move_points=scenario['expected_move_points'], holding_minutes=scenario['holding_minutes'],
                           iv_change_percentage_points=scenario['iv_change_percentage_points'],
                           invalidation_spot=context['spot']+(-1 if context['direction']=='BULLISH' else 1)*scenario['invalidation_distance_points'])
            metadata = []
            for contract in pending['contracts']:
                tick = self.cache[contract['instrument_key']]
                body = feed_body(tick['feed'])
                if body.get('iv') is None:
                    raise ValueError('FEED_IV_MISSING')
                iv = float(body['iv'])*(100 if self.raw['iv_unit']=='FRACTION' else 1)
                metadata.append(dict(contract, feed_tick_timestamp=tick['at'], iv_timestamp=tick['at'], iv=iv,
                                     theta_unit=self.limits['theta_unit'], vega_unit=self.limits['vega_unit']))
            self.emit(dict(type='SNAPSHOT', format='UPSTOX_V3_DECODED', event_id=oid+'-ENTRY', observation_id=oid,
                           context=context, contracts=metadata, source_audit_sequence=pending['audit_sequence'],
                           publisher_settings=self.raw,
                           payload=dict(currentTs=int(now().timestamp()*1000), feeds={k:self.cache[k]['feed'] for k in keys})))
            del self.state['pending'][oid]
            self.save()

    def marks(self):
        if time.monotonic()-self.last_mark < 5:
            return
        self.last_mark = time.monotonic()
        for oid, raw in list(self.store.db.execute('SELECT id,frame FROM state WHERE is_open=1')):
            frame = json.loads(raw)
            quotes = []
            for row in frame['top5']:
                tick = self.cache.get(row['instrument_key'])
                if not tick:
                    continue
                body = feed_body(tick['feed'])
                depth = body.get('firstDepth') or (body.get('marketLevel',{}).get('bidAskQuote') or [{}])[0]
                if all(k in depth for k in ('bidP','askP','bidQ')):
                    quotes.append(dict(instrument_key=row['instrument_key'], bid=depth['bidP'], ask=depth['askP'],
                                       bid_quantity=depth['bidQ'], quote_timestamp=tick['at'], price_evidence_source='RECORDED_FEED_UPDATE'))
            exit_info = self.state.setdefault('exits',{}).get(oid)
            kind = 'EXIT' if exit_info else 'MARK'
            event = dict(type=kind, event_id=oid+'-'+kind+'-'+fingerprint(quotes)[:24], observation_id=oid, quotes=quotes)
            if exit_info:
                event['strategy_exit'] = exit_info
            self.emit(event)

    def run(self):
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: setattr(self,'stopping',True))
        self.flush_deliveries()
        try:
            while not self.stopping:
                try:
                    self.refresh_independent_tap()
                    self.maintain_stream()
                    self.ensure_independent_spot_subscription()
                    self.drain()
                    publish_active_marks(self)
                    self.read_audit()
                    self.native_e08_call('sweep',now())
                    self.prepare_entries()
                    if self.streamer:
                        self.subscribe()
                        self.marks()
                    if time.monotonic()-self.last_report >= 5:
                        self.prune()
                        self.report('CONFIGURATION_REQUIRED' if self.missing else 'RUNNING')
                        self.last_report = time.monotonic()
                except Exception as exc:
                    self.native_e08_call('block','PUBLISHER_DATA_OR_ROUTING_ERROR')
                    # Never log tokens, authorized WebSocket URLs or SDK errors.
                    message = str(exc)
                    code = message if isinstance(exc,ValueError) and message.replace('_','').isalpha() and message.isupper() else None
                    self.report('DATA_OR_EVALUATION_ERROR', error_type=type(exc).__name__, reason=code)
                time.sleep(1)
        finally:
            if self.streamer:
                try: self.streamer.disconnect()
                except Exception: pass
            if hasattr(self,'rest'):
                self.rest.close()
            self.save()
            self.store.close()
            self.e08_call('close')
            if self.native_e08 is not None:
                try:
                    self.native_e08.block('PUBLISHER_STOPPED')
                except Exception:
                    pass
                try:
                    self.native_e08.close()
                except Exception:
                    pass
            if self.independent_feed_tap is not None:
                self.independent_tap_call('close')
            self.report('STOPPED')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT/'hilega_policy_live/config.json')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    raw, limits, missing = load_settings(args.config)
    if args.check:
        import importlib.util
        print(dumps(dict(status='READY_FOR_VM_VALIDATION' if not missing else 'CONFIGURATION_REQUIRED',
                         missing_inputs=missing, upstox_sdk_installed=importlib.util.find_spec('upstox_client') is not None,
                         observation_only=True, execution_enabled=False)))
        return
    DATA.mkdir(parents=True,exist_ok=True)
    with FileLock(str(DATA/'integration.lock'),timeout=0):
        Publisher(args.config).run()


if __name__ == '__main__':
    main()
