# EventCommerce Backend

Python backend for EventCommerce with:

- uv
- FastAPI
- Pydantic Settings
- SQLAlchemy (async)
- dependency-injector
- Pyrefly

## Run

```bash
uv sync
cp .env.example .env
docker compose up -d postgres rabbitmq
uv run alembic upgrade head
uv run eventcommerce-backend
```

Default expected database:

```env
EVENTCOMMERCE_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/eventcommerce
```

## Test and quality

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run pyrefly check
```

The default suite runs broker-free. Real-broker proof is gated behind one
variable and needs both services up; when it is set to `1` the gated tests fail
instead of skipping:

```bash
EVENTCOMMERCE_RUN_RABBITMQ_INTEGRATION=1 uv run pytest
```

## Operations

Full procedure: [`docs/RUNBOOK.md`](../docs/RUNBOOK.md).

| Endpoint | Answers |
|---|---|
| `GET /health` | Liveness only: the process answers HTTP. |
| `GET /ready` | Readiness: `database` plus `messaging.scheduler`, `messaging.publisher` and `messaging.consumer`; `503` when any check is false. |
| `GET /metrics` | In-process Prometheus counters: `http_requests_total`, `consumer_dispatched_total`, `consumer_handler_failures_total`, `consumer_redelivery_total`, `consumer_dead_lettered_total`, `outbox_published_total`, `outbox_parked_total`. |

Logs are one JSON object per line (`ts`, `level`, `logger`, `message`, plus
`request_id` while handling a request). `x-request-id` is accepted or minted per
request and echoed on the response (`app/shared/observability/`). Metrics are
process-local counters with no exporter or persistence, so they reset on
restart.

Messaging resilience (`app/shared/messaging/consumer.py`,
`app/shared/messaging/outbox_worker.py`, `app/messaging_runtime.py`):

| Setting | Default | Effect |
|---|---|---|
| `EVENTCOMMERCE_RABBITMQ_CONSUMER_MAX_ATTEMPTS` | `5` | Failed deliveries before the message is parked in `<queue>.dead`. |
| `EVENTCOMMERCE_RABBITMQ_DEAD_LETTER_EXCHANGE` | `order.events.dlx` | Durable `DIRECT` exchange the `<queue>.dead` parking queues bind to. |
| `EVENTCOMMERCE_RABBITMQ_OUTBOX_MAX_ATTEMPTS` | `10` | Failed publishes before the `outbox_events` row is parked as `failed`. |

A parked delivery keeps its `event_type`, `aggregate_id`, `message_id`,
`x-attempts` and `x-last-error` headers; a parked outbox event keeps `attempts`,
`last_error` and `failed_at`. Reconnection after a broker restart is owned by
the runtime supervisor, which is what keeps shutdown bounded (issue #119, ADR
0008).

Payment provider (`app/modules/payments/infrastructure/provider_factory.py`):

| Setting | Default | Effect |
|---|---|---|
| `EVENTCOMMERCE_PAYMENT_PROVIDER` | `simulated` | `simulated` (deterministic, no network) or `sandbox` (HTTP gateway). |
| `EVENTCOMMERCE_PAYMENT_GATEWAY_URL` | empty | Endpoint the sandbox adapter posts to. |
| `EVENTCOMMERCE_PAYMENT_GATEWAY_TIMEOUT_SECONDS` | `5.0` | Per-request timeout for the sandbox adapter. |

Operator provisioning — registration creates shoppers only, so the `operator`
role comes from the CLI (`app/cli.py`), which updates an existing account in
place:

```bash
uv run eventcommerce-cli grant-operator --email operator@example.com
uv run eventcommerce-cli revoke-operator --email operator@example.com
# or: uv run python -m app.cli grant-operator --email operator@example.com
```

## Structure

### Order lifecycle (delivered)

- Five states (`pending`, `inventory_reserved`, `payment_authorized`, `confirmed`, `cancelled`) with transitions owned by `backend/app/modules/orders/domain/services.py`; the synchronous `POST /api/v1/checkout` keeps the `pending` → `confirmed` compatibility shortcut.
- Event-driven path: `OrderCreated` → inventory reservation → `inventory_reserved`/`cancelled`, `OrderInventoryReserved` → catalog-derived payment authorization → `payment_authorized`/`cancelled` (rejection releases inventory), `OrderPaymentAuthorized` → `confirmed`, terminal `OrderConfirmed`/`OrderCancelled` → notifications. Wiring lives in `backend/app/messaging_runtime.py` (six queues on the durable `order.events` TOPIC exchange).
- Operator-only `POST /api/v1/orders/{order_id}/confirm` (`payment_authorized` → `confirmed`) and `POST /api/v1/orders/{order_id}/cancel` (from `pending`/`inventory_reserved`/`payment_authorized`); see `backend/app/modules/orders/api/routes.py`.

```text
app/
  cli.py            — operator provisioning CLI
  modules/
    orders/
      api/            — routes.py, schemas.py, container.py
      application/
      domain/
      infrastructure/
    iam/
      api/            — routes.py, schemas.py, container.py
    catalog/
      api/            — routes.py, schemas.py, container.py
    cart/
      api/            — routes.py, schemas.py, container.py
    checkout/
      api/
      application/
    inventory/
      api/
      application/
      domain/
      infrastructure/
    payments/
      api/
      application/
      domain/
      infrastructure/
    notifications/
      api/
      application/
      domain/
      infrastructure/
    operator/
      api/            — read-only console reads
      application/
  shared/
    config/
    db/
    events/           — shared event store (domain_events)
    messaging/        — envelope, outbox, idempotency, publisher, worker, consumer
    observability/    — in-process metrics, JSON logs, request id
```

Modules follow a flat layout: `api/routes.py`, `api/schemas.py`, and `api/container.py` (dependency-injector) instead of nested `api/routes/v1/router.py`. Migrations live in `alembic/versions/`.
