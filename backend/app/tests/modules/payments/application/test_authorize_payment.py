"""Tests for AuthorizePayment use case."""

from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.modules.payments.application.authorize_payment import AuthorizePayment
from app.modules.payments.domain.authorization import AuthorizationDecision
from app.modules.payments.domain.errors import PaymentRejectedError
from app.modules.payments.domain.entities import Payment
from app.modules.payments.domain.repository import PaymentRepository


class InMemoryPaymentRepository(PaymentRepository):
    def __init__(self) -> None:
        self.payments: list[Payment] = []

    async def get_by_id(self, payment_id):
        for p in self.payments:
            if p.id == payment_id:
                return p
        return None

    async def save(self, payment: Payment) -> None:
        self.payments.append(payment)

    async def list_by_order_ids(self, order_ids: list[UUID]) -> list[Payment]:
        wanted = set(order_ids)
        return [p for p in self.payments if p.order_id in wanted]


class StubProvider:
    """Authorization port stub returning a canned decision."""

    def __init__(self, decision: AuthorizationDecision) -> None:
        self.decision = decision
        self.calls: list[tuple[str, Decimal, str]] = []

    async def authorize(
        self, order_id: str, amount: Decimal, currency: str
    ) -> AuthorizationDecision:
        self.calls.append((order_id, amount, currency))
        return self.decision


class TestAuthorizePayment:
    @pytest.mark.asyncio
    async def test_authorizes_successfully(self) -> None:
        repo = InMemoryPaymentRepository()
        use_case = AuthorizePayment(
            repo, approval_policy=lambda order_id, amount, currency: True
        )
        payment = await use_case.execute(
            order_id=uuid4(), amount=Decimal("100.00"), currency="USD"
        )

        assert payment.status == "authorized"
        assert payment.amount == Decimal("100.00")
        assert len(repo.payments) == 1

    @pytest.mark.asyncio
    async def test_rejected_by_provider_raises(self) -> None:
        repo = InMemoryPaymentRepository()
        use_case = AuthorizePayment(
            repo, approval_policy=lambda order_id, amount, currency: False
        )
        with pytest.raises(PaymentRejectedError, match="rejected by provider"):
            await use_case.execute(
                order_id=uuid4(), amount=Decimal("100.00"), currency="USD"
            )

    @pytest.mark.asyncio
    async def test_provider_rejection_message_carries_the_provider_reason(self) -> None:
        repo = InMemoryPaymentRepository()
        provider = StubProvider(
            AuthorizationDecision(approved=False, reason="gateway_unavailable")
        )
        use_case = AuthorizePayment(repo, provider=provider)

        with pytest.raises(PaymentRejectedError, match="gateway_unavailable"):
            await use_case.execute(
                order_id=uuid4(), amount=Decimal("100.00"), currency="USD"
            )
        assert repo.payments == []

    @pytest.mark.asyncio
    async def test_default_provider_keeps_the_documented_rejection_message(
        self,
    ) -> None:
        repo = InMemoryPaymentRepository()
        use_case = AuthorizePayment(repo)

        # Pinned deterministic vector: first digest byte 0xD8 >= 192.
        with pytest.raises(
            PaymentRejectedError, match="Payment was rejected by provider"
        ):
            await use_case.execute(
                order_id=UUID("00000000-0000-0000-0000-000000000001"),
                amount=Decimal("0.01"),
                currency="GBP",
            )
        assert repo.payments == []

    @pytest.mark.asyncio
    async def test_invalid_amount_raises(self) -> None:
        repo = InMemoryPaymentRepository()
        use_case = AuthorizePayment(
            repo, approval_policy=lambda order_id, amount, currency: True
        )
        with pytest.raises(PaymentRejectedError, match="Invalid amount"):
            await use_case.execute(
                order_id=uuid4(), amount=Decimal("0.00"), currency="USD"
            )
