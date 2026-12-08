"""Daily caps on playlist requests: one per client IP and one for the whole site.

Each playlist costs a Gemini call (and an embedding with semantic search), so these caps
bound the bill. The Cloudflare Worker already limits bursts per IP per minute; it cannot
count over a day, so the daily caps live here.

The counters are in memory: right for the single instance the demo runs on. A restart
resets them, and with several instances each would count on its own.
"""

import threading
from datetime import datetime, timedelta, timezone


class LimitExceeded(Exception):
    def __init__(self, scope: str, retry_after: int):
        super().__init__(scope)
        self.scope = scope  # "ip" or "global"
        self.retry_after = retry_after  # seconds until the counters reset (UTC midnight)


class DailyLimiter:
    def __init__(self, per_ip: int, total: int):
        self.per_ip = per_ip
        self.total = total
        self._lock = threading.Lock()
        self._day = None
        self._by_ip: dict[str, int] = {}
        self._all = 0

    def reset(self) -> None:
        with self._lock:
            self._day, self._by_ip, self._all = None, {}, 0

    def hit(self, ip: str, now: datetime | None = None) -> None:
        """Count one request from `ip`, or raise LimitExceeded without counting it.

        A limit of 0 or less turns that cap off.
        """
        now = now or datetime.now(timezone.utc)
        with self._lock:
            if now.date() != self._day:
                self._day, self._by_ip, self._all = now.date(), {}, 0
            retry_after = _seconds_to_midnight(now)
            if self.total > 0 and self._all >= self.total:
                raise LimitExceeded("global", retry_after)
            if self.per_ip > 0 and self._by_ip.get(ip, 0) >= self.per_ip:
                raise LimitExceeded("ip", retry_after)
            self._by_ip[ip] = self._by_ip.get(ip, 0) + 1
            self._all += 1


def _seconds_to_midnight(now: datetime) -> int:
    midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
    return max(1, int((midnight - now).total_seconds()))
