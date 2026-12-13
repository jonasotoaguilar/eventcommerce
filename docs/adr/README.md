# Architecture Decision Records

## Purpose

This directory records significant architecture and product decisions for EventCommerce. Each record is a decision, not a log entry.

## Status rules

| Status | Meaning |
|--------|---------|
| **Accepted (current implementation)** | The decision is implemented and live in the working tree. |
| **Partially implemented** | The pattern is accepted and proven in at least one place, but not replicated everywhere. |
| **Accepted (MVP Target)** | The decision is approved for the MVP vertical slice but has no implementation yet. |
| **Deprecated / Superseded** | Replaced by a newer ADR; not used for this foundation set. |

The status column is **independent of the horizon tags** in `PRD.md`. `Now` / `MVP Target` / `Future` describe planning buckets; the ADR status describes the implementation state of that decision.

## Index

| # | Title | Status |
|---|-------|--------|
| 0001 | [Use a shared event store](./0001-use-shared-event-store.md) | Accepted (current implementation) |
| 0002 | [Use event choreography](./0002-use-choreography.md) | Delivered (runtime wired; broker liveness via gated CI; no production-operation claim) |
| 0003 | [Use dependency-injector for DI](./0003-use-dependency-injector.md) | Accepted (current implementation) |
| 0004 | [Own IAM as a bounded context](./0004-own-iam-context.md) | Accepted (current implementation) |
| 0005 | [Use deterministic simulated payments](./0005-use-deterministic-simulated-payments.md) | Accepted (current implementation) |
| 0006 | [Use a dedicated operator read model](./0006-use-dedicated-operator-read-model.md) | Accepted (current implementation) |
| 0007 | [Harden credentials and dependencies](./0007-harden-credentials-and-dependencies.md) | Mixed (all four decisions delivered: rate limiting, dependency remediation, refresh-token rotation, router bump) |
| 0008 | [Own messaging resilience](./0008-own-messaging-resilience.md) | Accepted (current implementation) |
| 0009 | [Use a payment provider port](./0009-use-payment-provider-port.md) | Accepted (current implementation) |

## Interpretation

- **Now** — code exists and is wired enough to be exercised.
- **MVP Target** — approved for the next vertical slice, no code yet.
- **Future** — not committed; may be revisited.

See [PRD.md](../../PRD.md) for product scope.
