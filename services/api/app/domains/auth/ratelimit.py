import time
from collections import defaultdict, deque


class AttemptLimiter:
    """In-memory sliding window. Per process: with several workers/replicas move this to Redis."""

    def __init__(self, max_attempts: int, window_seconds: int):
        self.max = max_attempts
        self.window = window_seconds
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self.hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        if not q:
            self.hits.pop(key, None)
            return deque()
        return q

    def blocked(self, key: str, now: float | None = None) -> bool:
        return len(self._prune(key, now or time.monotonic())) >= self.max

    def record(self, key: str, now: float | None = None) -> None:
        now = now or time.monotonic()
        self._prune(key, now)
        self.hits[key].append(now)

    def reset(self, key: str) -> None:
        self.hits.pop(key, None)


login_limiter = AttemptLimiter(max_attempts=8, window_seconds=15 * 60)
forgot_limiter = AttemptLimiter(max_attempts=5, window_seconds=15 * 60)
register_limiter = AttemptLimiter(max_attempts=10, window_seconds=60 * 60)
mfa_limiter = AttemptLimiter(max_attempts=5, window_seconds=15 * 60)
resend_limiter = AttemptLimiter(max_attempts=3, window_seconds=60 * 60)
invite_limiter = AttemptLimiter(max_attempts=30, window_seconds=60 * 60)
refresh_limiter = AttemptLimiter(max_attempts=60, window_seconds=60)
