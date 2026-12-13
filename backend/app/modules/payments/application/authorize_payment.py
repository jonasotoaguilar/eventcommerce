"""AuthorizePayment use case."""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from app.modules.payments.domain.authorization import (
    ApprovalPolicy,
    PaymentAuthorizationPort,
)
from app.modules.payments.domain.entities import Payment
from app.modules.payments.domain.errors import PaymentRejectedError
from app.modules.payments.domain.policy import is_payment_approved
from app.modules.payments.domain.repository import PaymentRepository
from app.modules.payments.domain.services import ensure_payment_amount_is_valid
from app.modules.payments.infrastructure.simulated_provider import (
    SimulatedPaymentProvider,
)


class AuthorizePayment:
    def __init__(
        self,
        repository: PaymentRepository,
        provider: PaymentAuthorizationPort | None = None,
        approval_policy: ApprovalPolicy | None = None,
    ) -> None:
        if provider is not None and approval_policy is not None:
            raise ValueError(
                "AuthorizePayment takes a provider or an approval policy, not both"
            )
        self._repository = repository
        if approval_policy is not None:
            provider = SimulatedPaymentProvider(approval_policy)
        self._provider = (
            provider
            if provider is not None
            else SimulatedPaymentProvider(is_payment_approved)
        )

    async def execute(self, order_id: UUID, amount: Decimal, currency: str) -> Payment:
        ensure_payment_amount_is_valid(amount)
        decision = await self._provider.authorize(str(order_id), amount, currency)
        if not decision.approved:
            raise PaymentRejectedError(
                decision.reason or "Payment was rejected by provider"
            )
        payment = Payment(
            id=uuid4(),
            order_id=order_id,
            status="authorized",
            amount=amount,
            currency=currency,
            created_at=datetime.now(timezone.utc),
        )
        await self._repository.save(payment)
        return payment
