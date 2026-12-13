"""Tests for the HTTP sandbox authorization adapter (S10).

Every gateway answer is mapped to an ``AuthorizationDecision``; the adapter
never raises into the payment consumer, so an outage becomes a rejected
payment that the existing compensation path already handles. The HTTP
transport is injected — no real network call happens here.
"""

import json
from decimal import Decimal
from typing import Any

import pytest

from app.modules.payments.domain.authorization import AuthorizationDecision
from app.modules.payments.infrastructure.sandbox_provider import (
    SandboxPaymentProvider,
)

GATEWAY_URL = "https://sandbox.payments.test/authorize"
ORDER_ID = "00000000-0000-0000-0000-000000000001"


class StubTransport:
    """Records calls and returns a canned answer or raises a canned error."""

    def __init__(
        self,
        response: tuple[int, bytes] | None = None,
        error: BaseException | None = None,
    ) -> None:
        self._response = response
        self._error = error
        self.calls: list[tuple[str, Any, float]] = []

    def __call__(self, url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
        self.calls.append((url, json.loads(body), timeout))
        if self._error is not None:
            raise self._error
        assert self._response is not None
        return self._response


def _provider(
    transport: StubTransport, url: str = GATEWAY_URL
) -> SandboxPaymentProvider:
    return SandboxPaymentProvider(
        gateway_url=url, timeout_seconds=2.5, transport=transport
    )


async def _authorize(
    provider: SandboxPaymentProvider,
) -> AuthorizationDecision:
    return await provider.authorize(ORDER_ID, Decimal("19.99"), "USD")


class TestSandboxApproval:
    @pytest.mark.asyncio
    async def test_2xx_with_approved_true_authorizes(self) -> None:
        transport = StubTransport(response=(200, b'{"approved": true}'))
        decision = await _authorize(_provider(transport))

        assert decision.approved is True
        assert decision.reason is None

    @pytest.mark.asyncio
    async def test_posts_order_amount_currency_json_within_the_timeout(self) -> None:
        transport = StubTransport(response=(201, b'{"approved": true}'))
        await _authorize(_provider(transport))

        assert len(transport.calls) == 1
        url, payload, timeout = transport.calls[0]
        assert url == GATEWAY_URL
        assert payload == {"order_id": ORDER_ID, "amount": "19.99", "currency": "USD"}
        assert timeout == 2.5


class TestSandboxRejection:
    @pytest.mark.asyncio
    async def test_2xx_with_approved_false_rejects_with_a_reason(self) -> None:
        transport = StubTransport(response=(200, b'{"approved": false}'))
        decision = await _authorize(_provider(transport))

        assert decision.approved is False
        assert isinstance(decision.reason, str) and decision.reason

    @pytest.mark.asyncio
    async def test_non_2xx_rejects_with_a_reason(self) -> None:
        for status in (400, 500, 503):
            transport = StubTransport(response=(status, b"gateway error"))
            decision = await _authorize(_provider(transport))

            assert decision.approved is False
            assert isinstance(decision.reason, str) and decision.reason

    @pytest.mark.asyncio
    async def test_timeout_rejects_without_raising(self) -> None:
        transport = StubTransport(error=TimeoutError("timed out"))
        decision = await _authorize(_provider(transport))

        assert decision.approved is False
        assert isinstance(decision.reason, str) and decision.reason

    @pytest.mark.asyncio
    async def test_connection_error_rejects_without_raising(self) -> None:
        transport = StubTransport(error=ConnectionRefusedError("refused"))
        decision = await _authorize(_provider(transport))

        assert decision.approved is False
        assert isinstance(decision.reason, str) and decision.reason

    @pytest.mark.asyncio
    async def test_malformed_body_rejects_without_raising(self) -> None:
        for body in (b"not json", b'{"approved": "yes"}', b"[]", b"{}"):
            transport = StubTransport(response=(200, body))
            decision = await _authorize(_provider(transport))

            assert decision.approved is False
            assert isinstance(decision.reason, str) and decision.reason

    @pytest.mark.asyncio
    async def test_unexpected_transport_error_rejects_without_raising(self) -> None:
        transport = StubTransport(error=RuntimeError("boom"))
        decision = await _authorize(_provider(transport))

        assert decision.approved is False
        assert isinstance(decision.reason, str) and decision.reason

    @pytest.mark.asyncio
    async def test_missing_gateway_url_rejects_without_calling_transport(self) -> None:
        transport = StubTransport(response=(200, b'{"approved": true}'))
        decision = await _authorize(_provider(transport, url=""))

        assert decision.approved is False
        assert isinstance(decision.reason, str) and decision.reason
        assert transport.calls == []
