"""Tests for the simulated authorization adapter (S10).

The simulator must keep the documented determinism rule: identical inputs
always yield the same decision, and that decision is exactly the one the
existing deterministic policy produces.
"""

from decimal import Decimal

import pytest

from app.modules.payments.domain.policy import is_payment_approved
from app.modules.payments.infrastructure.simulated_provider import (
    SimulatedPaymentProvider,
)

# (order_id, amount, currency) pairs from the pinned policy vectors.
VECTORS: list[tuple[str, Decimal, str]] = [
    ("00000000-0000-0000-0000-000000000001", Decimal("19.99"), "USD"),
    ("00000000-0000-0000-0000-000000000001", Decimal("0.01"), "GBP"),
    ("00000000-0000-0000-0000-000000000001", Decimal("999.99"), "EUR"),
    ("ffffffff-ffff-ffff-ffff-ffffffffffff", Decimal("19.99"), "USD"),
]


class TestSimulatedPaymentProvider:
    @pytest.mark.asyncio
    async def test_decision_matches_the_deterministic_policy(self) -> None:
        provider = SimulatedPaymentProvider()
        for order_id, amount, currency in VECTORS:
            decision = await provider.authorize(order_id, amount, currency)
            assert decision.approved is is_payment_approved(order_id, amount, currency)

    @pytest.mark.asyncio
    async def test_same_inputs_yield_the_same_decision_every_time(self) -> None:
        provider = SimulatedPaymentProvider()
        for order_id, amount, currency in VECTORS:
            outcomes = {
                (await provider.authorize(order_id, amount, currency)).approved
                for _ in range(100)
            }
            assert len(outcomes) == 1

    @pytest.mark.asyncio
    async def test_injected_policy_is_the_simulation_source(self) -> None:
        provider = SimulatedPaymentProvider(lambda order_id, amount, currency: True)
        decision = await provider.authorize(
            "00000000-0000-0000-0000-000000000001", Decimal("0.01"), "GBP"
        )
        assert decision.approved is True
