"""S10 wiring: every payment path honours EVENTCOMMERCE_PAYMENT_PROVIDER.

The adapter is selected once in ``provider_factory``; the risk is a path that
builds ``AuthorizePayment`` by hand and silently keeps the simulator. This pins
the two hand-built paths — the checkout container and the AMQP payments
handler — to the same factory.
"""

from unittest.mock import patch

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.checkout.api.container import checkout_container
from app.modules.payments.infrastructure import provider_factory
from app.modules.payments.infrastructure.sandbox_provider import (
    SandboxPaymentProvider,
)
from app.modules.payments.infrastructure.simulated_provider import (
    SimulatedPaymentProvider,
)
from app.shared.config.settings import Settings


class _FakeSession(AsyncSession):
    def __init__(self) -> None:
        pass


def test_checkout_container_defaults_to_the_simulator(monkeypatch) -> None:
    monkeypatch.setattr(
        provider_factory, "get_settings", lambda: Settings(payment_provider="simulated")
    )
    checkout_container.session.override(_FakeSession())
    try:
        provider = checkout_container.authorization_provider()
        authorize = checkout_container.authorize_payment()
    finally:
        checkout_container.session.reset_override()

    assert isinstance(provider, SimulatedPaymentProvider)
    assert isinstance(authorize._provider, SimulatedPaymentProvider)


def test_checkout_container_selects_the_sandbox_adapter(monkeypatch) -> None:
    settings = Settings(
        payment_provider="sandbox",
        payment_gateway_url="https://sandbox.payments.test/authorize",
        payment_gateway_timeout_seconds=1.5,
    )
    monkeypatch.setattr(provider_factory, "get_settings", lambda: settings)
    checkout_container.session.override(_FakeSession())
    try:
        authorize = checkout_container.authorize_payment()
    finally:
        checkout_container.session.reset_override()

    assert isinstance(authorize._provider, SandboxPaymentProvider)


def test_amqp_payments_handler_uses_the_selected_provider(monkeypatch) -> None:
    from app.messaging_runtime import _payments_handler_factory

    selected = SandboxPaymentProvider(gateway_url="https://gw.test/authorize")
    with patch.object(
        provider_factory, "build_authorization_provider", return_value=selected
    ) as build:
        _payments_handler_factory(_FakeSession())

    build.assert_called_once()
