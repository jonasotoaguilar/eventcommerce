"""Observability: liveness, readiness, metrics, request id propagation."""

import asyncio
import logging
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app.app import create_app
from app.messaging_runtime import MessagingRuntime
from app.shared.observability import metrics
from app.shared.observability.middleware import REQUEST_ID_HEADER
from app.shared.observability.logging import JsonFormatter
from app.shared.messaging.consumer import ConsumerBinding, MessageConsumer


class _RuntimeDouble:
    def __init__(self, status: dict[str, bool]) -> None:
        self.start = AsyncMock()
        self.stop = AsyncMock()
        self._status = status

    def status(self) -> dict[str, bool]:
        return dict(self._status)


@pytest.fixture(autouse=True)
def _clean_metrics() -> None:
    metrics.reset()


class TestLiveness:
    def test_health_stays_a_liveness_answer(self) -> None:
        runtime = _RuntimeDouble({"scheduler": True, "publisher": True})
        with patch("app.app.create_messaging_runtime", return_value=runtime):
            with TestClient(create_app()) as client:
                response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"


class TestReadiness:
    def test_ready_when_database_and_messaging_are_up(self) -> None:
        runtime = _RuntimeDouble(
            {"scheduler": True, "publisher": True, "consumer": True}
        )
        with patch("app.app.create_messaging_runtime", return_value=runtime):
            with TestClient(create_app()) as client:
                response = client.get("/ready")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ready"
        assert body["checks"]["database"] is True
        assert body["checks"]["messaging.consumer"] is True

    def test_not_ready_when_messaging_is_down(self) -> None:
        runtime = _RuntimeDouble(
            {"scheduler": True, "publisher": False, "consumer": False}
        )
        with patch("app.app.create_messaging_runtime", return_value=runtime):
            with TestClient(create_app()) as client:
                response = client.get("/ready")
        assert response.status_code == 503
        body = response.json()
        assert body["status"] == "not_ready"
        assert body["checks"]["messaging.publisher"] is False


class TestMetricsEndpoint:
    def test_metrics_exposes_http_counters(self) -> None:
        runtime = _RuntimeDouble({"scheduler": True})
        with patch("app.app.create_messaging_runtime", return_value=runtime):
            with TestClient(create_app()) as client:
                client.get("/health")
                response = client.get("/metrics")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/plain")
        assert 'http_requests_total{method="GET",status_class="2xx"}' in response.text


class TestRequestId:
    def test_response_carries_a_minted_request_id(self) -> None:
        runtime = _RuntimeDouble({"scheduler": True})
        with patch("app.app.create_messaging_runtime", return_value=runtime):
            with TestClient(create_app()) as client:
                response = client.get("/health")
        assert response.headers[REQUEST_ID_HEADER]

    def test_provided_request_id_is_echoed(self) -> None:
        runtime = _RuntimeDouble({"scheduler": True})
        with patch("app.app.create_messaging_runtime", return_value=runtime):
            with TestClient(create_app()) as client:
                response = client.get(
                    "/health", headers={REQUEST_ID_HEADER: "req-abc-123"}
                )
        assert response.headers[REQUEST_ID_HEADER] == "req-abc-123"

    def test_json_formatter_attaches_the_request_id(self) -> None:
        from app.shared.observability.middleware import _request_id

        record = logging.LogRecord(
            name="app.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="hello",
            args=(),
            exc_info=None,
        )
        token = _request_id.set("req-in-log")
        try:
            rendered = JsonFormatter().format(record)
        finally:
            _request_id.reset(token)
        assert '"request_id": "req-in-log"' in rendered
        assert '"message": "hello"' in rendered


def _session_factory() -> Any:
    session = AsyncMock()
    begin = AsyncMock()
    begin.__aenter__ = AsyncMock(return_value=None)
    begin.__aexit__ = AsyncMock(return_value=None)
    session.begin = AsyncMock(return_value=begin)
    context = AsyncMock()
    context.__aenter__ = AsyncMock(return_value=session)
    context.__aexit__ = AsyncMock(return_value=None)
    return lambda: context


class TestConsumerMetrics:
    @pytest.mark.asyncio
    async def test_dead_letter_and_failure_counters(self) -> None:
        handler = AsyncMock(side_effect=RuntimeError("boom"))
        consumer = MessageConsumer(
            "amqp://x/",
            [
                ConsumerBinding(
                    "inventory.order_created",
                    ("OrderCreated",),
                    "inv",
                    lambda _s: handler,
                )
            ],
            _session_factory(),
            max_attempts=1,
        )
        connection = AsyncMock()
        channel = AsyncMock()
        connection.channel.return_value = channel
        channel.declare_exchange.side_effect = [AsyncMock(), AsyncMock()]
        channel.declare_queue.return_value = AsyncMock()
        with patch(
            "app.shared.messaging.consumer.aio_pika.connect", return_value=connection
        ):
            await consumer.connect()

        message = AsyncMock()
        message.message_id = "evt-1"
        message.headers = {"event_type": "OrderCreated", "aggregate_id": "agg-1"}
        message.routing_key = "inventory.order_created"
        message.body = b'{"k":"v"}'

        await consumer._handle_message(message)

        rendered = metrics.render()
        assert (
            'consumer_handler_failures_total{queue="inventory.order_created"} 1'
            in rendered
        )
        assert (
            'consumer_dead_lettered_total{queue="inventory.order_created"} 1'
            in rendered
        )


class TestRuntimeStatus:
    @pytest.mark.asyncio
    async def test_status_reports_components_that_are_connected(self) -> None:
        class _Publisher:
            async def connect(self) -> None:
                return

            async def wait_closed(self) -> None:
                await asyncio.Event().wait()

            async def close(self) -> None:
                return

        worker = AsyncMock()
        worker.run_once = AsyncMock(return_value=0)
        runtime = MessagingRuntime(_Publisher(), None, worker, 0.05, 10)
        await runtime.start()
        for _ in range(50):
            if runtime.status()["publisher"]:
                break
            await asyncio.sleep(0.01)
        assert runtime.status() == {
            "scheduler": True,
            "publisher": True,
            "consumer": True,
        }
        await runtime.stop()
        assert runtime.status()["publisher"] is False

    @pytest.mark.asyncio
    async def test_status_reports_a_component_that_cannot_connect(self) -> None:
        class _Broken:
            async def connect(self) -> None:
                raise RuntimeError("down")

            async def close(self) -> None:
                return

        worker = AsyncMock()
        worker.run_once = AsyncMock(return_value=0)
        runtime = MessagingRuntime(
            _Broken(),
            None,
            worker,
            0.05,
            10,
            sleep=_quick,
            jitter=lambda lo, hi: 0.0,
        )
        await runtime.start()
        await asyncio.sleep(0.02)
        assert runtime.status()["publisher"] is False
        await runtime.stop()


async def _quick(_: float) -> None:
    await asyncio.sleep(0.001)
