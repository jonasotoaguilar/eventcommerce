"""Outbox parking: an unpublishable event stops retrying forever.

The worker used to `continue` on every poll for an event the broker rejects, so a
poison event was retried on every tick while its row lock stayed open across a
network call (``backend/app/shared/messaging/outbox_worker.py``). It is now
attempted a bounded number of times and then parked in a terminal failed state.
"""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.shared.messaging.models import OutboxEventModel
from app.shared.messaging.outbox_repository import SqlAlchemyOutboxRepository
from app.shared.messaging.outbox_worker import OutboxWorker


async def _row(engine, aggregate_id: str) -> OutboxEventModel:
    async with async_sessionmaker(bind=engine, expire_on_commit=False)() as session:
        result = await session.execute(
            select(OutboxEventModel).where(
                OutboxEventModel.aggregate_id == aggregate_id
            )
        )
        return result.scalar_one()


@pytest.mark.asyncio
async def test_event_is_parked_after_the_attempt_bound(db_session, engine) -> None:
    repository = SqlAlchemyOutboxRepository(db_session)
    await repository.save(
        event_type="OrderCreated",
        aggregate_id="order-poison",
        payload={"customer_id": "cus_1"},
    )
    await db_session.commit()

    publisher = AsyncMock()
    publisher.publish.side_effect = RuntimeError("broker unavailable")
    worker = OutboxWorker(
        async_sessionmaker(bind=engine, expire_on_commit=False),
        publisher,
        max_attempts=2,
    )

    assert await worker.run_once() == 0
    row = await _row(engine, "order-poison")
    assert row.status == "pending"
    assert row.attempts == 1
    assert row.failed_at is None
    assert "broker unavailable" in (row.last_error or "")

    assert await worker.run_once() == 0
    row = await _row(engine, "order-poison")
    assert row.status == "failed"
    assert row.attempts == 2
    assert row.failed_at is not None

    calls_before = publisher.publish.await_count
    assert await worker.run_once() == 0
    assert publisher.publish.await_count == calls_before
    row = await _row(engine, "order-poison")
    assert row.attempts == 2


@pytest.mark.asyncio
async def test_parked_event_does_not_block_healthy_ones(db_session, engine) -> None:
    repository = SqlAlchemyOutboxRepository(db_session)
    await repository.save(
        event_type="OrderCreated", aggregate_id="order-poison", payload={}
    )
    await repository.save(
        event_type="OrderCreated", aggregate_id="order-healthy", payload={}
    )
    await db_session.commit()

    publisher = AsyncMock()

    def _publish(event) -> None:
        if event.aggregate_id == "order-poison":
            raise RuntimeError("broker unavailable")

    publisher.publish.side_effect = _publish
    worker = OutboxWorker(
        async_sessionmaker(bind=engine, expire_on_commit=False),
        publisher,
        max_attempts=1,
    )

    assert await worker.run_once() == 1
    assert (await _row(engine, "order-poison")).status == "failed"
    assert (await _row(engine, "order-healthy")).status == "published"

    assert await worker.run_once() == 0


@pytest.mark.asyncio
async def test_rejects_a_zero_attempt_bound(engine) -> None:
    with pytest.raises(ValueError):
        OutboxWorker(
            async_sessionmaker(bind=engine, expire_on_commit=False),
            AsyncMock(),
            max_attempts=0,
        )
