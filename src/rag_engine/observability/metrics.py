"""In-process request metrics exposed at ``/api/v1/metrics``.

Counters live in memory and reset on restart. Nothing is sent to external services.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from typing import Any


class RequestMetrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[tuple[str, str, int], int] = defaultdict(int)
        self._latency: dict[tuple[str, str], list[float]] = defaultdict(list)

    def record(self, method: str, route: str, status: int, latency_ms: float) -> None:
        with self._lock:
            self._counts[(method, route, status)] += 1
            samples = self._latency[(method, route)]
            samples.append(latency_ms)
            if len(samples) > 2048:  # keep a bounded window of recent samples
                del samples[:1024]

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            routes: dict[str, dict[str, Any]] = {}
            for (method, route, status), count in sorted(self._counts.items()):
                entry = routes.setdefault(f"{method} {route}", {"responses": {}, "latency_ms": {}})
                entry["responses"][str(status)] = count
            for (method, route), samples in self._latency.items():
                ordered = sorted(samples)
                routes[f"{method} {route}"]["latency_ms"] = {
                    "window": len(ordered),
                    "p50": round(ordered[len(ordered) // 2], 3),
                    "p95": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))], 3),
                }
        return {"routes": routes}
