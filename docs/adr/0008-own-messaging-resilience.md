# ADR 0008: Own messaging resilience

## Status

Accepted (current implementation)

## Context

`backend/app/app.py` starts the messaging runtime in its lifespan and stops it on teardown. Both the publisher and the consumer connected through aio-pika's `connect_robust`, which keeps an internal reconnection supervisor task of its own. That task outlived shutdown: after `with TestClient(app)` exited, the robust connection's supervisor was still pending, `anyio._cancel_all_tasks` never finished, and the event loop hung. Backend CI hit its 15-minute timeout on most runs (issue #119). The acceptance criteria in that issue are explicit: shutdown completes within a bounded time even when the broker is reachable, slow, or dropping; a test reproduces the hang before the fix and passes after it; and reconnection behaviour is either preserved or its reduction is documented.

Two failure-handling gaps lived in the same code. A consumer delivery whose handler raised was `nack`ed with requeue unconditionally, so a permanently failing message bounced forever with no bound and no operator-visible record (`backend/app/shared/messaging/consumer.py`). The outbox worker retried an event that failed to publish on every poll, forever, with no terminal state (`backend/app/shared/messaging/outbox_worker.py`).

## Decision

Plain connections owned by one supervisor. `RabbitMQPublisher` and `MessageConsumer` use `aio_pika.connect`; `MessagingRuntime` supervises each component with `connect` plus `wait_closed` in a single cancellable task, reconnecting with jittered exponential backoff (`uniform(0, min(30, 2**attempt))` seconds). `stop()` sets its stop event, cancels and drains every task it created within a bound, then closes the connections. The app lifespan wraps `stop()` in a 10-second `asyncio.wait_for`. Reconnection after a mid-run broker restart is preserved — it is now owned by the runtime, which is the part `connect_robust` made impossible to finish.

Bounded redelivery with a durable parking lot. A failed delivery is republished with `x-attempts` and `x-last-error` headers while the attempt budget lasts; at `EVENTCOMMERCE_RABBITMQ_CONSUMER_MAX_ATTEMPTS` it is published to `EVENTCOMMERCE_RABBITMQ_DEAD_LETTER_EXCHANGE` and acknowledged, landing in the durable `<queue>.dead` parking queue bound to that exchange. Malformed deliveries are parked immediately without consuming the budget. The parked copy keeps its body, `message_id`, `event_type` and `aggregate_id`, so it can be replayed by an operator.

Outbox parking. A failed publish increments the event's `attempts` and stores `last_error`; at `EVENTCOMMERCE_RABBITMQ_OUTBOX_MAX_ATTEMPTS` the row moves to the terminal `failed` state with `failed_at` set, and the claim query stops selecting it.

## Options considered

| Option | Assessment |
|--------|------------|
| Keep `connect_robust` | Automatic reconnect for free, but its supervisor task survives teardown and hangs the loop; issue #119 shows the cost is unbounded shutdown. Rejected. |
| Plain connection, no reconnection | Removal, not ownership: a broker restart would need a process restart. Rejected; the issue requires reconnection to be preserved or its reduction documented. |
| Plain connection + runtime-owned supervisor | Reconnection preserved, and every task the runtime creates is cancelled and awaited, so shutdown is bounded. Chosen. |
| Requeue a failed delivery forever | A permanently failing message becomes an unbounded hot loop with no operator-visible record. Rejected. |
| Bounded redelivery + dead-letter parking queue | Bounded attempts, a durable parked copy that keeps its identity for replay, and counting behind `consumer_dead_lettered_total`. Chosen. |
| Retry outbox publishes on every poll forever | One poison event blocks operator attention and inflates the poll loop; no terminal state to query. Rejected in favour of a bounded attempt count and a `failed` row. |

## Consequences

- **Positive**: shutdown is bounded and covered by `backend/app/tests/runtime/test_shutdown_hang.py`, which reproduces the #119 teardown hang; backend CI completes inside its timeout. Reconnection is still automatic after a broker restart, and `/ready` reports `messaging.publisher`/`messaging.consumer` false while a component is disconnected.
- **Positive**: a failing delivery and a failing publish now reach a queryable terminal place — the `<queue>.dead` queue and the `outbox_events.status = 'failed'` rows — instead of looping.
- **Negative**: recovery is operator-driven. A parked message is replayed by republishing it to `order.events` with its `event_type` routing key and a reset `x-attempts`; a parked outbox event is re-queued with an `UPDATE`. There is no automatic drain, no replay tooling, and no expiry on parked messages.
- **Negative**: the backoff and the attempt bounds are per-process settings; nothing coordinates them across replicas.
- **Neutral**: the operation sequence and the replay steps are documented in [docs/RUNBOOK.md](../RUNBOOK.md).

## References

- Issue #119 — CI shutdown hang; acceptance criteria for the bounded shutdown
- [ADR 0002](./0002-use-choreography.md) — choreography over the transactional outbox
- `backend/app/messaging_runtime.py` — supervised connect/`wait_closed`, bounded `stop()`
- `backend/app/shared/messaging/rabbitmq_publisher.py` — plain connection
- `backend/app/shared/messaging/consumer.py` — bounded redelivery, `x-attempts`/`x-last-error`, `<queue>.dead` parking
- `backend/app/shared/messaging/outbox_worker.py` — attempt bound and parking
- `backend/app/shared/messaging/outbox_repository.py` — `attempts`, `last_error`, `failed_at`, terminal `failed`
- `backend/app/tests/runtime/test_shutdown_hang.py` — #119 reproduction
- `backend/app/tests/shared/messaging/test_dead_letter.py`, `backend/app/tests/shared/messaging/test_outbox_parking.py` — delivery-level proof
- [docs/RUNBOOK.md](../RUNBOOK.md) — inspection and replay procedure
