"""Selects the payment authorization adapter from settings (S10)."""

from app.modules.payments.domain.authorization import PaymentAuthorizationPort
from app.modules.payments.infrastructure.sandbox_provider import (
    SandboxPaymentProvider,
)
from app.modules.payments.infrastructure.simulated_provider import (
    SimulatedPaymentProvider,
)
from app.shared.config.settings import Settings, get_settings


def build_authorization_provider(
    settings: Settings | None = None,
) -> PaymentAuthorizationPort:
    """Return the adapter named by ``EVENTCOMMERCE_PAYMENT_PROVIDER``.

    ``simulated`` is the default and stays the answer for any value other
    than the explicit ``sandbox`` opt-in.
    """
    resolved = settings or get_settings()
    if resolved.payment_provider == "sandbox":
        return SandboxPaymentProvider(
            gateway_url=resolved.payment_gateway_url,
            timeout_seconds=resolved.payment_gateway_timeout_seconds,
        )
    return SimulatedPaymentProvider()
