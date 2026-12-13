"""Operator provisioning CLI tests (S12).

The console needs the ``operator`` role and registration only creates
shoppers, so ``app/cli.py`` closes that gap. These tests run against the
disposable PostgreSQL used by the ``engine`` / ``db_session`` fixtures in
``backend/conftest.py``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.cli import main, run, set_operator_role
from app.modules.iam.infrastructure import models as _iam_models  # noqa: F401
from app.modules.iam.infrastructure.models import UserModel

assert _iam_models is not None

SEEDED_AT = datetime(2020, 1, 1, tzinfo=timezone.utc)


def _user_model(email: str, role: str = "shopper") -> UserModel:
    return UserModel(
        id=uuid4(),
        email=email,
        password_hash="hash-" + uuid4().hex,
        role=role,
        created_at=SEEDED_AT,
        updated_at=SEEDED_AT,
    )


async def _seed(session: AsyncSession, email: str, role: str = "shopper") -> None:
    session.add(_user_model(email, role))
    await session.commit()


async def _role_of(session: AsyncSession, email: str) -> str:
    result = await session.execute(
        select(UserModel.role).where(func.lower(UserModel.email) == email.lower())
    )
    return result.scalar_one()


class TestSetOperatorRole:
    @pytest.mark.asyncio
    async def test_grant_turns_a_shopper_into_an_operator(self, db_session) -> None:
        await _seed(db_session, "shopper@example.com")

        code, message = await set_operator_role(
            db_session, "shopper@example.com", grant=True
        )

        assert code == 0
        assert message == (
            "shopper@example.com: role changed from shopper to operator."
        )
        assert await _role_of(db_session, "shopper@example.com") == "operator"

    @pytest.mark.asyncio
    async def test_grant_matches_the_email_case_insensitively(self, db_session) -> None:
        await _seed(db_session, "shop@example.com")

        code, _message = await set_operator_role(
            db_session, "  SHOP@example.com ", grant=True
        )

        assert code == 0
        assert await _role_of(db_session, "shop@example.com") == "operator"

    @pytest.mark.asyncio
    async def test_grant_is_idempotent(self, db_session) -> None:
        await _seed(db_session, "op@example.com", role="operator")

        code, message = await set_operator_role(
            db_session, "op@example.com", grant=True
        )

        assert code == 0
        assert message == (
            "op@example.com already has the operator role. Nothing changed."
        )
        result = await db_session.execute(
            select(UserModel.updated_at).where(
                func.lower(UserModel.email) == "op@example.com"
            )
        )
        assert result.scalar_one() == SEEDED_AT

    @pytest.mark.asyncio
    async def test_grant_fails_clearly_for_an_unknown_email(self, db_session) -> None:
        await _seed(db_session, "other@example.com")

        code, message = await set_operator_role(
            db_session, "ghost@example.com", grant=True
        )

        assert code == 1
        assert message == (
            "No account for ghost@example.com. "
            "Create it first with POST /api/v1/iam/register."
        )
        result = await db_session.execute(select(func.count()).select_from(UserModel))
        assert result.scalar_one() == 1

    @pytest.mark.asyncio
    async def test_revoke_returns_the_account_to_shopper(self, db_session) -> None:
        await _seed(db_session, "op@example.com", role="operator")

        code, message = await set_operator_role(
            db_session, "op@example.com", grant=False
        )

        assert code == 0
        assert message == ("op@example.com: role changed from operator to shopper.")
        assert await _role_of(db_session, "op@example.com") == "shopper"


class TestRun:
    @pytest.mark.asyncio
    async def test_grant_operator_invocation_grants_the_role(
        self, engine, capsys
    ) -> None:
        factory = async_sessionmaker(bind=engine, expire_on_commit=False)
        async with factory() as session:
            await _seed(session, "cli@example.com")

        code = await run(
            ["grant-operator", "--email", "cli@example.com"], session_factory=factory
        )

        captured = capsys.readouterr()
        assert code == 0
        assert captured.err == ""
        assert captured.out == (
            "cli@example.com: role changed from shopper to operator.\n"
        )
        async with factory() as session:
            assert await _role_of(session, "cli@example.com") == "operator"

    @pytest.mark.asyncio
    async def test_unknown_email_exits_non_zero_on_stderr(self, engine, capsys) -> None:
        factory = async_sessionmaker(bind=engine, expire_on_commit=False)

        code = await run(
            ["grant-operator", "--email", "ghost@example.com"], session_factory=factory
        )

        captured = capsys.readouterr()
        assert code == 1
        assert captured.out == ""
        assert captured.err == (
            "No account for ghost@example.com. "
            "Create it first with POST /api/v1/iam/register.\n"
        )

    @pytest.mark.asyncio
    async def test_revoke_operator_invocation_revokes_the_role(
        self, engine, capsys
    ) -> None:
        factory = async_sessionmaker(bind=engine, expire_on_commit=False)
        async with factory() as session:
            await _seed(session, "cli-op@example.com", role="operator")

        code = await run(
            ["revoke-operator", "--email", "cli-op@example.com"],
            session_factory=factory,
        )

        captured = capsys.readouterr()
        assert code == 0
        assert captured.out == (
            "cli-op@example.com: role changed from operator to shopper.\n"
        )


class TestEntryPoint:
    def test_help_lists_both_commands(self, capsys) -> None:
        with pytest.raises(SystemExit) as excinfo:
            main(["--help"])

        assert excinfo.value.code == 0
        out = capsys.readouterr().out
        assert "grant-operator" in out
        assert "revoke-operator" in out

    def test_missing_email_is_a_usage_error(self, capsys) -> None:
        with pytest.raises(SystemExit) as excinfo:
            main(["grant-operator"])

        assert excinfo.value.code == 2
        assert "--email" in capsys.readouterr().err
