# Operator runbook

How to read the health, metrics and log surfaces of the running backend, what
the messaging runtime does when the broker drops, and what to do with a parked
message or a parked outbox event. Every endpoint, counter, header, queue and
setting named here exists in the code cited next to it.

Scope: local and CI operation of the delivered runtime. Production deployment,
SLA guarantees and alerting are out of scope (see [PRD.md](../PRD.md) →
`## Non-goals`).

## Liveness and readiness

| Endpoint | Answers | `200` body | Code |
|---|---|---|---|
| `GET /health` | Liveness: the process is up and answering HTTP. | `{"status": "ok", "service": "<app_name>"}` | `backend/app/app.py` |
| `GET /ready` | Readiness: the dependencies this process needs are usable. | `{"status": "ready", "checks": {...}}` | `backend/app/app.py` |
| `GET /metrics` | Prometheus text exposition of the process counters. | Counter series, one per line | `backend/app/app.py` |

`/health` never checks a dependency, so a `200` from it means only that the
process answers. `/ready` reports four checks and answers `503` —
`{"status": "not_ready", "checks": {...}}` — when any of them is false:

| Check key | True when | Evidence on failure |
|---|---|---|
| `database` | `SELECT 1` succeeds on the application engine (`backend/app/app.py`, `_database_ready`). | Warning log `readiness_database_unavailable`. |
| `messaging.scheduler` | The outbox scheduler task owned by the runtime is still running (`MessagingRuntime.status`). | `messaging_outbox_scheduler_failed`, or the runtime was stopped. |
| `messaging.publisher` | The publisher connection is up; reports `true` when no publisher is configured (`backend/app/messaging_runtime.py`). | `messaging_publisher_connection_lost`, then a retry log line per attempt. |
| `messaging.consumer` | The consumer is connected and consuming; reports `true` when no consumer is configured. | `messaging_consumer_connection_lost`, then a retry log line per attempt. |

```bash
curl -s localhost:8000/health
curl -s -o /dev/null -w '%{http_code}\n' localhost:8000/ready
curl -s localhost:8000/ready | python -m json.tool
```

A broker that is down at startup does not stop the process: the supervisor
keeps retrying, `/health` stays `200`, and `/ready` answers `503` with
`messaging.publisher` and/or `messaging.consumer` false.

## Metrics

`GET /metrics` renders the in-process counters from
`backend/app/shared/observability/metrics.py` in the Prometheus text format
(`Content-Type: text/plain; version=0.0.4; charset=utf-8`). There is no client
library, no exporter and no persistence: the process keeps its counters and
renders them on scrape. Values are process-local and reset on restart, and a
series appears only after its first increment, so an empty `/metrics` means
"nothing has happened since start", not "exporter is broken".

| Counter | Labels | Incremented when | Code |
|---|---|---|---|
| `http_requests_total` | `method`, `status_class` | An HTTP request finishes, whatever its status (the `/metrics` scrape counts itself, so its own series lands in the next scrape). | `backend/app/shared/observability/middleware.py` |
| `consumer_dispatched_total` | `queue` | A well-formed delivery is handed to its binding handler. | `backend/app/shared/messaging/consumer.py` |
| `consumer_handler_failures_total` | `queue` | A binding handler raised; the delivery is then retried or parked. | `backend/app/shared/messaging/consumer.py` |
| `consumer_redelivery_total` | `queue` | A failed delivery was republished for another attempt. | `backend/app/shared/messaging/consumer.py` |
| `consumer_dead_lettered_total` | `queue` | A delivery was parked; the label is the dead-letter routing key, which is the binding queue name for handler failures and known malformed headers, and `order.events.unroutable` when the `event_type` is unreadable. | `backend/app/shared/messaging/consumer.py` |
| `outbox_published_total` | — | The outbox worker published one event. | `backend/app/shared/messaging/outbox_worker.py` |
| `outbox_parked_total` | — | The outbox worker parked one event in the terminal `failed` state. | `backend/app/shared/messaging/outbox_worker.py` |

```bash
curl -s localhost:8000/metrics
curl -s localhost:8000/metrics | grep -E 'consumer_dead_lettered_total|outbox_parked_total'
```

A steady `outbox_parked_total` or `consumer_dead_lettered_total` is the signal
to look at the parking lot (below); a flat `outbox_published_total` with a
growing outbox table means the publisher is not connected — check
`messaging.publisher` on `/ready`.

## Logs

The backend writes one JSON object per line. `configure_logging()` installs
`JsonFormatter` on the root handler and is called by the `eventcommerce-backend`
entry point (`backend/app/main.py`), so the format applies to uvicorn's own
records too.

| Field | Meaning |
|---|---|
| `ts` | ISO-8601 UTC timestamp of the record. |
| `level` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`. |
| `logger` | Python logger name, e.g. `app.shared.messaging.consumer`. |
| `message` | The rendered message, including its `key=value` fields. |
| `request_id` | Present when the record was emitted while handling an HTTP request. |
| `exception` | Present when the record carried a traceback. |

```json
{"ts": "2026-01-01T00:00:00.000000+00:00", "level": "INFO", "logger": "app.shared.observability.middleware", "message": "http_request method=GET path=/health status=200 duration_ms=1.2 request_id=6f1c...", "request_id": "6f1c..."}
```

`x-request-id` is accepted from the caller or minted per request when absent
(`uuid4().hex`), echoed on the response, and attached to every record emitted
while the request is handled (`backend/app/shared/observability/middleware.py`,
`backend/app/shared/observability/logging.py`). Send it yourself to correlate a
customer report with the log line and the `http_requests_total` series:

```bash
curl -si -H 'x-request-id: support-1234' localhost:8000/api/v1/catalog
```

## Dead letters

A delivery that keeps failing because of the handler — a bug, a data problem, an
unreachable dependency inside the handler — must not bounce forever. The
consumer bumps an attempt budget and parks the delivery on a dead-letter
exchange.

| Setting | Default | Effect |
|---|---|---|
| `EVENTCOMMERCE_RABBITMQ_CONSUMER_MAX_ATTEMPTS` | `5` | Attempts a delivery may consume before it is parked. |
| `EVENTCOMMERCE_RABBITMQ_DEAD_LETTER_EXCHANGE` | `order.events.dlx` | Durable `DIRECT` exchange the parking queues bind to. |

Mechanism (`backend/app/shared/messaging/consumer.py`):

1. The per-message transaction rolls back when the handler raises, so no partial
   side effect survives the attempt.
2. `consumer_handler_failures_total` increments and the delivery is republished
   on the `order.events` TOPIC exchange with routing key = its `event_type`
   header, `x-attempts` bumped and `x-last-error` set. The new delivery is
   acknowledged only after the republish succeeds; a failed republish is
   `nack`ed with requeue so nothing is lost.
3. At `x-attempts >= EVENTCOMMERCE_RABBITMQ_CONSUMER_MAX_ATTEMPTS` the delivery
   is published to `EVENTCOMMERCE_RABBITMQ_DEAD_LETTER_EXCHANGE` with routing key
   = the binding queue name, `consumer_dead_lettered_total` increments, and the
   original delivery is acknowledged.
4. A malformed delivery is parked immediately without consuming attempts, in
   one of two ways: a body that is not JSON, or JSON that is not an object, is
   parked on its binding queue's parking queue with `x-last-error` = `malformed
   payload` or `payload is not an object`; a delivery missing `event_type`,
   `aggregate_id` or `message_id` is parked under the queue whose binding owns
   that `event_type`, and on the `order.events.unroutable` queue when the
   `event_type` itself is unreadable or unknown. Nothing is acknowledged into
   the void: every parked copy is durable and recoverable.

The parked copy keeps the original body, `message_id`, `event_type` and
`aggregate_id` headers, plus:

| Header | Meaning |
|---|---|
| `x-attempts` | Attempts consumed, incremented once more as the message is parked: the attempt bound for a handler failure, `1` for a malformed payload. |
| `x-last-error` | Last error rendered as `<ExceptionType>: <message>`, or `malformed payload` / `payload is not an object`, truncated to 500 characters. |

One parking queue exists per binding: each `<queue>.dead` is durable and bound
to the dead-letter exchange with routing key `<queue>`.

| Binding queue | Event types |
|---|---|
| `inventory.order_created` | `OrderCreated` |
| `orders.inventory_result` | `InventoryReserved`, `InventoryRejected` |
| `payments.inventory_reserved` | `OrderInventoryReserved` |
| `orders.payment_result` | `PaymentAuthorized`, `PaymentRejected` |
| `orders.payment_authorized` | `OrderPaymentAuthorized` |
| `notifications.order_terminal` | `OrderConfirmed`, `OrderCancelled` |

Inspect a parking lot with `rabbitmqctl` or the management UI
(`http://localhost:15672`, from the `rabbitmq` service in
`backend/docker-compose.yml`):

```bash
cd backend
docker compose exec rabbitmq rabbitmqctl list_queues name messages | grep '\.dead'
```

To read one parked message — body, `message_id` and the `event_type` /
`aggregate_id` / `x-attempts` / `x-last-error` headers — open the management UI
and use *Queues → `<queue>.dead` → Get messages*.

Replay one parked message:

1. Read the body and headers of the message from `<queue>.dead`.
2. Republish it to the `order.events` TOPIC exchange with routing key = its
   `event_type` header, keeping `message_id` and `aggregate_id` (*Publish
   message* in the management UI, or any AMQP client).
3. Remove `x-attempts` (or set it to `0`) before republishing. A parked copy
   carries its final attempt count, so a replay that fails once would be parked
   again immediately instead of getting a fresh budget.
4. A successful replay is acked and recorded in `processed_events`; the
   handler's idempotency namespace makes a duplicate replay a no-op.
5. Delete the parked copy from `<queue>.dead` once you have replayed it.

Log lines to grep while doing this: `consumer_redelivery_scheduled`,
`consumer_dead_lettered`, `consumer_redelivery_failed`,
`consumer_dead_letter_publish_failed`, `consumer_dispatch`, `consumer_acked`.

## Outbox parking

An event the outbox worker cannot publish is attempted a bounded number of times
and then parked in a terminal `failed` state, so it stops being retried on every
poll (`backend/app/shared/messaging/outbox_worker.py`,
`SqlAlchemyOutboxRepository.record_publish_failure`).

| Setting | Default | Effect |
|---|---|---|
| `EVENTCOMMERCE_RABBITMQ_OUTBOX_MAX_ATTEMPTS` | `10` | Failed publishes before the event is parked. |
| `EVENTCOMMERCE_RABBITMQ_OUTBOX_POLL_INTERVAL` | `1.0` | Seconds between scheduler polls. |
| `EVENTCOMMERCE_RABBITMQ_OUTBOX_BATCH_SIZE` | `100` | Events claimed per poll (`FOR UPDATE SKIP LOCKED`). |

On each failure the row's `attempts` increments and `last_error` records
`<ExceptionType>: <message>` (truncated to 500 characters). When `attempts`
reaches the bound the row moves to `status = 'failed'` and `failed_at` is set.
The claim query selects only `status = 'pending'` rows with `failed_at IS NULL`,
so a parked row is never picked up again. The columns come from migration
`backend/alembic/versions/c9d0e1f2a3b4_outbox_attempts_and_park.py`.

Find parked events:

```sql
SELECT id, event_type, aggregate_id, attempts, last_error, failed_at
FROM outbox_events
WHERE status = 'failed'
ORDER BY failed_at DESC;
```

Row statuses are `pending` (awaiting publish), `published` (`published_at` set)
and `failed` (parked).

Replay a parked event after fixing the cause (broker reachable, delivery
accepted):

```sql
UPDATE outbox_events
SET status = 'pending', attempts = 0, failed_at = NULL
WHERE id = '<event id>';
```

The next scheduler poll inside `EVENTCOMMERCE_RABBITMQ_OUTBOX_POLL_INTERVAL`
picks the row up; the event id is the AMQP `message_id`, so a consumer that
already processed it is protected by `processed_events`. Log lines:
`outbox_publish_failed`, `outbox_event_parked`,
`messaging_outbox_scheduler_failed`.

## Broker reconnection and shutdown

Reconnection is owned by the runtime, not by aio-pika: `RabbitMQPublisher` and
`MessageConsumer` use plain connections, and `MessagingRuntime` supervises
`connect` and `wait_closed` for each component in one cancellable task
(`backend/app/messaging_runtime.py`; decision recorded in
[ADR 0008](./adr/0008-own-messaging-resilience.md)).

| Event | Log line |
|---|---|
| Connect attempt failed | `messaging_publisher_connect_retry attempt=N delay=S` / `messaging_consumer_connect_retry ...` (warning) |
| Connected | `messaging_publisher_connected` / `messaging_consumer_connected` (info) |
| Broker dropped the connection | `messaging_publisher_connection_lost delay=S` / `messaging_consumer_connection_lost delay=S` (warning) |
| `wait_closed` itself raised | `messaging_publisher_wait_closed_failed` / `messaging_consumer_wait_closed_failed` (exception) |
| Runtime started | `messaging_runtime_started poll_interval=S batch_size=N` (info) |
| Runtime stopped | `messaging_runtime_stopped` (info) |
| Scheduler raised | `messaging_outbox_scheduler_failed` (exception) |

Retry delays are jittered exponential backoff: `uniform(0, min(30, 2**attempt))`
seconds, so the first retry waits under a second and the cap is 30 seconds.
Readiness follows the connection: `/ready` reports
`messaging.publisher`/`messaging.consumer` false while a component is
disconnected and `200` again after `messaging_<component>_connected`.

Shutdown guarantees:

- The app lifespan gives the runtime 10 seconds (`asyncio.wait_for` around
  `runtime.stop()` in `backend/app/app.py`).
- `stop()` sets its stop event, cancels the scheduler, publisher and consumer
  tasks it created, waits at most 2 seconds for each, then closes the
  connections with a 10-second bound.
- A component that hangs on `connect`, `wait_closed` or `close` cannot extend
  the shutdown past those bounds; the timeout is logged as
  `messaging_runtime_shutdown_timeout` and a task that did not finish logs
  `messaging_scheduler_stop_failed`, `messaging_publisher_stop_failed` or
  `messaging_consumer_stop_failed`.
- Unacknowledged deliveries are not acked on the way out: the consumer acks only
  after the per-message transaction commits, so the broker redelivers anything a
  shutdown interrupted.

The bounded shutdown is the fix for issue #119, where `connect_robust`
supervisor tasks stayed pending at teardown and backend CI hit its 15-minute
timeout; `backend/app/tests/runtime/test_shutdown_hang.py` reproduces the
scenario.

## Payment provider

| Setting | Default | Effect |
|---|---|---|
| `EVENTCOMMERCE_PAYMENT_PROVIDER` | `simulated` | Authorization adapter: `simulated` or the explicit `sandbox` opt-in. |
| `EVENTCOMMERCE_PAYMENT_GATEWAY_URL` | empty | Endpoint the sandbox adapter posts to; required for a real HTTP call. |
| `EVENTCOMMERCE_PAYMENT_GATEWAY_TIMEOUT_SECONDS` | `5.0` | Per-request timeout on the sandbox adapter. |

`build_authorization_provider` (`backend/app/modules/payments/infrastructure/provider_factory.py`)
is the `authorization_provider` factory in the payments and checkout containers, so
the adapter is chosen when the authorization use case is built. `sandbox` selects
the HTTP adapter and the default `simulated` selects the simulator; the settings
field is a `Literal["simulated", "sandbox"]`, so an invalid value fails at
startup instead of silently picking one. The port and the decision shape are in
`backend/app/modules/payments/domain/authorization.py`; the decision is recorded
in [ADR 0009](./adr/0009-use-payment-provider-port.md).

- `simulated` — wraps `is_payment_approved` unchanged: the first byte of
  `sha256("{order_id}|{amount:.2f}|{currency}")` below `192` approves, so
  identical inputs always produce the identical decision, with no network call.
- `sandbox` — posts `{"order_id", "amount", "currency"}` as JSON to
  `EVENTCOMMERCE_PAYMENT_GATEWAY_URL` under
  `EVENTCOMMERCE_PAYMENT_GATEWAY_TIMEOUT_SECONDS`. A `2xx` response with
  `{"approved": true}` authorizes; `{"approved": false}` rejects; everything
  else rejects with a reason.

What an outage produces (`backend/app/modules/payments/infrastructure/sandbox_provider.py`):

| Condition | Outcome |
|---|---|
| Gateway URL not set | Payment rejected, reason `payment gateway is not configured`. |
| Timeout, connection error, or any exception from the request | Payment rejected, reason `payment gateway request failed: ...`. |
| Non-`2xx` status | Payment rejected, reason `payment gateway request failed: status <code>`. |
| Body that is not JSON, or JSON without a boolean `approved` | Payment rejected, reason `malformed payment gateway response`. |
| `approved: false` | Payment rejected, reason `payment gateway declined the payment`. |

The adapter never raises into the payment consumer: a rejection is the ordinary
`PaymentRejected` path, so inventory compensation releases the reservation and
the order is cancelled. A gateway outage therefore cancels orders rather than
queueing retries — there is no client-side retry, breaker or stored gateway
credential in this delivery.

## Operator provisioning

Registration (`POST /api/v1/iam/register`) only creates shoppers, and the
operator console requires the `operator` role, so this CLI is the supported way
to obtain it. It updates the existing IAM user row in place: no HTTP endpoint,
no account creation, no password handling (`backend/app/cli.py`).

```bash
cd backend
uv run eventcommerce-cli grant-operator --email operator@example.com
uv run eventcommerce-cli revoke-operator --email operator@example.com
```

The same entry point is reachable as a module, which is what the frontend
README uses:

```bash
cd backend
uv run python -m app.cli grant-operator --email operator@example.com
```

| Result | Output | Exit code |
|---|---|---|
| Role changed | `<email>: role changed from <previous> to <new role>.` | `0` |
| Role already set | `<email> already has the <new role> role. Nothing changed.` | `0` |
| No account for that email | `No account for <email>. Create it first with POST /api/v1/iam/register.` (stderr) | `1` |

`grant-operator` sets `operator`, `revoke-operator` returns the row to `shopper`,
and the success message names both the previous and the new role.
The email match is case-insensitive, so an unknown account is reported for the
normalized address. Create the account through registration first, then grant.

## Local bring-up

Postgres and RabbitMQ come from `backend/docker-compose.yml`
(`postgres:16-alpine`, `rabbitmq:3-management-alpine` on ports 5672 and 15672);
that file reads `backend/.env` for `POSTGRES_*` and `RABBITMQ_*`, and
`backend/README.md` creates it from `.env.example`.

```bash
cd backend
cp .env.example .env
docker compose up -d postgres rabbitmq
uv sync
uv run alembic upgrade head
uv run eventcommerce-backend
```

Then confirm the surfaces:

```bash
curl -s localhost:8000/health
curl -s localhost:8000/ready
curl -s localhost:8000/metrics | head
```

The default suite runs broker-free. The real-broker suite is gated behind one
environment variable and needs both services up:

```bash
cd backend
EVENTCOMMERCE_RUN_RABBITMQ_INTEGRATION=1 uv run pytest
```

With the flag unset, `backend/app/tests/integration/test_rabbitmq_integration.py`
and the broker branches of `backend/app/tests/runtime/test_shutdown_hang.py`
skip; with it set to `1` they fail instead of skipping, so a green run cannot
hide a broken broker path. Backend CI sets it to `1` against service containers
(`.github/workflows/api-ci.yml`).
