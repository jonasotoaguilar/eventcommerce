import json
import logging
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Sequence

import aio_pika
from aio_pika import DeliveryMode
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.shared.observability.metrics import increment

logger = logging.getLogger(__name__)

ATTEMPT_HEADER = "x-attempts"
LAST_ERROR_HEADER = "x-last-error"
UNROUTABLE_QUEUE = "order.events.unroutable"
_MAX_ERROR_CHARS = 500


@dataclass(frozen=True)
class ConsumerBinding:
    queue: str
    event_types: tuple[str, ...]
    consumer_name: str
    handler_factory: Callable[[AsyncSession], Callable[..., Awaitable[Any]]]

    def __post_init__(self) -> None:
        if not self.queue:
            raise ValueError("queue must not be empty")
        if not self.event_types:
            raise ValueError("event_types must not be empty")
        if not self.consumer_name:
            raise ValueError("consumer_name must not be empty")
        if not callable(self.handler_factory):
            raise ValueError("handler_factory must be callable")


class MessageConsumer:
    def __init__(
        self,
        amqp_url: str,
        bindings: Sequence[ConsumerBinding],
        session_factory: async_sessionmaker[AsyncSession],
        exchange_name: str = "order.events",
        dead_letter_exchange: str = "order.events.dlx",
        max_attempts: int = 5,
    ) -> None:
        if not bindings:
            raise ValueError("at least one binding is required")
        if not dead_letter_exchange:
            raise ValueError("dead_letter_exchange must not be empty")
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        seen_q: set[str] = set()
        seen_t: set[str] = set()
        for b in bindings:
            if b.queue in seen_q:
                raise ValueError(f"duplicate queue: {b.queue}")
            seen_q.add(b.queue)
            for et in b.event_types:
                if et in seen_t:
                    raise ValueError(f"duplicate event_type: {et}")
                seen_t.add(et)
        self._amqp_url = amqp_url
        self._exchange_name = exchange_name
        self._dead_letter_exchange_name = dead_letter_exchange
        self._max_attempts = max_attempts
        self._bindings = list(bindings)
        self._session_factory = session_factory
        self._event_map: dict[str, ConsumerBinding] = {}
        for b in self._bindings:
            for et in b.event_types:
                self._event_map[et] = b
        self._connection: Any = None
        self._channel: Any = None
        self._exchange: Any = None
        self._dead_letter_exchange: Any = None
        self._unroutable_queue: Any = None
        self._queues: list[Any] = []

    async def connect(self) -> None:
        # A plain connection, not ``connect_robust``: the robust variant owns an
        # internal reconnect supervisor task that survives shutdown and keeps the
        # event loop from finishing (issue #119). Reconnection is instead owned by
        # ``MessagingRuntime``, which supervises ``connect``/``wait_closed`` and can
        # cancel and await every task it creates.
        self._connection = await aio_pika.connect(self._amqp_url)
        self._channel = await self._connection.channel()
        await self._channel.set_qos(prefetch_count=1)
        self._exchange = await self._channel.declare_exchange(
            self._exchange_name, aio_pika.ExchangeType.TOPIC, durable=True
        )
        self._queues = []
        for b in self._bindings:
            q = await self._channel.declare_queue(b.queue, durable=True)
            for rk in b.event_types:
                await q.bind(self._exchange, routing_key=rk)
            self._queues.append(q)
        # A parking lot per binding: a delivery that cannot succeed must land
        # somewhere durable instead of being requeued forever.
        self._dead_letter_exchange = await self._channel.declare_exchange(
            self._dead_letter_exchange_name, aio_pika.ExchangeType.DIRECT, durable=True
        )
        for b in self._bindings:
            dead = await self._channel.declare_queue(f"{b.queue}.dead", durable=True)
            await dead.bind(self._dead_letter_exchange, routing_key=b.queue)
        # A delivery whose headers cannot be read has no binding to park under,
        # and the dead-letter exchange would drop it unmatched. One durable
        # fallback keeps it recoverable instead.
        self._unroutable_queue = await self._channel.declare_queue(
            UNROUTABLE_QUEUE, durable=True
        )
        await self._unroutable_queue.bind(
            self._dead_letter_exchange, routing_key=UNROUTABLE_QUEUE
        )

    async def start(self) -> None:
        if not self._queues:
            raise RuntimeError("consumer not connected: call connect() first")
        for q in self._queues:
            await q.consume(self._handle_message, no_ack=False)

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
        self._queues = []
        self._exchange = None
        self._dead_letter_exchange = None
        self._unroutable_queue = None
        self._channel = None
        if connection is not None and not connection.is_closed:
            await connection.close()

    def _message(self, message: Any, headers: dict[str, Any]) -> Any:
        return aio_pika.Message(
            body=getattr(message, "body", b"") or b"",
            content_type="application/json",
            delivery_mode=DeliveryMode.PERSISTENT,
            message_id=getattr(message, "message_id", None),
            headers=headers,
        )

    async def _park(self, message: Any, routing_key: str, error: str) -> None:
        """Move a permanently failed delivery to its dead-letter queue."""
        headers = dict(getattr(message, "headers", None) or {})
        headers[ATTEMPT_HEADER] = _attempts(headers) + 1
        headers[LAST_ERROR_HEADER] = error[:_MAX_ERROR_CHARS]
        try:
            await self._dead_letter_exchange.publish(
                self._message(message, headers), routing_key=routing_key
            )
        except Exception:
            logger.exception(
                "consumer_dead_letter_publish_failed event_id=%s queue=%s",
                getattr(message, "message_id", None),
                routing_key,
            )
            await message.nack(requeue=True)
            return
        logger.error(
            "consumer_dead_lettered event_id=%s event_type=%s queue=%s attempts=%s error=%s",
            getattr(message, "message_id", None),
            headers.get("event_type"),
            routing_key,
            headers[ATTEMPT_HEADER],
            error[:_MAX_ERROR_CHARS],
        )
        increment("consumer_dead_lettered_total", {"queue": routing_key})
        await message.ack()

    async def _redeliver(
        self, message: Any, binding: ConsumerBinding, error: str
    ) -> None:
        """Retry a failed delivery with a bump, or park it at the attempt bound."""
        headers = dict(getattr(message, "headers", None) or {})
        attempts = _attempts(headers) + 1
        if attempts >= self._max_attempts:
            await self._park(message, binding.queue, error)
            return
        retry_headers = dict(headers)
        retry_headers[ATTEMPT_HEADER] = attempts
        retry_headers[LAST_ERROR_HEADER] = error[:_MAX_ERROR_CHARS]
        routing_key = str(headers.get("event_type") or binding.event_types[0])
        try:
            await self._exchange.publish(
                self._message(message, retry_headers), routing_key=routing_key
            )
        except Exception:
            logger.exception(
                "consumer_redelivery_failed event_id=%s queue=%s",
                getattr(message, "message_id", None),
                binding.queue,
            )
            await message.nack(requeue=True)
            return
        logger.warning(
            "consumer_redelivery_scheduled event_id=%s event_type=%s queue=%s attempt=%s error=%s",
            getattr(message, "message_id", None),
            routing_key,
            binding.queue,
            attempts,
            error[:_MAX_ERROR_CHARS],
        )
        increment("consumer_redelivery_total", {"queue": binding.queue})
        await message.ack()

    async def _handle_message(self, message: Any) -> None:
        headers = getattr(message, "headers", None) or {}
        event_type = headers.get("event_type") if isinstance(headers, dict) else None
        aggregate_id = (
            headers.get("aggregate_id") if isinstance(headers, dict) else None
        )
        message_id = getattr(message, "message_id", None)
        if not message_id or not event_type or not aggregate_id:
            binding = self._event_map.get(str(event_type)) if event_type else None
            await self._park(
                message,
                binding.queue if binding is not None else UNROUTABLE_QUEUE,
                "malformed headers",
            )
            return
        binding = self._event_map.get(event_type)
        if binding is None:
            logger.warning(
                "consumer_unknown_event_type event_type=%s event_id=%s aggregate_id=%s",
                event_type,
                message_id,
                aggregate_id,
            )
            await message.ack()
            return
        try:
            body = getattr(message, "body", b"")
            if body is None:
                raise ValueError("empty body")
            payload = json.loads(body)  # type: ignore[arg-type]
        except Exception:
            logger.warning(
                "consumer_malformed_payload event_id=%s event_type=%s queue=%s",
                message_id,
                event_type,
                binding.queue,
            )
            await self._park(message, binding.queue, "malformed payload")
            return
        if not isinstance(payload, dict):
            logger.warning(
                "consumer_malformed_payload_not_object event_id=%s event_type=%s queue=%s",
                message_id,
                event_type,
                binding.queue,
            )
            await self._park(message, binding.queue, "payload is not an object")
            return
        logger.info(
            "consumer_dispatch event_id=%s event_type=%s aggregate_id=%s queue=%s",
            message_id,
            event_type,
            aggregate_id,
            binding.queue,
        )
        increment("consumer_dispatched_total", {"queue": binding.queue})
        try:
            async with self._session_factory() as session:
                async with session.begin():
                    handler = binding.handler_factory(session)
                    await handler(
                        payload=payload,
                        event_id=message_id,
                        event_type=event_type,
                        aggregate_id=aggregate_id,
                    )
            await message.ack()
            logger.info(
                "consumer_acked event_id=%s event_type=%s queue=%s",
                message_id,
                event_type,
                binding.queue,
            )
        except Exception as exc:
            logger.exception(
                "consumer_handler_failed event_id=%s event_type=%s queue=%s",
                message_id,
                event_type,
                binding.queue,
            )
            increment("consumer_handler_failures_total", {"queue": binding.queue})
            await self._redeliver(message, binding, f"{type(exc).__name__}: {exc}")


def _attempts(headers: dict[str, Any]) -> int:
    raw = headers.get(ATTEMPT_HEADER, 0)
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 0
