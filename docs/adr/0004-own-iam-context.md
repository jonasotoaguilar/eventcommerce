# ADR 0004: Own IAM as a bounded context

## Status

Accepted (current implementation)

## Context

Authentication and authorization are delivered as an owned context: registration, login, HS256 access tokens, rotating refresh tokens, and in-process rate limiting live in `backend/app/modules/iam/` (`api/dependencies.py`, `application/tokens.py`, `application/refresh_tokens.py`, `api/rate_limit.py`). The portfolio goal is to demonstrate an end-to-end commerce backend, including JWT role-based access, not just to call an external IdP.

## Decision

Build IAM as an owned `iam` bounded context with JWT registration, login, and role authorization. Roles will be carried in the JWT and enforced at API boundaries by FastAPI dependencies.

## Options considered

| Option | Assessment |
|--------|------------|
| External IdP | Less code, but hides the auth boundary from the portfolio and couples secrets to a third party. |
| Cross-cutting JWT middleware | Simpler routing, but role logic drifts away from the domain. |
| Owned `iam` bounded context | Demonstrates auth as a real domain, keeps roles explicit, and matches the portfolio goal. |

## Consequences

- **Positive**: auth is a first-class domain; role enforcement is visible and testable.
- **Negative**: more code to write and maintain; secret/key management is required.
- **Neutral**: migration to an external IdP later is possible without changing the API role contract.

## References

- [PRD.md](../../PRD.md) — MVP Target / IAM
- [GLOSSARY.md](../GLOSSARY.md) — bounded context
- `backend/app/modules/iam/api/dependencies.py` — bearer verification and role enforcement at API boundaries
- `backend/app/modules/iam/application/tokens.py` — access-token encode/decode
- `backend/app/modules/iam/application/refresh_tokens.py` — refresh-token family rotation
- `backend/app/modules/iam/api/rate_limit.py` — in-process credential rate limiting
