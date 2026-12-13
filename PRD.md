# PRD: eventcommerce

A product-quality, event-driven commerce backend portfolio project. It demonstrates clean architecture, bounded contexts, and asynchronous integration without pretending to be a production storefront.

## Vision

Provide a readable, end-to-end commerce reference implementation that can be reviewed, extended, and discussed. The project proves how a small team can model a full buyer journey using bounded contexts, event choreography, and explicit architectural boundaries.

## Problem

Event-driven systems quickly become hard to reason about when vocabulary, ownership, and status are only implicit in code. Stakeholders and contributors need a shared product definition that separates what exists today, what the MVP aims to prove, and what is intentionally future work.

## Personas

- **The Shopper** — a registered user who browses the catalog, adds items to a cart, checks out, and tracks orders. Needs clear, reliable feedback on inventory, payment, and order status.
- **The Store Operator** — a privileged user who manages the catalog, monitors inventory, and confirms or cancels orders. Needs a trusted audit trail and deterministic operational behavior.

## Journeys

| Persona | Journey | Outcome |
|---|---|---|
| Shopper | Register, log in, browse catalog, add to cart, checkout | Order created with reserved inventory and authorized payment |
| Shopper | Receive order status updates | Sees `pending`, `inventory_reserved`, `payment_authorized`, `confirmed`, or `cancelled` with a reason |
| Store Operator | List products, create products, adjust stock, review orders | Catalog and inventory remain consistent across events |
| Store Operator | Inspect payment decisions | Same inputs always produce the same authorization result in the MVP simulation |

## Now

- Modular Python backend in `backend/app/` with `orders`, `inventory`, `payments`, `notifications`, `checkout`, `iam`, `catalog`, and `cart` bounded contexts wired with `dependency-injector`.
- Orders HTTP API (`POST /api/v1/orders`, `GET /api/v1/orders/{order_id}`, `GET /api/v1/orders/{order_id}/timeline`) plus operator-only `POST /api/v1/orders/{order_id}/confirm` and `POST /api/v1/orders/{order_id}/cancel`, and a synchronous checkout at `POST /api/v1/checkout` (retained compatibility boundary).
- Checkout coordinates order creation, inventory reservation, deterministic payment authorization, and order confirmation/cancellation in one request, with durable `Idempotency-Key` handling: a replay returns the cached response, and a reused key with a different payload returns `409`. The event-driven path separately walks the same lifecycle asynchronously (`pending` → `inventory_reserved` → `payment_authorized` → `confirmed`/`cancelled`); the synchronous `pending` → `confirmed` shortcut is preserved.
- Shared event envelope (nine `event_type` literals), event store, and transactional outbox data structures exist; orders, inventory, and payments persist `OrderCreated`, `InventoryReserved`/`InventoryRejected`, `OrderInventoryReserved`, `PaymentAuthorized`/`PaymentRejected`, `OrderPaymentAuthorized`, and terminal `OrderConfirmed`/`OrderCancelled` across the chain.
- Deterministic simulated payment policy (ADR 0005) replaces the former random stub.
- Payment authorization behind a port (`backend/app/modules/payments/domain/authorization.py`) with two adapters selected by `EVENTCOMMERCE_PAYMENT_PROVIDER`: the deterministic simulator (default, unchanged ADR 0005 rule) and an HTTP sandbox gateway (`EVENTCOMMERCE_PAYMENT_GATEWAY_URL`, `EVENTCOMMERCE_PAYMENT_GATEWAY_TIMEOUT_SECONDS`) whose declined, failed, malformed, or unconfigured answers become the ordinary `PaymentRejected` path (ADR 0009).
- Messaging runtime wired into the app lifespan (`backend/app/messaging_runtime.py`, started/stopped by `backend/app/app.py`): outbox scheduler, RabbitMQ publisher, and AMQP consumer with six durable queues; live broker delivery requires RabbitMQ — default suite proves the chain broker-free (`backend/app/tests/runtime/test_chain_e2e.py`), gated CI proves it against a real broker.
- Messaging resilience is delivered: a delivery that keeps failing is retried with `x-attempts`/`x-last-error` headers and then parked in its durable `<queue>.dead` queue on the `order.events.dlx` dead-letter exchange (`EVENTCOMMERCE_RABBITMQ_CONSUMER_MAX_ATTEMPTS`, `EVENTCOMMERCE_RABBITMQ_DEAD_LETTER_EXCHANGE`); an outbox event that cannot be published is parked in the terminal `failed` state with `attempts`, `last_error`, and `failed_at` recorded (`EVENTCOMMERCE_RABBITMQ_OUTBOX_MAX_ATTEMPTS`); and reconnection after a broker restart is owned by the runtime supervisor instead of `connect_robust` (ADR 0008), so shutdown stays bounded (issue #119).
- Observability is delivered: `GET /health` stays a liveness answer, `GET /ready` reports `database` plus `messaging.scheduler`/`messaging.publisher`/`messaging.consumer` and answers `503` when any check is false, and `GET /metrics` exposes the in-process Prometheus counters (`http_requests_total`, `consumer_dispatched_total`, `consumer_handler_failures_total`, `consumer_redelivery_total`, `consumer_dead_lettered_total`, `outbox_published_total`, `outbox_parked_total`). `x-request-id` is accepted or minted per request, echoed on the response, and attached to the one-JSON-object-per-line logs. Operator procedure lives in [docs/RUNBOOK.md](./docs/RUNBOOK.md).
- Notifications are deduplicated: both producers — the synchronous checkout path and the `OrderConfirmed`/`OrderCancelled` consumer on `notifications.order_terminal` — derive the same notification id from `(order_id, status)`, so one terminal status owns exactly one row and a redelivered event changes nothing (`backend/app/modules/notifications/domain/services.py`).
- IAM bounded context (`backend/app/modules/iam/`): `POST /api/v1/iam/register` (shopper-only, `201`/`409`), `POST /api/v1/iam/login` (30-minute HS256 access JWT, generic `401`), and `GET /api/v1/iam/me` (bearer, `200`/`401`); commerce reads/writes enforce owner-or-operator access from the JWT subject.
- Operator provisioning (`backend/app/cli.py`): `eventcommerce-cli grant-operator --email <email>` / `revoke-operator` (equivalently `uv run python -m app.cli ...`) sets the `operator` role on an existing account in place, because registration creates shoppers only; an unknown account exits `1` with `No account for <email>. Create it first with POST /api/v1/iam/register.`
- Catalog bounded context (`backend/app/modules/catalog/`): public `GET /api/v1/catalog` (active-only browse) and `GET /api/v1/catalog/{product_id}` (detail; missing and inactive share one `404`), plus operator `POST /api/v1/catalog` / `PATCH /api/v1/catalog/{product_id}` product management. Catalog creation seeds an inventory row at zero stock; operators adjust stock via `POST /api/v1/inventory/{product_id}/adjust`.
- Cart bounded context (`backend/app/modules/cart/`): `GET /api/v1/cart` (lazily created), `POST /api/v1/cart/items`, `PATCH` / `DELETE /api/v1/cart/items/{product_id}` — one persisted cart per authenticated shopper, owner-scoped by the JWT subject, with live subtotal from active catalog prices.
- Checkout accepts either the inline `{items, amount, currency}` shape or an optional `cart_id` alone, deriving lines, amount, and currency from authoritative catalog pricing; the JWT subject stays authoritative for ownership.
- Shopper storefront in `frontend/` (React/Vite): catalog browse/detail, authenticated persisted cart, cart-backed synchronous checkout (`{cart_id}` alone with a fresh `Idempotency-Key` per attempt; terminal `confirmed`/`cancelled` in one request; form state preserved through recoverable 404/409/422/500 errors), and order tracking at `/orders/:id` with the exact five statuses, chronological timeline, cancellation reason, and manual refresh rather than live polling. Auth shell with login/register and route-guarded shopper pages.
- Operator console in `frontend/` (`/operator/catalog`, `/operator/orders`, `/operator/payments` behind the `operator` role): catalog list including inactive products with product creation, edit, and stock-adjust actions, order queue with status/date filters and confirm/cancel actions reusing the delivered operator routes, and a payment simulation panel over the deterministic policy. On-demand reads with manual refresh rather than live updates; no dashboards, analytics, or user administration.

## MVP Target

The shopper journey is delivered on a single event-driven backend. Checkout (inline and `cart_id` shapes), deterministic simulated payments, catalog browse/manage, owner-scoped carts, the shared event/outbox/idempotency primitives, IAM (register/login/me with shopper-only registration, 30-minute access JWT, and owner-or-operator commerce protection), the messaging runtime (outbox scheduler + RabbitMQ publisher + AMQP consumer wired into the app lifespan; live delivery requires RabbitMQ), the five-state order lifecycle with confirm/cancel routes, and the React/Vite shopper storefront (catalog browse/detail, authenticated cart, cart-backed synchronous checkout with per-attempt idempotency, order tracking with exact five statuses/timeline and manual refresh) are already delivered (see [Now](#now)); the following close out the MVP:

- **Orders** reach the full five-state lifecycle (`pending`, `inventory_reserved`, `payment_authorized`, `confirmed`, `cancelled`) driven by event choreography, with operator-only confirm/cancel routes. (Delivered)
- **Inventory** reserves and releases stock across the five-state lifecycle, including payment-rejection compensation. (Delivered)
- **Notifications** react to terminal `OrderConfirmed`/`OrderCancelled` across the five-state lifecycle. (Delivered)

## Future

- Saga orchestration: a coordinator with compensation visibility over the delivered choreography.
- Production deployment and operations: hosting, SLA, secret management, and alerting.

## Business Rules

- A checkout can only be submitted when every cart line has available inventory. (Now)
- Inventory is reserved before payment authorization is attempted. (Now)
- Payment authorization must be deterministic: identical inputs always return the same result. (Now)
- Delivered — five-state lifecycle: order state transitions are `pending` → `{inventory_reserved, cancelled}`, `inventory_reserved` → `{payment_authorized, cancelled}`, and `payment_authorized` → `{confirmed, cancelled}` (plus idempotent self-transitions and the synchronous `pending` → `confirmed` shortcut); no other transitions are allowed.
- Consumers must be idempotent: processing the same event twice must not duplicate side effects. (Now: checkout path and wired AMQP handlers commit handler + `processed_events` in one per-message transaction; live delivery requires RabbitMQ)
- JWT tokens carry roles; role authorization is enforced at API boundaries. (Now: 30-minute access JWT; registration is shopper-only; commerce reads/writes enforce owner-or-operator from the JWT subject)

## Non-goals

- Real card processing or PCI compliance in the MVP; the `sandbox` provider is an HTTP integration seam, not a payment integration (no gateway credentials, no gateway-side idempotency key, no retry, no circuit breaker).
- Production deployment/operations of the AMQP runtime: the runtime is wired and gated CI proves integration, but live delivery requires RabbitMQ and no production SLA, on-call, hosting, or secret-management claim is made.
- Mobile app or public SaaS operations.
- Production-grade observability: `/ready`, `/metrics`, and the JSON request log are delivered, but the counters are in-process and reset on restart, with no exporter, persistence, dashboards, or alerting, and no SLA or multi-region claim.
- Saga orchestration: choreography remains the coordination model, so distributed compensations are traced through events rather than a coordinator.
- Automated recovery of parked work: a parked delivery is replayed by republishing it in RabbitMQ and a parked outbox event by resetting its row, both by an operator following `docs/RUNBOOK.md`; there is no automatic drain, replay tool, or expiry, and the attempt bounds are per process.
- IAM abuse controls and production readiness: rate limiting on register/login and refresh-token rotation are delivered (in-process limiter and opaque rotating refresh tokens, both settings-driven; see ADR 0007), and no production secret-management or hardening claim.

## Metrics

- **Order state correctness** (Now): 100% of simulated orders end in a valid terminal state following the transitions in `backend/app/modules/orders/domain/services.py` (`pending` → `inventory_reserved` → `payment_authorized` → `confirmed`/`cancelled`, with the synchronous `pending` → `confirmed` shortcut and idempotent self-transitions).
- **Payment simulation reproducibility** (Now): a fixed input set produces the same authorization result across repeated runs.
- **Consumer idempotency** (Now: checkout path and wired AMQP handlers): replaying an `Idempotency-Key` or redelivering a wired event produces no duplicate order, inventory, or payment records; proven broker-free by `backend/app/tests/runtime/test_chain_e2e.py`, live delivery requires RabbitMQ.
- **End-to-end checkout latency** (MVP Target): p95 under 500 ms for the deterministic MVP path in local tests; benchmark evidence in `docs/BENCHMARK.md` (recorded local run: p95 96.70 ms over the 43 confirmed samples of 50 attempts, verdict PASS).

## Glossary

Domain terms and event vocabulary are owned by the [Glossary](./docs/GLOSSARY.md). Architecture decisions are recorded in the [Decision Records](./docs/adr/). Target UX flows live in [DESIGN.md](./DESIGN.md).
