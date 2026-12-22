"""
Lightweight thread-safe circuit breaker for flaky external APIs.

When an upstream host (e.g. Overpass, Open-Meteo Archive, Nominatim) fails or
times out ``failure_threshold`` consecutive times, the breaker opens for
``cooldown_seconds`` so subsequent requests fail fast in <1 ms instead of
stacking multi-second timeouts onto user requests.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Dict, Optional

logger = logging.getLogger("orion.circuit_breaker")

DEFAULT_FAILURE_THRESHOLD = 2
DEFAULT_COOLDOWN_SECONDS = 120.0


class CircuitBreakerRegistry:
    """In-memory per-service circuit breaker registry."""

    def __init__(
        self,
        failure_threshold: int = DEFAULT_FAILURE_THRESHOLD,
        cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
    ) -> None:
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self._lock = threading.Lock()
        self._failures: Dict[str, int] = {}
        self._open_until: Dict[str, float] = {}

    def is_open(self, name: str) -> bool:
        """Return True while ``name`` is in its open cooldown window."""
        now = time.monotonic()
        with self._lock:
            until = self._open_until.get(name)
            if until is None:
                return False
            if now >= until:
                self._open_until.pop(name, None)
                self._failures.pop(name, None)
                return False
            return True

    def record_success(self, name: str) -> None:
        """Clear failure count and close breaker for ``name``."""
        with self._lock:
            self._failures.pop(name, None)
            self._open_until.pop(name, None)

    def record_failure(self, name: str, cooldown_seconds: Optional[float] = None) -> bool:
        """Record a failure; return True if this call opened the breaker."""
        cd = self.cooldown_seconds if cooldown_seconds is None else cooldown_seconds
        with self._lock:
            count = self._failures.get(name, 0) + 1
            self._failures[name] = count
            if count >= self.failure_threshold:
                self._open_until[name] = time.monotonic() + cd
                logger.warning(
                    "Circuit breaker OPEN for %s (%d consecutive failures, cooldown=%.0fs)",
                    name,
                    count,
                    cd,
                )
                return True
            return False

    def reset(self, name: Optional[str] = None) -> None:
        """Reset one service or all services (useful in tests)."""
        with self._lock:
            if name is None:
                self._failures.clear()
                self._open_until.clear()
            else:
                self._failures.pop(name, None)
                self._open_until.pop(name, None)


breakers = CircuitBreakerRegistry()
