"""Outbox worker for publishing pending events."""

import logging

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.shared.messaging.outbox_repository import SqlAlchemyOutboxRepository
from app.shared.observability.metrics import increment

logger = logging.getLogger(__name__)


class OutboxWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        publisher,
        max_attempts: int = 10,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._session_factory = session_factory
        self._publisher = publisher
        self._max_attempts = max_attempts

    async def run_once(self, batch_size: int = 100) -> int:
        async with self._session_factory.begin() as session:
            outbox = SqlAlchemyOutboxRepository(session)
            events = await outbox.get_pending(limit=batch_size)
            published = 0
            for event in events:
                try:
                    await self._publisher.publish(event)
                except Exception as exc:
                    logger.exception(
                        "outbox_publish_failed event_id=%s event_type=%s "
                        "aggregate_id=%s",
                        event.id,
                        event.event_type,
                        event.aggregate_id,
                    )
                    parked = await outbox.record_publish_failure(
                        event.id, f"{type(exc).__name__}: {exc}", self._max_attempts
                    )
                    if parked:
                        logger.error(
                            "outbox_event_parked event_id=%s event_type=%s "
                            "aggregate_id=%s attempts=%s",
                            event.id,
                            event.event_type,
                            event.aggregate_id,
                            self._max_attempts,
                        )
                        increment("outbox_parked_total")
                    continue
                await outbox.mark_published(event.id)
                increment("outbox_published_total")
                published += 1
            return published
