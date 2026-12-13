"""Tests for notification domain services."""

from uuid import uuid4

from app.modules.notifications.domain.services import (
    is_channel_supported,
    terminal_notification_id,
)


class TestIsChannelSupported:
    def test_email_supported(self) -> None:
        assert is_channel_supported("email") is True

    def test_sms_supported(self) -> None:
        assert is_channel_supported("sms") is True

    def test_push_supported(self) -> None:
        assert is_channel_supported("push") is True

    def test_unknown_channel_not_supported(self) -> None:
        assert is_channel_supported("fax") is False
        assert is_channel_supported("") is False


class TestTerminalNotificationId:
    def test_same_order_and_status_share_one_identity(self) -> None:
        order_id = uuid4()
        assert terminal_notification_id(
            order_id, "confirmed"
        ) == terminal_notification_id(order_id, "confirmed")

    def test_status_and_order_are_both_part_of_the_identity(self) -> None:
        order_id = uuid4()
        assert terminal_notification_id(
            order_id, "confirmed"
        ) != terminal_notification_id(order_id, "cancelled")
        assert terminal_notification_id(
            order_id, "confirmed"
        ) != terminal_notification_id(uuid4(), "confirmed")
