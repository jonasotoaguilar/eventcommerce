"""Minimal in-process counters rendered in the Prometheus text format.

No client library and no background exporter: ``/metrics`` is scraped, so the
process only has to keep its counters and render them. Labels are sorted so the
output is stable between scrapes.
"""

import threading
from typing import Any

_LOCK = threading.Lock()
_counters: dict[str, dict[tuple[tuple[str, str], ...], float]] = {}


def increment(
    name: str,
    labels: dict[str, Any] | None = None,
    amount: float = 1.0,
) -> None:
    key = tuple(sorted((str(k), str(v)) for k, v in (labels or {}).items()))
    with _LOCK:
        series = _counters.setdefault(name, {})
        series[key] = series.get(key, 0.0) + amount


def value(name: str, labels: dict[str, Any] | None = None) -> float:
    key = tuple(sorted((str(k), str(v)) for k, v in (labels or {}).items()))
    with _LOCK:
        return _counters.get(name, {}).get(key, 0.0)


def render() -> str:
    lines: list[str] = []
    with _LOCK:
        snapshot = {name: dict(series) for name, series in sorted(_counters.items())}
    for name, series in snapshot.items():
        for key in sorted(series):
            rendered = ",".join(f'{k}="{_escape(v)}"' for k, v in key)
            suffix = f"{{{rendered}}}" if rendered else ""
            lines.append(f"{name}{suffix} {series[key]:g}")
    return "\n".join(lines) + ("\n" if lines else "")


def reset() -> None:
    with _LOCK:
        _counters.clear()


def _escape(raw: str) -> str:
    return raw.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
