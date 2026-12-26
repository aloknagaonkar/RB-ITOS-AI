"""Bounded, monotonic reconnect schedule; no broker/order dependencies."""
from datetime import time
from zoneinfo import ZoneInfo

DELAYS = (1, 2, 5, 15)
IST = ZoneInfo("Asia/Kolkata")


class ReconnectPolicy:
    def __init__(self, clock, handshake_timeout=15, spot_timeout=15):
        self.clock = clock
        self.handshake_timeout = handshake_timeout
        self.spot_timeout = spot_timeout
        self.generation = 0
        self.failures = 0
        self.phase = "WAITING"
        self.deadline = clock()
        self.last_spot = None
        self.opened_at = None
        self.spot_expected_since = None

    def due(self):
        return self.phase == "WAITING" and self.clock() >= self.deadline

    def begin(self):
        if not self.due():
            raise RuntimeError("RECONNECT_NOT_DUE")
        self.generation += 1
        self.phase = "CONNECTING"
        self.deadline = self.clock() + self.handshake_timeout
        return self.generation

    def opened(self, generation):
        if generation != self.generation or self.phase != "CONNECTING":
            return False
        self.phase = "OPEN"
        self.opened_at = self.clock()
        self.last_spot = None
        self.spot_expected_since = None
        return True

    def fresh_spot(self, generation):
        if generation == self.generation and self.phase == "OPEN":
            self.last_spot = self.clock()
            # Reset backoff only after receiving actual spot traffic.
            self.failures = 0
            return True
        return False

    def failed(self, generation):
        if generation != self.generation or self.phase not in ("OPEN", "CONNECTING"):
            return False
        delay = DELAYS[min(self.failures, len(DELAYS) - 1)]
        self.failures = min(self.failures + 1, len(DELAYS) - 1)
        self.phase = "WAITING"
        self.deadline = self.clock() + delay
        return True

    def timed_out(self, wall, *, spot_expected=True):
        now = self.clock()
        if self.phase == "CONNECTING":
            return now >= self.deadline
        local = wall.astimezone(IST)
        if self.phase == "OPEN" and spot_expected and local.weekday() < 5 and time(9, 15) <= local.time() < time(15, 30):
            # A pre-open connection gets a full grace interval at market open.
            if self.spot_expected_since is None:
                self.spot_expected_since = now
            last = max(self.spot_expected_since,
                       self.last_spot if self.last_spot is not None else self.opened_at)
            return now - last >= self.spot_timeout
        self.spot_expected_since = None
        return False

    def accepts(self, generation):
        return generation == self.generation and self.phase == "OPEN"
