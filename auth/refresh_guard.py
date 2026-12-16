"""Bound retries for a single rejected JWT without penalizing users behind a shared IP."""
from collections import OrderedDict
from hashlib import sha256
from math import ceil
from time import monotonic


MAX_FAILURES = 5
WINDOW_SECONDS = 60
MAX_TRACKED_TOKENS = 4096


class InvalidRefreshes:
    # Called synchronously on each worker's event loop. Never store raw credentials.
    def __init__(self, clock=monotonic, capacity=MAX_TRACKED_TOKENS):
        self.clock = clock
        self.capacity = capacity
        self.entries = OrderedDict()

    def retry_after(self, token: str) -> int:
        key = sha256(token.encode()).digest()
        count, deadline = self.entries.get(key, (0, 0))
        return max(0, ceil(deadline - self.clock())) if count >= MAX_FAILURES else 0

    def record(self, token: str) -> bool:
        key = sha256(token.encode()).digest()
        now = self.clock()
        count, deadline = self.entries.pop(key, (0, 0))
        if now >= deadline:
            count, deadline = 0, now + WINDOW_SECONDS
        self.entries[key] = (count + 1, deadline)
        if len(self.entries) > self.capacity:
            self.entries.popitem(last=False)
        return count + 1 == MAX_FAILURES


invalid_refreshes = InvalidRefreshes()
