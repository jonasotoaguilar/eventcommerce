# ADR 0009: Use a payment provider port

## Status

Accepted (current implementation)

## Context

`PRD.md` `## Future` listed "Real payment provider adapter." The payments context answered authorization with a policy function called directly by `AuthorizePayment` — first a random stub, then the deterministic simulated policy from [ADR 0005](./0005-use-deterministic-simulated-payments.md). There was no seam where a different answer could come from: no port, no adapter selected by configuration, and no way to exercise a network-dependent provider without editing the use case. ADR 0005 also fixed a rule that must survive the change: with the simulator selected, identical `(order_id, amount, currency)` inputs always yield the same decision, and the domain policy is not touched.

## Decision

The payments context owns the question and delegates the answer.

- Port: `PaymentAuthorizationPort` with `authorize(order_id, amount, currency) -> AuthorizationDecision`, where `AuthorizationDecision(approved, reason)` carries the answer and, when rejected, the reason (`backend/app/modules/payments/domain/authorization.py`).
- Adapter 1, default: `SimulatedPaymentProvider` wraps `is_payment_approved` unchanged, so determinism is exactly the ADR 0005 rule and no network call exists.
- Adapter 2, opt-in: `SandboxPaymentProvider` posts `{order_id, amount, currency}` to `EVENTCOMMERCE_PAYMENT_GATEWAY_URL` under `EVENTCOMMERCE_PAYMENT_GATEWAY_TIMEOUT_SECONDS`, and maps every outcome — `2xx` with a boolean `approved`, declined, non-`2xx`, malformed body, exception — to an `AuthorizationDecision`. It never raises into the payment consumer; a rejection is the ordinary `PaymentRejected` path, so inventory compensation and order cancellation already handle it.
- Selection: `build_authorization_provider` reads `EVENTCOMMERCE_PAYMENT_PROVIDER`; it is the `authorization_provider` factory of the payments and checkout containers, so the adapter is chosen when the authorization use case is built. `simulated` is the default, `sandbox` is the opt-in, and the settings field is a `Literal["simulated", "sandbox"]`, so a mistyped value fails at startup rather than silently selecting an adapter (`backend/app/modules/payments/infrastructure/provider_factory.py`).

Determinism per adapter: the simulator returns the same decision for the same input by construction, on every run and in every process. The sandbox adapter makes no such promise — its answer is whatever the configured gateway returns — so the documented determinism rule is a property of the selected adapter, and the default stays the deterministic one.

## Options considered

| Option | Assessment |
|--------|------------|
| Keep the policy call inside the use case | No seam, no configuration, and no place for an HTTP adapter; the PRD item stays open. Rejected. |
| Port + simulator only | Deterministic and testable, but does not deliver the requested adapter. Rejected as a partial answer. |
| Port + simulator default + HTTP sandbox adapter | Delivers the adapter without changing the default behaviour or the domain policy; the determinism rule stays with the simulator. Chosen. |
| Make the sandbox adapter the default | Needs a gateway URL and network for every demo, test and CI run, and breaks the ADR 0005 reproducibility rule. Rejected. |
| Raise on gateway failure so the delivery retries | Turns an outage into an infinite redelivery loop with no terminal outcome; rejection is the behaviour the existing compensation path already handles. Rejected. |

## Consequences

- **Positive**: the seam exists — a provider is configuration, not a code edit — and the default path is unchanged, deterministic, and broker-free.
- **Positive**: a gateway outage has a defined outcome: a rejected payment, a released reservation, and a cancelled order with the reason recorded, instead of a stuck delivery.
- **Negative**: `sandbox` is an integration adapter, not a payment integration: no credentials, no gateway-side idempotency key, no retry, no circuit breaker, and no PCI scope. A rejection caused by an outage is indistinguishable in the order timeline from a decline except by the reason string.
- **Negative**: the sandbox adapter posts from a worker thread (`asyncio.to_thread` over `urllib`) bounded only by the configured timeout; a slow gateway therefore holds the payment consumer's prefetch slot until it answers.
- **Neutral**: the simulator remains the default, so the documented determinism rule and the ADR 0005 references stay valid.

## References

- [PRD.md](../../PRD.md) — Future / Business Rules (deterministic authorization)
- [ADR 0005](./0005-use-deterministic-simulated-payments.md) — deterministic simulated payments
- [docs/RUNBOOK.md](../RUNBOOK.md) — provider settings and outage behaviour
- `backend/app/modules/payments/domain/authorization.py` — port and decision
- `backend/app/modules/payments/domain/policy.py` — deterministic approval policy
- `backend/app/modules/payments/application/authorize_payment.py` — use case over the port
- `backend/app/modules/payments/infrastructure/provider_factory.py` — settings-driven selection
- `backend/app/modules/payments/infrastructure/simulated_provider.py` — deterministic default adapter
- `backend/app/modules/payments/infrastructure/sandbox_provider.py` — HTTP sandbox adapter
