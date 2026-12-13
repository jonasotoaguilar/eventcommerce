# feature: mvp-closure

Closes the remaining roadmap gaps and quality debt of EventCommerce in one delivery:
the backend CI shutdown hang, dead-lettering, compensation completion, observability,
a payment provider adapter, and a documentation truth pass. Single PR, merged to `main`.

## Specs

S1. Implement everything the roadmap still lists as missing, plus improvements to what
exists. Scope is fixed by `PRD.md` → `## Future` and by issue #119:

- `PRD.md` `## Future`: "Real payment provider adapter.", "Saga orchestration and
  dead-letter handling.", "Observability stack, runbooks, and production deployment."

S2. Delivery is one pull request: user words, "usa single pr nomas".

S3. The agent stops only for a decision it cannot make: user words, "solo detente si
necesitas que decida algo porque tu no puedes".

S4. The work is finished and merged in this delivery: user words, "no pares hasta
implementar y dejar todo mergeado".

S5. Issue #119 acceptance criteria are the contract for the shutdown fix:
"App shutdown completes within a bounded time even when the broker is reachable, slow,
or dropping.", "A test reproduces the hang before the fix (teardown of
`with TestClient(app)` with the messaging runtime enabled) and passes after it.",
"Broker resilience is not silently reduced: reconnection behaviour after a mid-run
broker restart is either preserved or its reduction is explicit and documented.",
"Backend CI stops timing out at 15 minutes."

S6. Existing documented behavior is not regressed: the five-state lifecycle, the
synchronous checkout shortcut, `Idempotency-Key` replay semantics, consumer idempotency
via `processed_events`, and the broker-free default test suite
(`backend/app/tests/runtime/test_chain_e2e.py`).

S7. Dead-letter handling (`PRD.md` `## Future`): a consumer delivery that keeps failing
reaches a durable dead-letter queue after a bounded number of attempts instead of being
requeued forever (`backend/app/shared/messaging/consumer.py` requeues unconditionally
today). The attempt bound and the dead-letter exchange are settings
(`EVENTCOMMERCE_RABBITMQ_CONSUMER_MAX_ATTEMPTS`,
`EVENTCOMMERCE_RABBITMQ_DEAD_LETTER_EXCHANGE`). A parked message must keep its
`event_type`, `aggregate_id`, `message_id` and last error so an operator can replay it.

S8. Outbox hardening: an event the outbox worker cannot publish is attempted a bounded
number of times (`EVENTCOMMERCE_RABBITMQ_OUTBOX_MAX_ATTEMPTS`) and then parked in a
terminal failed state instead of being retried on every poll forever
(`backend/app/shared/messaging/outbox_worker.py:23-40`).

S9. Observability (`PRD.md` `## Future`): `/health` stays a liveness answer and gains
two companions — `/ready` reports database and messaging readiness, and `/metrics`
exposes Prometheus text counters (orders created, consumer dispatches, handler
failures, dead-lettered messages, outbox publishes, outbox parks). A request id is
accepted or minted per request, echoed in a response header, and the same id rides the
event envelope so a broker round trip stays traceable. A runbook documents it.

S10. Payment provider port (`PRD.md` `## Future` "Real payment provider adapter."):
`payments` gains an authorization port with two adapters selected by
`EVENTCOMMERCE_PAYMENT_PROVIDER` — the deterministic simulator (default, unchanged) and
an HTTP sandbox gateway (`EVENTCOMMERCE_PAYMENT_GATEWAY_URL`). The port must not leak
into the domain policy or change the documented determinism rule when the simulator is
selected.

S11. Notifications de-duplication: one terminal order status produces exactly one
notification row, whether it arrives through the synchronous checkout path
(`backend/app/modules/checkout/application/checkout.py:311-322`) or through the
`OrderConfirmed`/`OrderCancelled` consumer, and a redelivered event changes nothing
(`backend/app/modules/notifications/application/send_order_notification.py:19-25` mints
a fresh id per call today).

S12. Operator console closes its loop: the console can create a product (backend
already serves `POST /api/v1/catalog` at `backend/app/modules/catalog/api/routes.py:92`)
and `DESIGN.md:150` documents it; the frontend client and page must offer it. The
documented operator provisioning gap is closed in the same delivery (there is no
documented path to obtain the `operator` role the console requires).

S13. Frontend render coverage: route guards and the operator/shopper pages get tests
with jsdom + Testing Library, because the current suite is `lib/`-only and cannot catch
a broken guard (`frontend/src/routes/OperatorRoute.tsx:14-28`).

## Tasks

- T1 — #119 bounded shutdown: plain connections with a runtime-owned supervised
  reconnect loop; teardown test. commit: fdd31bd
- T2 — Dead-letter handling: bounded redelivery, dead-letter queue per binding,
  settings-driven; outbox attempt bound and parking. commit: ac062e7
- T3 — Notifications de-duplication (S11). commit: 55e6e15
- T4 — Observability: request id, structured logging, `/ready` + `/metrics`,
  runtime status. commit: 9ee9a8c
- T5 — Payment provider port + sandbox adapter behind settings, wired through the
  checkout container and the AMQP handler. commit: 70b0c34
- T6 — Operator console product creation + CLI role grant + frontend render tests
  (S12/S13). commit: 6664c7a
- T7 — Documentation truth pass + runbook + ADR 0008/0009. commit: d3a3bf9, 2d56e67
- T8 — Full gate green: backend 862 passed with the broker, ruff/format/pyrefly
  clean, frontend typecheck + 117 tests + lint + build + audit clean.
  commits: 10ff425 (audit remediation), ffc3072, ab7bbdb (gate repairs),
  bc7fa52 (drop-path fix found while documenting). commit: ffcf3072
- T9 — Single PR opened and merged to `main`. PR: #124, issue: #123

### Slice boundaries

The delivery is one PR by request (S2), well past the ~400-line review slice. The
commits are the slice boundaries: fdd31bd (shutdown), ac062e7 (dead-letter + outbox
park), 9ee9a8c (observability), then one commit per delegated unit, then docs.

## Log

- L1 (user): "bueno, adelante, implementa todo lo faltante, usa single pr nomas, solo
  detente si necesitas que decida algo porque tu no puedes, no pares hasta implementar y
  dejar todo mergeado"
- L2 (user): "que falta del roadmap? o que consideras que le falta al proyecto? de
  funcionalidades o mejoras a lo existente"
- L3 (agent, evidence): backend CI hangs are diagnosed in issue #119: `connect_robust`
  supervisors stay pending at teardown, so `anyio._cancel_all_tasks` never finishes.
- L4 (agent, decision): production deployment stays out of scope because it needs the
  human's infrastructure decision; everything that runs locally and in CI is delivered.
