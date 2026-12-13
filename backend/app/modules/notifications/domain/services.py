"""Pure domain logic for notifications."""

from uuid import NAMESPACE_URL, UUID, uuid5

SUPPORTED_CHANNELS = {"email", "sms", "push"}


def is_channel_supported(channel: str) -> bool:
    return channel in SUPPORTED_CHANNELS


def terminal_notification_id(order_id: UUID, status: str) -> UUID:
    """The single notification identity one terminal order status may own.

    Both producers of a terminal notification — the synchronous checkout
    path and the ``OrderConfirmed``/``OrderCancelled`` consumer — derive the
    same id from ``(order_id, status)``, so the table's primary key decides
    which one row survives instead of the producers racing for two.
    """
    return uuid5(NAMESPACE_URL, f"eventcommerce:notifications:{order_id}:{status}")
