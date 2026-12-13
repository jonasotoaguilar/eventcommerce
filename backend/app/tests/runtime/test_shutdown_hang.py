"""Issue #119 — shutdown must finish even when the broker is reachable.

``connect_robust`` keeps an internal reconnect supervisor running, so shutting
down the app with a live broker left pending tasks behind and the event loop
never finished: backend CI hit its 15-minute timeout on most runs. The runtime
now owns reconnection through ``wait_closed`` and cancels every task it created,
so teardown is bounded.
"""

import asyncio
import os
import threading
import time
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.app import create_app
from app.messaging_runtime import MessagingRuntime

TEARDOWN_DEADLINE_SECONDS = 20.0
BOUNDED_SHUTDOWN_SECONDS = 15.0


def _broker_enabled() -> bool:
    return os.getenv("EVENTCOMMERCE_RUN_RABBITMQ_INTEGRATION") == "1"


def _running_tasks() -> set[asyncio.Task]:
    return {t for t in asyncio.all_tasks() if t is not asyncio.current_task()}


class _NeverCompletes:
    """Component whose every await hangs: shutdown must not inherit that."""

    async def connect(self) -> None:
        return

    async def wait_closed(self) -> None:
        await asyncio.Event().wait()

    async def close(self) -> None:
        await asyncio.Event().wait()


class _FlakyPublisher:
    """Connects, then loses the broker once, then stays connected."""

    def __init__(self) -> None:
        self.connects = 0
        self._lost = asyncio.Event()

    async def connect(self) -> None:
        self.connects += 1

    async def wait_closed(self) -> None:
        if self.connects == 1:
            self._lost.set()
            return
        await asyncio.Event().wait()

    async def close(self) -> None:
        return


def _worker() -> AsyncMock:
    worker = AsyncMock()
    worker.run_once = AsyncMock(return_value=0)
    return worker


def test_app_teardown_completes_with_reachable_broker() -> None:
    """The #119 regression: teardown of the running app must return."""
    if not _broker_enabled():
        pytest.skip("gated: set EVENTCOMMERCE_RUN_RABBITMQ_INTEGRATION=1")

    app = create_app()
    outcome: dict[str, object] = {}

    def _serve() -> None:
        started = time.monotonic()
        try:
            with TestClient(app) as client:
                outcome["status"] = client.get("/health").status_code
        except BaseException as exc:  # noqa: BLE001 - report, never mask
            outcome["error"] = repr(exc)
        outcome["elapsed"] = time.monotonic() - started

    probe = threading.Thread(target=_serve, name="teardown-probe", daemon=True)
    probe.start()
    probe.join(timeout=TEARDOWN_DEADLINE_SECONDS)

    assert not probe.is_alive(), (
        f"app teardown still running after {TEARDOWN_DEADLINE_SECONDS}s: "
        "shutdown is not bounded (issue #119)"
    )
    assert "error" not in outcome, outcome.get("error")
    assert outcome["status"] == 200
    assert float(outcome["elapsed"]) < BOUNDED_SHUTDOWN_SECONDS  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_stop_is_bounded_when_component_close_hangs() -> None:
    runtime = MessagingRuntime(
        _NeverCompletes(),
        None,
        _worker(),
        0.05,
        10,
        task_timeout=0.05,
        close_timeout=0.05,
    )
    await runtime.start()
    started = time.monotonic()
    await asyncio.wait_for(runtime.stop(), timeout=5.0)
    assert time.monotonic() - started < 5.0
    assert runtime._stopped is True


@pytest.mark.asyncio
async def test_stop_leaves_no_runtime_task_running() -> None:
    before = _running_tasks()
    runtime = MessagingRuntime(
        _NeverCompletes(),
        None,
        _worker(),
        0.05,
        10,
        task_timeout=0.05,
        close_timeout=0.05,
    )
    await runtime.start()
    await asyncio.sleep(0.01)
    await asyncio.wait_for(runtime.stop(), timeout=5.0)
    await asyncio.sleep(0.01)
    assert _running_tasks() - before == set()


@pytest.mark.asyncio
async def test_reconnects_after_the_broker_drops() -> None:
    publisher = _FlakyPublisher()
    runtime = MessagingRuntime(
        publisher,
        None,
        _worker(),
        0.05,
        10,
        sleep=_instant_sleep,
        jitter=lambda lo, hi: 0.0,
    )
    await runtime.start()
    for _ in range(100):
        if publisher._lost.is_set() and publisher.connects >= 2:
            break
        await asyncio.sleep(0.01)
    assert publisher._lost.is_set(), "supervisor never noticed the dropped connection"
    assert publisher.connects >= 2, "supervisor did not reconnect after the drop"
    await asyncio.wait_for(runtime.stop(), timeout=5.0)


async def _instant_sleep(_: float) -> None:
    await asyncio.sleep(0)
