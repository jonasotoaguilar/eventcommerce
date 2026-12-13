import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)
_CAP = 30.0
_BASE = 1.0


def _jittered_backoff(
    attempt: int,
    base: float = _BASE,
    cap: float = _CAP,
    jitter: Callable[[float, float], float] = random.uniform,
) -> float:
    return jitter(0, min(cap, base * (2**attempt)))


def _inventory_handler_factory(session: AsyncSession):  # type: ignore[no-untyped-def]
    from app.modules.inventory.api.container import InventoryContainer
    from app.modules.orders.api.container import OrdersContainer

    orders_c = OrdersContainer()
    inventory_c = InventoryContainer()
    orders_c.session.override(session)
    inventory_c.session.override(session)
    get_status = orders_c.get_order_status()
    inventory_c.order_status_query.override(get_status)
    handler = inventory_c.process_inventory_reservation()

    async def _handle(  # type: ignore[no-untyped-def]
        *, payload: dict, event_id: str, event_type: str, aggregate_id: str
    ) -> None:
        if event_type != "OrderCreated":
            raise ValueError(f"unsupported event_type: {event_type}")
        UUID(str(aggregate_id))
        UUID(str(event_id))
        items = payload["items"]
        if not isinstance(items, list):
            raise ValueError("items must be list")
        await handler.execute(event_id=event_id, order_id=aggregate_id, items=items)

    return _handle


def _orders_handler_factory(session: AsyncSession):  # type: ignore[no-untyped-def]
    from app.modules.orders.api.container import OrdersContainer

    orders_c = OrdersContainer()
    orders_c.session.override(session)
    handler = orders_c.process_order_inventory_result()

    async def _handle(  # type: ignore[no-untyped-def]
        *, payload: dict, event_id: str, event_type: str, aggregate_id: str
    ) -> None:
        if event_type == "InventoryReserved":
            result = "reserved"
        elif event_type == "InventoryRejected":
            result = "rejected"
        else:
            raise ValueError(f"unsupported event_type: {event_type}")
        order_id = UUID(str(aggregate_id))
        UUID(str(event_id))
        _ = payload  # payload not used beyond validation, keep exact contract
        await handler.execute(event_id=event_id, order_id=order_id, result=result)

    return _handle


def _payments_handler_factory(session: AsyncSession):  # type: ignore[no-untyped-def]
    from app.modules.catalog.infrastructure.sqlalchemy_repository import (
        SqlAlchemyProductRepository,
    )
    from app.modules.orders.infrastructure.sqlalchemy_repository import (
        SqlAlchemyOrderRepository,
    )
    from app.modules.payments.application.authorize_payment import AuthorizePayment
    from app.modules.payments.application.process_inventory_reserved import (
        ProcessOrderInventoryReserved,
    )
    from app.modules.payments.application.process_payment_failure import (
        ProcessPaymentFailure,
    )
    from app.modules.payments.infrastructure.provider_factory import (
        build_authorization_provider,
    )
    from app.modules.payments.infrastructure.sqlalchemy_repository import (
        SqlAlchemyPaymentRepository,
    )
    from app.shared.config import get_settings
    from app.shared.messaging.idempotency import ProcessedEventStore
    from app.shared.messaging.outbox_repository import SqlAlchemyOutboxRepository

    order_repo = SqlAlchemyOrderRepository(session)
    product_repo = SqlAlchemyProductRepository(session)
    payment_repo = SqlAlchemyPaymentRepository(session)
    handler = ProcessOrderInventoryReserved(
        order_repo=order_repo,
        product_repo=product_repo,
        authorize_payment=AuthorizePayment(
            payment_repo, provider=build_authorization_provider(get_settings())
        ),
        process_failure=ProcessPaymentFailure(payment_repo),
        outbox=SqlAlchemyOutboxRepository(session),
        idempotency=ProcessedEventStore(session),
    )

    async def _handle(  # type: ignore[no-untyped-def]
        *, payload: dict, event_id: str, event_type: str, aggregate_id: str
    ) -> None:
        if event_type != "OrderInventoryReserved":
            raise ValueError(f"unsupported event_type: {event_type}")
        order_id = UUID(str(aggregate_id))
        UUID(str(event_id))
        # The payload is never trusted for pricing: the use case reloads
        # the order lines and derives amount/currency from catalog.
        _ = payload
        await handler.execute(event_id=event_id, order_id=order_id)

    return _handle


def _orders_payment_handler_factory(session: AsyncSession):  # type: ignore[no-untyped-def]
    from app.modules.inventory.application.process_payment_rejected import (
        ProcessPaymentRejected,
    )
    from app.modules.inventory.infrastructure.sqlalchemy_repository import (
        SqlAlchemyInventoryRepository,
    )
    from app.modules.orders.application.process_payment_result import (
        ProcessOrderPaymentResult,
    )
    from app.modules.orders.infrastructure.sqlalchemy_repository import (
        SqlAlchemyOrderRepository,
    )
    from app.shared.events.event_repository import SqlAlchemyEventRepository
    from app.shared.messaging.idempotency import ProcessedEventStore
    from app.shared.messaging.outbox_repository import SqlAlchemyOutboxRepository

    order_repo = SqlAlchemyOrderRepository(session)
    inventory_repo = SqlAlchemyInventoryRepository(session)
    orders_handler = ProcessOrderPaymentResult(
        order_repo=order_repo,
        event_repo=SqlAlchemyEventRepository(session),
        outbox=SqlAlchemyOutboxRepository(session),
        idempotency=ProcessedEventStore(session),
    )
    # Inventory compensation shares the PaymentRejected delivery so a single
    # queue preserves the consumer's one-event-type-one-queue invariant.
    # Each concern claims under its own idempotency namespace, keeping
    # per-message idempotency and exactly-once release without the
    # inventory side ever mutating order status. The compensation runs
    # before the orders-side cancellation because its strict guard only
    # releases while the order is still staged in inventory_reserved.
    compensation = ProcessPaymentRejected(
        inventory_repo=inventory_repo,
        order_repo=order_repo,
        idempotency=ProcessedEventStore(session),
    )

    async def _handle(  # type: ignore[no-untyped-def]
        *, payload: dict, event_id: str, event_type: str, aggregate_id: str
    ) -> None:
        order_id = UUID(str(aggregate_id))
        UUID(str(event_id))
        _ = payload  # payload not used beyond validation, keep exact contract
        if event_type == "PaymentAuthorized":
            await orders_handler.execute(
                event_id=event_id, order_id=order_id, result="authorized"
            )
        elif event_type == "PaymentRejected":
            await compensation.execute(event_id=event_id, order_id=order_id)
            await orders_handler.execute(
                event_id=event_id, order_id=order_id, result="rejected"
            )
        else:
            raise ValueError(f"unsupported event_type: {event_type}")

    return _handle


def _orders_finalizer_factory(session: AsyncSession):  # type: ignore[no-untyped-def]
    from app.modules.orders.application.finalize_payment_authorized import (
        FinalizePaymentAuthorized,
    )
    from app.modules.orders.infrastructure.sqlalchemy_repository import (
        SqlAlchemyOrderRepository,
    )
    from app.shared.events.event_repository import SqlAlchemyEventRepository
    from app.shared.messaging.idempotency import ProcessedEventStore
    from app.shared.messaging.outbox_repository import SqlAlchemyOutboxRepository

    handler = FinalizePaymentAuthorized(
        order_repo=SqlAlchemyOrderRepository(session),
        event_repo=SqlAlchemyEventRepository(session),
        outbox=SqlAlchemyOutboxRepository(session),
        idempotency=ProcessedEventStore(session),
    )

    async def _handle(  # type: ignore[no-untyped-def]
        *, payload: dict, event_id: str, event_type: str, aggregate_id: str
    ) -> None:
        if event_type != "OrderPaymentAuthorized":
            raise ValueError(f"unsupported event_type: {event_type}")
        order_id = UUID(str(aggregate_id))
        UUID(str(event_id))
        _ = payload
        await handler.execute(event_id=event_id, order_id=order_id)

    return _handle


def _notifications_handler_factory(session: AsyncSession):  # type: ignore[no-untyped-def]
    from app.modules.notifications.api.container import NotificationsContainer

    notifications_c = NotificationsContainer()
    notifications_c.session.override(session)
    handler = notifications_c.process_order_notification()

    async def _handle(  # type: ignore[no-untyped-def]
        *, payload: dict, event_id: str, event_type: str, aggregate_id: str
    ) -> None:
        await handler.execute(
            payload=payload,
            event_id=event_id,
            event_type=event_type,
            aggregate_id=aggregate_id,
        )

    return _handle


def _create_wired_consumer(session_factory, settings):  # type: ignore[no-untyped-def]
    from app.shared.messaging.consumer import ConsumerBinding, MessageConsumer

    bindings = [
        ConsumerBinding(
            queue="inventory.order_created",
            event_types=("OrderCreated",),
            consumer_name="ProcessInventoryReservation",
            handler_factory=_inventory_handler_factory,
        ),
        ConsumerBinding(
            queue="orders.inventory_result",
            event_types=("InventoryReserved", "InventoryRejected"),
            consumer_name="ProcessOrderInventoryResult",
            handler_factory=_orders_handler_factory,
        ),
        ConsumerBinding(
            queue="payments.inventory_reserved",
            event_types=("OrderInventoryReserved",),
            consumer_name="ProcessOrderInventoryReserved",
            handler_factory=_payments_handler_factory,
        ),
        ConsumerBinding(
            queue="orders.payment_result",
            event_types=("PaymentAuthorized", "PaymentRejected"),
            consumer_name="ProcessOrderPaymentResult",
            handler_factory=_orders_payment_handler_factory,
        ),
        ConsumerBinding(
            queue="orders.payment_authorized",
            event_types=("OrderPaymentAuthorized",),
            consumer_name="FinalizePaymentAuthorized",
            handler_factory=_orders_finalizer_factory,
        ),
        ConsumerBinding(
            queue="notifications.order_terminal",
            event_types=("OrderConfirmed", "OrderCancelled"),
            consumer_name="ProcessOrderNotification",
            handler_factory=_notifications_handler_factory,
        ),
    ]
    return MessageConsumer(
        settings.rabbitmq_url,
        bindings,
        session_factory,
        dead_letter_exchange=settings.rabbitmq_dead_letter_exchange,
        max_attempts=settings.rabbitmq_consumer_max_attempts,
    )


class MessagingRuntime:
    def __init__(
        self,
        publisher,
        consumer,
        outbox_worker,
        poll_interval: float,
        batch_size: int,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        jitter: Callable[[float, float], float] = random.uniform,
        task_timeout: float = 2.0,
        close_timeout: float = 10.0,
    ) -> None:
        self._publisher = publisher
        self._consumer = consumer
        self._worker = outbox_worker
        self._poll_interval = poll_interval
        self._batch_size = batch_size
        self._sleep = sleep
        self._jitter = jitter
        self._task_timeout = task_timeout
        self._close_timeout = close_timeout
        self._scheduler_task: asyncio.Task | None = None
        self._publisher_task: asyncio.Task | None = None
        self._consumer_task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._stopped = False
        self._connected: dict[str, bool] = {}

    def status(self) -> dict[str, bool]:
        """Readiness view of every component this runtime owns."""
        return {
            "scheduler": self._scheduler_task is not None
            and not self._scheduler_task.done(),
            "publisher": self._connected.get("publisher", self._publisher is None),
            "consumer": self._connected.get("consumer", self._consumer is None),
        }

    async def start(self) -> None:
        self._stop.clear()
        self._stopped = False
        self._scheduler_task = asyncio.create_task(self._scheduler_loop())
        if self._publisher is not None:
            self._publisher_task = asyncio.create_task(
                self._supervise(
                    "publisher",
                    self._publisher.connect,
                    getattr(self._publisher, "wait_closed", None),
                )
            )
        if self._consumer is not None:
            consumer = self._consumer

            async def _connect_consumer() -> None:
                await consumer.connect()
                await consumer.start()

            self._consumer_task = asyncio.create_task(
                self._supervise(
                    "consumer",
                    _connect_consumer,
                    getattr(consumer, "wait_closed", None),
                )
            )
        logger.info(
            "messaging_runtime_started poll_interval=%s batch_size=%s",
            self._poll_interval,
            self._batch_size,
        )

    async def _supervise(
        self,
        name: str,
        connect: Callable[[], Awaitable[None]],
        wait_closed: Callable[[], Awaitable[None]] | None,
    ) -> None:
        """Own the connection for the lifetime of the runtime.

        Brokers drop, so a connection that succeeds once is not a connection
        forever: after a successful connect the supervisor parks on
        ``wait_closed`` and reconnects with jittered backoff when the broker goes
        away. Because the loop lives in one cancellable task, ``stop()`` can
        finish it deterministically, which is what ``connect_robust`` prevented.
        """
        attempt = 0
        while not self._stop.is_set():
            try:
                await connect()
            except asyncio.CancelledError:
                self._connected[name] = False
                raise
            except Exception:
                self._connected[name] = False
                delay = _jittered_backoff(attempt, jitter=self._jitter)
                logger.warning(
                    "messaging_%s_connect_retry attempt=%s delay=%.2f",
                    name,
                    attempt,
                    delay,
                )
                attempt += 1
                await self._sleep(delay)
                continue
            logger.info("messaging_%s_connected", name)
            self._connected[name] = True
            attempt = 0
            if wait_closed is None:
                return
            try:
                await wait_closed()
            except asyncio.CancelledError:
                raise
            except Exception:
                self._connected[name] = False
                logger.exception("messaging_%s_wait_closed_failed", name)
            if self._stop.is_set():
                return
            self._connected[name] = False
            delay = _jittered_backoff(attempt, jitter=self._jitter)
            logger.warning("messaging_%s_connection_lost delay=%.2f", name, delay)
            await self._sleep(delay)

    async def _scheduler_loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self._worker.run_once(batch_size=self._batch_size)
            except Exception:
                logger.exception("messaging_outbox_scheduler_failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._poll_interval)
                break
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break

    async def stop(self) -> None:
        if self._stopped:
            return
        self._stop.set()
        scheduler, self._scheduler_task = self._scheduler_task, None
        if scheduler is not None:
            scheduler.cancel()
            await self._drain(scheduler, "messaging_scheduler_stop_failed")
        for task, label in (
            (self._publisher_task, "publisher"),
            (self._consumer_task, "consumer"),
        ):
            if task is None:
                continue
            task.cancel()
            await self._drain(task, f"messaging_{label}_stop_failed")
        self._publisher_task = None
        self._consumer_task = None
        self._connected = {}

        async def _close() -> None:
            if self._publisher is not None:
                try:
                    await self._publisher.close()
                except Exception:
                    logger.exception("messaging_publisher_close_failed")
            if self._consumer is not None:
                try:
                    await self._consumer.close()
                except Exception:
                    logger.exception("messaging_consumer_close_failed")

        try:
            await asyncio.wait_for(_close(), timeout=self._close_timeout)
        except asyncio.TimeoutError:
            logger.error("messaging_runtime_shutdown_timeout")
        self._stopped = True
        logger.info("messaging_runtime_stopped")

    async def _drain(self, task: asyncio.Task, failure_log: str) -> None:
        """Finish one owned task, bounded, so ``stop()`` never waits forever."""
        try:
            await asyncio.wait_for(task, timeout=self._task_timeout)
        except asyncio.TimeoutError:
            if not task.done():
                logger.error(failure_log)
        except asyncio.CancelledError:
            current = asyncio.current_task()
            # Distinguish the drained task's own cancellation from a caller that
            # cancelled ``stop()``: swallowing the latter would hang it forever.
            if current is not None and current.cancelling():
                raise
        except Exception:
            logger.exception(failure_log)


def create_messaging_runtime(
    settings,
    session_factory,
    *,
    publisher=None,
    consumer=None,
    outbox_worker=None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    jitter: Callable[[float, float], float] = random.uniform,
) -> MessagingRuntime:
    poll = settings.rabbitmq_outbox_poll_interval
    batch = settings.rabbitmq_outbox_batch_size
    cons = (
        consumer
        if consumer is not None
        else _create_wired_consumer(session_factory, settings)
    )
    if outbox_worker is not None:
        return MessagingRuntime(
            publisher, cons, outbox_worker, poll, batch, sleep=sleep, jitter=jitter
        )
    from app.shared.messaging.outbox_worker import OutboxWorker
    from app.shared.messaging.rabbitmq_publisher import RabbitMQPublisher

    pub = publisher or RabbitMQPublisher(settings.rabbitmq_url)
    worker = OutboxWorker(
        session_factory, pub, max_attempts=settings.rabbitmq_outbox_max_attempts
    )
    return MessagingRuntime(pub, cons, worker, poll, batch, sleep=sleep, jitter=jitter)
