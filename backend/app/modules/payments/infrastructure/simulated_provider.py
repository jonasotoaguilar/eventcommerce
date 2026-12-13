"""Simulated authorization adapter — the deterministic default (S10).

It wraps the existing domain policy unchanged, so identical inputs keep
yielding identical decisions (the documented determinism rule).
"""

from decimal import Decimal

from app.modules.payments.domain.authorization import (
    ApprovalPolicy,
    AuthorizationDecision,
)
from app.modules.payments.domain.policy import is_payment_approved


class SimulatedPaymentProvider:
    """Deterministic provider used when ``payment_provider=simulated``."""

    def __init__(self, policy: ApprovalPolicy = is_payment_approved) -> None:
        self._policy = policy

    async def authorize(
        self, order_id: str, amount: Decimal, currency: str
    ) -> AuthorizationDecision:
        return AuthorizationDecision(approved=self._policy(order_id, amount, currency))
