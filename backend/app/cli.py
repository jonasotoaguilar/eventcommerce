"""Operator provisioning CLI.

Registration (`POST /api/v1/iam/register`) only creates shoppers, and the
operator console requires the ``operator`` role, so this script is the
documented path to obtain it. It updates the existing IAM user row in
place: no HTTP endpoint, no account creation, no password handling.

    uv run python -m app.cli grant-operator --email operator@example.com
    uv run python -m app.cli revoke-operator --email operator@example.com

Exit code 0 means the row has the requested role (changed now or already),
1 means no account exists for that email.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.iam.domain.entities import normalize_email
from app.modules.iam.infrastructure.models import UserModel
from app.shared.db.session import get_session_factory

OPERATOR_ROLE = "operator"
SHOPPER_ROLE = "shopper"
UNKNOWN_ACCOUNT_EXIT_CODE = 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="app.cli",
        description="Provision the operator role for an existing account.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("grant-operator", "Give an existing account the operator role."),
        ("revoke-operator", "Return an operator account to the shopper role."),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument(
            "--email",
            required=True,
            help="Email of an existing account (case-insensitive).",
        )
    return parser


async def set_operator_role(
    session: AsyncSession, email: str, *, grant: bool
) -> tuple[int, str]:
    """Set the role on one existing user row and report what happened."""
    role = OPERATOR_ROLE if grant else SHOPPER_ROLE
    target = normalize_email(email)
    result = await session.execute(
        select(UserModel).where(func.lower(UserModel.email) == target)
    )
    user = result.scalar_one_or_none()
    if user is None:
        return (
            UNKNOWN_ACCOUNT_EXIT_CODE,
            f"No account for {target}. Create it first with POST /api/v1/iam/register.",
        )
    if user.role == role:
        return 0, f"{user.email} already has the {role} role. Nothing changed."
    previous = user.role
    user.role = role
    await session.commit()
    return 0, f"{user.email}: role changed from {previous} to {role}."


async def run(
    argv: Sequence[str],
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    factory = session_factory or get_session_factory()
    async with factory() as session:
        code, message = await set_operator_role(
            session, args.email, grant=args.command == "grant-operator"
        )
    if code == 0:
        print(message)
    else:
        print(message, file=sys.stderr)
    return code


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(run(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":
    raise SystemExit(main())
