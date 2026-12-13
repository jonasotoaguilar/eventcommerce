"""Dead-letter handling: bounded redelivery, then a durable parking lot.

``PRD.md`` ``## Future``: "Saga orchestration and dead-letter handling." A
delivery that keeps failing must stop bouncing: the consumer republishes it with
a bumped attempt header until the configured bound, then parks it on the
dead-letter exchange so an operator can inspect and replay it.
"""

import json
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest

from app.shared.messaging.consumer import (
    ATTEMPT_HEADER,
    LAST_ERROR_HEADER,
    ConsumerBinding,
    MessageConsumer,
)


def _handler() -> tuple[MagicMock, AsyncMock]:
    handler = AsyncMock()
    return MagicMock(return_value=handler), handler


def _msg(body: Any = b'{"k":"v"}', et: str = "OrderCreated", headers=None) -> Any:
    m = AsyncMock()
    m.body = body
    m.message_id = str(uuid4())
    m.routing_key = et
    m.headers = (
        headers if headers is not None else {"event_type": et, "aggregate_id": "agg-1"}
    )
    m.ack = AsyncMock()
    m.nack = AsyncMock()
    return m


def _session_factory() -> MagicMock:
    session = MagicMock()
    begin = AsyncMock()
    begin.__aenter__ = AsyncMock(return_value=None)
    begin.__aexit__ = AsyncMock(return_value=None)
    session.begin = MagicMock(return_value=begin)
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=session)
    cm.__aexit__ = AsyncMock(return_value=None)
    factory = MagicMock(return_value=cm)
    return factory


async def _connected(
    consumer: MessageConsumer,
) -> tuple[AsyncMock, AsyncMock]:
    exchange = AsyncMock()
    dead_letter_exchange = AsyncMock()
    with patch("app.shared.messaging.consumer.aio_pika.connect") as connect:
        connection = AsyncMock()
        channel = AsyncMock()
        queue = AsyncMock()
        connection.channel.return_value = channel
        channel.declare_exchange.side_effect = [exchange, dead_letter_exchange]
        channel.declare_queue.return_value = queue
        connect.return_value = connection
        await consumer.connect()
    return exchange, dead_letter_exchange


def _consumer(handler_factory: MagicMock, max_attempts: int = 3) -> MessageConsumer:
    return MessageConsumer(
        "amqp://x/",
        [
            ConsumerBinding(
                "inventory.order_created", ("OrderCreated",), "inv", handler_factory
            )
        ],
        _session_factory(),
        max_attempts=max_attempts,
    )


class TestBoundedRedelivery:
    @pytest.mark.asyncio
    async def test_failure_below_bound_republishes_with_a_bumped_attempt(
        self,
    ) -> None:
        factory, handler = _handler()
        handler.side_effect = RuntimeError("boom")
        consumer = _consumer(factory, max_attempts=3)
        exchange, dead_letter_exchange = await _connected(consumer)
        message = _msg()

        await consumer._handle_message(message)

        dead_letter_exchange.publish.assert_not_awaited()
        exchange.publish.assert_awaited_once()
        published = exchange.publish.await_args
        assert published is not None
        assert published.kwargs["routing_key"] == "OrderCreated"
        headers = published.args[0].headers
        assert headers[ATTEMPT_HEADER] == 1
        assert "boom" in headers[LAST_ERROR_HEADER]
        assert headers["event_type"] == "OrderCreated"
        message.ack.assert_awaited_once()
        message.nack.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_failure_at_bound_is_parked_on_the_dead_letter_exchange(
        self, caplog
    ) -> None:
        factory, handler = _handler()
        handler.side_effect = RuntimeError("boom")
        consumer = _consumer(factory, max_attempts=3)
        exchange, dead_letter_exchange = await _connected(consumer)
        message = _msg(
            headers={
                "event_type": "OrderCreated",
                "aggregate_id": "a1",
                ATTEMPT_HEADER: 2,
            }
        )

        with caplog.at_level(logging.ERROR, logger="app.shared.messaging.consumer"):
            await consumer._handle_message(message)

        exchange.publish.assert_not_awaited()
        dead_letter_exchange.publish.assert_awaited_once()
        parked = dead_letter_exchange.publish.await_args
        assert parked is not None
        assert parked.kwargs["routing_key"] == "inventory.order_created"
        headers = parked.args[0].headers
        assert headers[ATTEMPT_HEADER] == 3
        assert parked.args[0].message_id == message.message_id
        assert "boom" in headers[LAST_ERROR_HEADER]
        message.ack.assert_awaited_once()
        assert "consumer_dead_lettered" in caplog.text

    @pytest.mark.asyncio
    async def test_unpublishable_dead_letter_requeues_instead_of_dropping(
        self,
    ) -> None:
        factory, handler = _handler()
        handler.side_effect = RuntimeError("boom")
        consumer = _consumer(factory, max_attempts=1)
        _, dead_letter_exchange = await _connected(consumer)
        dead_letter_exchange.publish.side_effect = RuntimeError("broker gone")
        message = _msg()

        await consumer._handle_message(message)

        message.nack.assert_awaited_once_with(requeue=True)
        message.ack.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_malformed_payload_is_parked_not_dropped(self) -> None:
        factory, _ = _handler()
        consumer = _consumer(factory, max_attempts=3)
        _, dead_letter_exchange = await _connected(consumer)
        message = _msg(body=b"not-json")

        await consumer._handle_message(message)

        dead_letter_exchange.publish.assert_awaited_once()
        parked = dead_letter_exchange.publish.await_args
        assert parked is not None
        assert parked.kwargs["routing_key"] == "inventory.order_created"
        assert "malformed payload" == parked.args[0].headers[LAST_ERROR_HEADER]
        message.ack.assert_awaited_once()


class TestDeadLetterTopology:
    @pytest.mark.asyncio
    async def test_connect_declares_a_durable_queue_parked_per_binding(self) -> None:
        factory, _ = _handler()
        consumer = MessageConsumer(
            "amqp://x/",
            [
                ConsumerBinding(
                    "inventory.order_created", ("OrderCreated",), "inv", factory
                ),
                ConsumerBinding(
                    "orders.inventory_result",
                    ("InventoryReserved", "InventoryRejected"),
                    "orders",
                    factory,
                ),
            ],
            _session_factory(),
        )
        with patch("app.shared.messaging.consumer.aio_pika.connect") as connect:
            connection = AsyncMock()
            channel = AsyncMock()
            queue = AsyncMock()
            connection.channel.return_value = channel
            channel.declare_exchange.return_value = AsyncMock()
            channel.declare_queue.return_value = queue
            connect.return_value = connection

            await consumer.connect()

            declared = [c.args[0] for c in channel.declare_queue.await_args_list]
            assert "inventory.order_created.dead" in declared
            assert "orders.inventory_result.dead" in declared
            exchange_calls = [
                c.args[0] for c in channel.declare_exchange.await_args_list
            ]
            assert "order.events" in exchange_calls
            assert "order.events.dlx" in exchange_calls

    def test_rejects_a_zero_attempt_bound(self) -> None:
        factory, _ = _handler()
        with pytest.raises(ValueError):
            MessageConsumer(
                "amqp://x/",
                [ConsumerBinding("q", ("OrderCreated",), "c", factory)],
                _session_factory(),
                max_attempts=0,
            )

    def test_rejects_an_empty_dead_letter_exchange(self) -> None:
        factory, _ = _handler()
        with pytest.raises(ValueError):
            MessageConsumer(
                "amqp://x/",
                [ConsumerBinding("q", ("OrderCreated",), "c", factory)],
                _session_factory(),
                dead_letter_exchange="",
            )


class TestPayloadIsNotLogged:
    @pytest.mark.asyncio
    async def test_parked_message_headers_carry_no_payload(self) -> None:
        factory, handler = _handler()
        handler.side_effect = RuntimeError("boom")
        consumer = _consumer(factory, max_attempts=1)
        _, dead_letter_exchange = await _connected(consumer)
        message = _msg(body=json.dumps({"customer_id": "cus_secret_123"}).encode())

        await consumer._handle_message(message)

        parked = dead_letter_exchange.publish.await_args
        assert parked is not None
        assert "cus_secret_123" not in json.dumps(parked.args[0].headers)


class TestUnreadableHeaders:
    @pytest.mark.asyncio
    async def test_known_event_type_parks_under_its_binding_queue(self) -> None:
        factory, _ = _handler()
        consumer = _consumer(factory, max_attempts=3)
        _, dead_letter_exchange = await _connected(consumer)
        message = _msg(headers={"event_type": "OrderCreated"})

        await consumer._handle_message(message)

        dead_letter_exchange.publish.assert_awaited_once()
        parked = dead_letter_exchange.publish.await_args
        assert parked is not None
        assert parked.kwargs["routing_key"] == "inventory.order_created"
        message.ack.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_unreadable_event_type_parks_on_the_fallback_queue(self) -> None:
        factory, _ = _handler()
        consumer = _consumer(factory, max_attempts=3)
        _, dead_letter_exchange = await _connected(consumer)
        message = _msg(headers={})

        await consumer._handle_message(message)

        dead_letter_exchange.publish.assert_awaited_once()
        parked = dead_letter_exchange.publish.await_args
        assert parked is not None
        assert parked.kwargs["routing_key"] == "order.events.unroutable"
        message.ack.assert_awaited_once()
