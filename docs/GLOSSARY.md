# Glossary

Canonical domain and event vocabulary for `eventcommerce`. Use this document to keep product and implementation language aligned. Product intent lives in [PRD.md](../PRD.md); target UX lives in [DESIGN.md](../DESIGN.md).

## Usage

- Reference these terms when writing code, docs, tests, or ADRs.
- Keep product narrative in the PRD; keep event ownership and state rules here.
- Update this file when a code contract changes (event name, status value, bounded context, stack component).

## Domain terms

| Term | Definition | Horizon |
|---|---|---|
| Bounded context | A module that owns its own domain model, data, and invariants (e.g., `orders`, `inventory`, `checkout`). | Now / Target |
| Event envelope | The canonical wire format that carries event metadata and payload across contexts. Defined at `backend/app/shared/messaging/envelope.py` and carried across contexts by the wired runtime (publisher + AMQP consumer); live delivery requires RabbitMQ. | Now |
| Choreography | Contexts react to published events rather than following a central orchestrator. Wired at runtime (`backend/app/messaging_runtime.py` + `backend/app/shared/messaging/consumer.py`); see Consumer wiring. | Now |
| Transactional outbox | Events are persisted atomically with business state, then forwarded to a broker. Emission (`outbox_events`) and forwarding (outbox scheduler + RabbitMQ publisher in `backend/app/messaging_runtime.py`) are wired; live delivery requires RabbitMQ. | Now |
| Idempotency | Processing the same event twice must not duplicate side effects. Implemented for the checkout path (`processed_events`) and enforced per-message by the wired AMQP handlers in the same consumer transaction. | Now |
| Deterministic simulated payment | A payment provider that returns the same authorization result for the same inputs. Implemented in `backend/app/modules/payments/domain/policy.py` (ADR 0005). | Now |
| Principal | The authenticated caller carried as `CurrentUser` after bearer verification (`backend/app/modules/iam/api/dependencies.py`, `backend/app/modules/iam/application/tokens.py`). | Now |
| Shopper | The default role assigned at registration (`backend/app/modules/iam/application/register_user.py`); owns only its own commerce resources. | Now |
| Operator | The privileged role allowed alongside the owner on commerce reads, required alone on `POST /api/v1/orders/{order_id}/confirm` and `POST /api/v1/orders/{order_id}/cancel` (`backend/app/modules/orders/api/routes.py`), and required alone on the `GET /api/v1/operator/*` reads (`backend/app/modules/operator/api/routes.py`) backing the delivered operator console (catalog with stock editing, order queue with confirm/cancel, payment simulation panel; on-demand reads, no dashboards, analytics, or user administration). | Now |
| Subject | The JWT `sub`/`user_id` identifying the caller; commerce derives ownership from it instead of trusting client-sent IDs. | Now |
| Bearer | The HTTP `Authorization: Bearer <access_token>` credential verified by `get_current_user` (`401` when missing, invalid, or expired). | Now |
| Credential rate-limit budget | The in-process sliding-window allowance on the credential routes: login allows 10 attempts per account plus 60 per origin per 60-second window, registration allows 20 per origin per 60 seconds, configured through `EVENTCOMMERCE_LOGIN_RATE_LIMIT_*` / `EVENTCOMMERCE_REGISTER_RATE_LIMIT_*` and enforced in `backend/app/modules/iam/api/rate_limit.py` (`429` + `Retry-After` past the limit). Per process: more than one replica multiplies the effective budget. | Now |
| Refresh-token family | The set of refresh tokens descended from one login, sharing one absolute expiry: exchanging a token consumes it, and replaying a consumed token revokes the whole family (see ADR 0007). Implemented at `backend/app/modules/iam/application/refresh_tokens.py` behind `POST /api/v1/iam/refresh`. | Now |

### Bounded contexts

**Current contexts** (`backend/app/modules/`):

- `orders` — order lifecycle and state machine.
- `checkout` — synchronous commerce orchestrator (`POST /api/v1/checkout`; inline items or `cart_id` with catalog-derived pricing; retained compatibility boundary alongside the async path).
- `inventory` — stock reservation and release with row-level locking; operator stock adjustment.
- `payments` — authorization and failure handling behind a deterministic policy.
- `notifications` — terminal-order notification records: one row per `(order_id, status)`, derived by `terminal_notification_id` so the synchronous checkout path and the `OrderConfirmed`/`OrderCancelled` consumer converge instead of duplicating.
- `iam` — JWT authentication and role authorization.
- `catalog` — product browsing (public active-only) and operator product management; creation seeds the inventory row.
- `cart` — one persisted cart per authenticated shopper with live subtotal from catalog prices.
- `operator` — read-only console support (`GET /api/v1/operator/orders`, `GET /api/v1/operator/catalog`, `GET /api/v1/operator/payments/simulation`); queue totals are projected from the latest payment per order and stay `null` when the order has no payment.

**Target contexts** (MVP): no new bounded contexts remain; the five-state `orders` lifecycle is delivered (see Order status).

## Events

The shared envelope at `backend/app/shared/messaging/envelope.py` defines the canonical `event_type` literal: `OrderCreated`, `InventoryReserved`, `InventoryRejected`, `OrderInventoryReserved`, `PaymentAuthorized`, `PaymentRejected`, `OrderPaymentAuthorized`, `OrderConfirmed`, and `OrderCancelled`. The shared event store (`backend/app/shared/events/`) persists timeline events; the transactional outbox (`backend/app/shared/messaging/outbox_repository.py`) persists events for later forwarding. Only the `orders` context defines domain event dataclasses today (`backend/app/modules/orders/domain/events.py`); inventory, payments, and notifications have no per-module events module.

### Current events (Now)

| Event | Meaning | Producer | Consumer | Code path |
|---|---|---|---|---|
| `OrderCreated` | A shopper submitted a checkout and an order aggregate was created. | `orders` (via `CreateOrder`) | `ProcessInventoryReservation` via `inventory.order_created` | `backend/app/modules/orders/domain/events.py`; persisted to `domain_events` and `outbox_events` |
| `OrderConfirmed` | The order reached the `confirmed` terminal state. | `orders` (via `FinalizePaymentAuthorized` / `ConfirmOrder`) and `checkout` (synchronous path) | `ProcessOrderNotification` via `notifications.order_terminal` (plus the checkout path, which derives the same notification id) | Outbox writes in `backend/app/modules/orders/application/finalize_payment_authorized.py`, `backend/app/modules/orders/application/confirm_order.py`, and `backend/app/modules/checkout/application/checkout.py` |
| `OrderCancelled` | The order reached the `cancelled` terminal state. | `orders` (via `ProcessOrderInventoryResult` / `ProcessOrderPaymentResult` / `CancelOrder`) and `checkout` (synchronous path) | `ProcessOrderNotification` via `notifications.order_terminal`; inventory release (on payment failure) | Outbox writes in `backend/app/modules/orders/application/process_inventory_result.py`, `backend/app/modules/orders/application/process_payment_result.py`, `backend/app/modules/orders/application/cancel_order.py`, and `backend/app/modules/checkout/application/checkout.py` |
| `InventoryReserved` | Requested stock was reserved successfully. | `inventory` (via `ProcessInventoryReservation`) | `ProcessOrderInventoryResult` via `orders.inventory_result` | Envelope literal; `orders/domain/events.py` dataclass |
| `InventoryRejected` | Requested stock could not be reserved. | `inventory` (via `ProcessInventoryReservation`) | `ProcessOrderInventoryResult` via `orders.inventory_result` | Envelope literal; `orders/domain/events.py` dataclass |
| `OrderInventoryReserved` | Internal order-owned event staging payment authorization after the durable `inventory_reserved` transition. | `orders` (via `ProcessOrderInventoryResult`) | `ProcessOrderInventoryReserved` via `payments.inventory_reserved` | `backend/app/modules/orders/domain/events.py` |
| `PaymentAuthorized` | Payment was authorized against authoritative catalog totals. | `payments` (via `ProcessOrderInventoryReserved`) | `ProcessOrderPaymentResult` via `orders.payment_result` | `backend/app/modules/payments/application/process_inventory_reserved.py` |
| `PaymentRejected` | Payment authorization failed (catalog or provider reason). | `payments` (via `ProcessOrderInventoryReserved`) | `ProcessOrderPaymentResult` + inventory compensation via `orders.payment_result` | `backend/app/modules/payments/application/process_inventory_reserved.py` |
| `OrderPaymentAuthorized` | Internal order-owned event staging confirmation after the durable `payment_authorized` transition. | `orders` (via `ProcessOrderPaymentResult`) | `FinalizePaymentAuthorized` via `orders.payment_authorized` | `backend/app/modules/orders/domain/events.py` |

### Consumer wiring (Now)

The choreography runtime wires these events to consumers through the outbox, RabbitMQ publisher, and AMQP consumer (`backend/app/messaging_runtime.py`, durable `order.events` TOPIC exchange): `inventory.order_created` carries `OrderCreated` → `ProcessInventoryReservation`; `orders.inventory_result` carries `InventoryReserved`/`InventoryRejected` → `ProcessOrderInventoryResult`; `payments.inventory_reserved` carries `OrderInventoryReserved` → `ProcessOrderInventoryReserved` (catalog-derived authorization); `orders.payment_result` carries `PaymentAuthorized`/`PaymentRejected` → `ProcessOrderPaymentResult` (+ inventory compensation on rejection); `orders.payment_authorized` carries `OrderPaymentAuthorized` → `FinalizePaymentAuthorized`; `notifications.order_terminal` carries `OrderConfirmed`/`OrderCancelled` → `ProcessOrderNotification`. The synchronous checkout path is retained as the compatibility boundary alongside the wired consumers. Live broker delivery requires RabbitMQ (gated CI integration); the default suite proves the chain broker-free (`backend/app/tests/runtime/test_chain_e2e.py`).

## State vocabulary

### Order status

Order statuses are `pending`, `inventory_reserved`, `payment_authorized`, `confirmed`, and `cancelled`. The allowed transitions are defined by `can_transition` in `backend/app/modules/orders/domain/services.py`: the event-driven path walks `pending` → `inventory_reserved` → `payment_authorized` → `confirmed`/`cancelled`, while the synchronous checkout keeps the `pending` → `confirmed` compatibility shortcut.

| From | To | Allowed | Notes |
|---|---|---|---|
| `pending` | `pending` | Yes | Idempotent self-transition. |
| `pending` | `inventory_reserved` | Yes | Reached by the event-driven inventory result. |
| `pending` | `confirmed` | Yes | Synchronous checkout compatibility shortcut only. |
| `pending` | `cancelled` | Yes | Reached when stock is rejected or an operator cancels; payment rejection is handled from `inventory_reserved`. |
| `inventory_reserved` | `inventory_reserved` | Yes | Idempotent self-transition. |
| `inventory_reserved` | `payment_authorized` | Yes | Reached by the event-driven payment result. |
| `inventory_reserved` | `cancelled` | Yes | Payment rejection or operator cancel. |
| `payment_authorized` | `payment_authorized` | Yes | Idempotent self-transition. |
| `payment_authorized` | `confirmed` | Yes | Reached by the payment-authorized finalizer or the operator confirm route. |
| `payment_authorized` | `cancelled` | Yes | Operator cancel. |
| `confirmed` | `confirmed` | Yes | Idempotent self-transition; terminal state. |
| `cancelled` | `cancelled` | Yes | Idempotent self-transition; terminal state. |
| `confirmed` | any other | No | Terminal state. |
| `cancelled` | any other | No | Terminal state. |

The five-state lifecycle is delivered: `pending` → `inventory_reserved` → `payment_authorized` → `confirmed`/`cancelled`, with cancellation allowed from each non-terminal state per the table above.

## Maintenance

1. A code-contract change (event name, order status, bounded-context name, stack component) must update this glossary and any affected root doc in the same change.
2. The **Current events** table reflects the shared envelope `event_type` literal in `backend/app/shared/messaging/envelope.py`, the domain event dataclasses in `backend/app/modules/orders/domain/events.py`, and the outbox emissions from the checkout path and the lifecycle consumers. Keep it in sync with those files.
3. The **Order status** transitions must match `backend/app/modules/orders/domain/services.py` exactly.
4. Do not describe undeployed messaging capabilities as live. Broker delivery requires RabbitMQ; production deployment and operations are out of scope (no such claim is made here).
