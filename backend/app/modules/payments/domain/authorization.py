"""Payment authorization port and decision (S10).

The payments context owns the question ("is this payment authorized?") and
delegates the answer to an adapter selected by settings. Adapters implement
``PaymentAuthorizationPort``; the domain policy stays untouched.
"""

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

ApprovalPolicy = Callable[[str, Decimal, str], bool]


@dataclass(frozen=True)
class AuthorizationDecision:
    """Adapter answer: whether the payment is authorized and, when not, why."""

    approved: bool
    reason: str | None = None


class PaymentAuthorizationPort(Protocol):
    """Port every payment provider adapter implements."""

    async def authorize(
        self, order_id: str, amount: Decimal, currency: str
    ) -> AuthorizationDecision: ...
