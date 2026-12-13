"""SendOrderNotification use case."""

from uuid import UUID
from datetime import datetime, timezone

from app.modules.notifications.domain.entities import Notification
from app.modules.notifications.domain.errors import ChannelNotSupportedError
from app.modules.notifications.domain.repository import NotificationRepository
from app.modules.notifications.domain.services import (
    is_channel_supported,
    terminal_notification_id,
)


class SendOrderNotification:
    """Get-or-create the one notification a terminal order status owns.

    Both producers (synchronous checkout and the terminal-event consumer)
    notify for the same ``(order_id, status)``, so the identity is derived
    rather than minted per call: the second caller reads the stored row and
    leaves it untouched. A concurrent caller that loses the insert race hits
    the primary key and is retried by its own delivery, so both converge on
    exactly one row.
    """

    def __init__(self, repository: NotificationRepository) -> None:
        self._repository = repository

    async def execute(
        self, *, order_id: UUID, channel: str, content: str, status: str
    ) -> Notification:
        if not is_channel_supported(channel):
            raise ChannelNotSupportedError(f"Channel {channel} not supported")
        notification_id = terminal_notification_id(order_id, status)
        existing = await self._repository.get_by_id(notification_id)
        if existing is not None:
            return existing
        notification = Notification(
            id=notification_id,
            order_id=order_id,
            channel=channel,
            content=content,
            sent_at=datetime.now(timezone.utc),
        )
        await self._repository.save(notification)
        return notification
