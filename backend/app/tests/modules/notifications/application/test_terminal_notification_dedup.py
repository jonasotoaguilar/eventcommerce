"""S11: one terminal order status produces exactly one notification row.

The synchronous checkout path notifies after commit and the wired
``notifications.order_terminal`` consumer notifies again for ``OrderConfirmed``
/ ``OrderCancelled``. Both must converge on a single stored row, whoever
writes first, and a redelivered event must leave that row untouched.
"""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notifications.application.process_order_notification import (
    ProcessOrderNotification,
)
from app.modules.notifications.application.send_order_notification import (
    SendOrderNotification,
)
from app.modules.notifications.infrastructure.models import NotificationModel
from app.modules.notifications.infrastructure.sqlalchemy_repository import (
    SqlAlchemyNotificationRepository,
)
from app.shared.messaging.idempotency import ProcessedEventStore

CONFIRMED_CONTENT = "Your order has been confirmed"
CANCELLED_CONTENT = "Your order could not be completed"


def _notifier(session: AsyncSession) -> SendOrderNotification:
    return SendOrderNotification(SqlAlchemyNotificationRepository(session))


def _consumer(session: AsyncSession) -> ProcessOrderNotification:
    return ProcessOrderNotification(_notifier(session), ProcessedEventStore(session))


async def _sync_path(session: AsyncSession, order_id: UUID, status: str) -> None:
    """What ``Checkout._notify_best_effort`` does after the commerce commit."""
    content = CONFIRMED_CONTENT if status == "confirmed" else CANCELLED_CONTENT
    await _notifier(session).execute(
        order_id=order_id, channel="email", content=content, status=status
    )


async def _deliver(
    session: AsyncSession,
    order_id: UUID,
    event_type: str,
    event_id: str | None = None,
) -> None:
    """One broker delivery of a terminal event to the wired consumer."""
    await _consumer(session).execute(
        payload={},
        event_id=event_id if event_id is not None else str(uuid4()),
        event_type=event_type,
        aggregate_id=str(order_id),
    )


async def _rows(session: AsyncSession) -> list[NotificationModel]:
    return list((await session.execute(select(NotificationModel))).scalars().all())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "event_type", "content"),
    [
        ("confirmed", "OrderConfirmed", CONFIRMED_CONTENT),
        ("cancelled", "OrderCancelled", CANCELLED_CONTENT),
    ],
)
async def test_consumer_after_sync_path_keeps_one_row(
    db_session, status: str, event_type: str, content: str
) -> None:
    order_id = uuid4()
    await _sync_path(db_session, order_id, status)

    await _deliver(db_session, order_id, event_type)

    rows = await _rows(db_session)
    assert len(rows) == 1
    assert rows[0].order_id == order_id
    assert rows[0].channel == "email"
    assert rows[0].content == content


@pytest.mark.asyncio
async def test_sync_path_after_consumer_keeps_one_row(db_session) -> None:
    order_id = uuid4()
    await _deliver(db_session, order_id, "OrderConfirmed")
    stored = (await _rows(db_session))[0]
    before = (stored.id, stored.channel, stored.content, stored.sent_at)

    await _sync_path(db_session, order_id, "confirmed")

    rows = await _rows(db_session)
    assert len(rows) == 1
    assert (rows[0].id, rows[0].channel, rows[0].content, rows[0].sent_at) == before


@pytest.mark.asyncio
async def test_redelivered_event_changes_nothing(db_session) -> None:
    order_id = uuid4()
    await _deliver(db_session, order_id, "OrderConfirmed")
    stored = (await _rows(db_session))[0]
    before = (
        stored.id,
        stored.order_id,
        stored.channel,
        stored.content,
        stored.sent_at,
    )

    # Redelivery whose processed_events mark did not survive: a fresh delivery
    # of the same terminal status must still leave exactly one unchanged row.
    await _deliver(db_session, order_id, "OrderConfirmed")

    rows = await _rows(db_session)
    assert len(rows) == 1
    assert (
        rows[0].id,
        rows[0].order_id,
        rows[0].channel,
        rows[0].content,
        rows[0].sent_at,
    ) == before


@pytest.mark.asyncio
async def test_same_event_delivered_twice_keeps_one_row(db_session) -> None:
    order_id = uuid4()
    event_id = str(uuid4())

    await _deliver(db_session, order_id, "OrderCancelled", event_id=event_id)
    stored = (await _rows(db_session))[0]
    before = (stored.id, stored.channel, stored.content, stored.sent_at)

    await _deliver(db_session, order_id, "OrderCancelled", event_id=event_id)

    rows = await _rows(db_session)
    assert len(rows) == 1
    assert (rows[0].id, rows[0].channel, rows[0].content, rows[0].sent_at) == before
