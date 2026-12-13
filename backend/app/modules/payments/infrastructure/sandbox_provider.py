"""HTTP sandbox authorization adapter (S10).

Posts ``{order_id, amount, currency}`` to the configured gateway, bounded by
the configured timeout, and maps every outcome to an
``AuthorizationDecision``. The adapter never raises into the payment
consumer: an outage becomes a rejected payment, which the existing
compensation path already handles.
"""

import asyncio
import json
from collections.abc import Callable
from decimal import Decimal
from urllib import request as urllib_request

from app.modules.payments.domain.authorization import AuthorizationDecision

HttpPostTransport = Callable[[str, bytes, float], tuple[int, bytes]]

REASON_NOT_CONFIGURED = "payment gateway is not configured"
REASON_REQUEST_FAILED = "payment gateway request failed"
REASON_MALFORMED = "malformed payment gateway response"
REASON_DECLINED = "payment gateway declined the payment"


def urllib_post(url: str, body: bytes, timeout: float) -> tuple[int, bytes]:
    """POST ``body`` to ``url`` and return ``(status, response_body)``."""
    request = urllib_request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib_request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib_request.HTTPError as error:
        return error.code, error.read()


class SandboxPaymentProvider:
    """HTTP gateway provider used when ``payment_provider=sandbox``."""

    def __init__(
        self,
        gateway_url: str,
        timeout_seconds: float = 5.0,
        transport: HttpPostTransport = urllib_post,
    ) -> None:
        self._gateway_url = gateway_url
        self._timeout_seconds = timeout_seconds
        self._transport = transport

    async def authorize(
        self, order_id: str, amount: Decimal, currency: str
    ) -> AuthorizationDecision:
        if not self._gateway_url:
            return AuthorizationDecision(False, REASON_NOT_CONFIGURED)
        body = json.dumps(
            {"order_id": order_id, "amount": f"{amount:.2f}", "currency": currency}
        ).encode("utf-8")
        try:
            status, raw_body = await asyncio.to_thread(
                self._transport, self._gateway_url, body, self._timeout_seconds
            )
        except Exception as error:  # never raise into the consumer
            return AuthorizationDecision(False, f"{REASON_REQUEST_FAILED}: {error}")
        if not 200 <= status < 300:
            return AuthorizationDecision(
                False, f"{REASON_REQUEST_FAILED}: status {status}"
            )
        try:
            payload = json.loads(raw_body)
        except (ValueError, UnicodeDecodeError):
            return AuthorizationDecision(False, REASON_MALFORMED)
        if not isinstance(payload, dict) or not isinstance(
            payload.get("approved"), bool
        ):
            return AuthorizationDecision(False, REASON_MALFORMED)
        if not payload["approved"]:
            return AuthorizationDecision(False, REASON_DECLINED)
        return AuthorizationDecision(True)
