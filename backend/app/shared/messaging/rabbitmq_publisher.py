"""RabbitMQ publisher implementation using aio-pika."""

import json
import logging
from typing import Any

import aio_pika
from aio_pika import DeliveryMode

from app.shared.messaging.outbox_repository import OutboxEvent

logger = logging.getLogger(__name__)


class RabbitMQPublisher:
    def __init__(self, amqp_url: str, exchange_name: str = "order.events") -> None:
        self._amqp_url = amqp_url
        self._exchange_name = exchange_name
        self._connection: Any = None
        self._channel: Any = None
        self._exchange: Any = None

    async def connect(self) -> None:
        # Plain connection: ``connect_robust`` leaves a reconnect supervisor task
        # behind that outlives shutdown (issue #119). ``MessagingRuntime`` supervises
        # reconnection through ``wait_closed`` instead, so every task it owns is
        # cancelled and awaited before ``stop()`` returns.
        self._connection = await aio_pika.connect(self._amqp_url)
        self._channel = await self._connection.channel()
        self._exchange = await self._channel.declare_exchange(
            self._exchange_name, aio_pika.ExchangeType.TOPIC, durable=True
        )

    async def publish(self, event: OutboxEvent) -> None:
        if self._exchange is None:
            raise RuntimeError("Publisher not connected. Call connect() first.")
        message = aio_pika.Message(
            body=json.dumps(event.payload).encode(),
            content_type="application/json",
            delivery_mode=DeliveryMode.PERSISTENT,
            message_id=str(event.id),
            headers={
                "event_type": event.event_type,
                "aggregate_id": event.aggregate_id,
            },
        )
        await self._exchange.publish(message, routing_key=event.event_type)
        logger.info(
            "rabbitmq_publish event_id=%s event_type=%s aggregate_id=%s",
            event.id,
            event.event_type,
            event.aggregate_id,
        )

    async def wait_closed(self) -> None:
        """Resolve when the broker drops the connection, so the owner can reconnect."""
        connection = self._connection
        if connection is None:
            return
        closed = getattr(connection, "closed", None)
        if closed is None:
            return
        await closed

    async def close(self) -> None:
        connection, self._connection = self._connection, None
        self._channel = None
        self._exchange = None
        if connection is not None and not connection.is_closed:
            await connection.close()
