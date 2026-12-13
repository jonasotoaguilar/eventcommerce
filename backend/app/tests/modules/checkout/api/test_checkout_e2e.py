"""HTTP E2E scenarios for checkout idempotency and notification mapping.

Covers tasks 3.8-3.12 at the real HTTP boundary: the route, the
container, the orchestrator, and a real PostgreSQL test database.

* 3.8  a missing ``Idempotency-Key`` executes per request — two
       identical requests create two distinct orders.
* 3.9  a replay returns the cached original status/body without
       re-execution (no second reservation, order, or charge).
* 3.10 a key reused with a differing payload returns 409 and leaves the
       first execution intact (its state and its cached response).
* 3.11 concurrent duplicate requests execute exactly once and both
       clients receive the identical terminal response.
* 3.12 a notification intent exists at every terminal state, and a
       post-commit ``SendOrderNotification`` failure does not roll back
       the checkout.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Generator
from decimal import Decimal
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import pytest
import pytest_asyncio
from dependency_injector import providers
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.app import create_app
from app.modules.checkout.api.container import checkout_container
from app.modules.payments.infrastructure.simulated_provider import (
    SimulatedPaymentProvider,
)
from app.modules.iam.api.dependencies import get_current_user
from app.modules.iam.application.tokens import CurrentUser
from app.modules.cart.infrastructure.models import CartItemModel, CartModel  # noqa: F401
from app.modules.catalog.infrastructure.models import ProductModel  # noqa: F401
from app.modules.iam.infrastructure.models import UserModel  # noqa: F401
from app.modules.inventory.domain.entities import Inventory
from app.modules.inventory.infrastructure.sqlalchemy_repository import (
    SqlAlchemyInventoryRepository,
)
from app.modules.notifications.application.send_order_notification import (
    SendOrderNotification,
)
from app.modules.notifications.infrastructure.models import NotificationModel
from app.modules.orders.infrastructure.models import OrderModel
from app.modules.payments.infrastructure.models import PaymentModel
from app.shared.db.session import get_db_session
from app.shared.messaging.models import OutboxEventModel, ProcessedEventModel

CHECKOUT_URL = "/api/v1/checkout"


def _valid_body(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "customer_id": "cus_1",
        "items": [{"product_id": "P1", "quantity": 2}],
        "amount": "19.99",
        "currency": "USD",
    }
    body.update(overrides)
    return body


def _approve_below_100(order_id: str, amount: Decimal, currency: str) -> bool:
    """Deterministic stand-in policy: amounts under 100 approve, others decline."""
    return amount < Decimal("100")


def _fail_notification(order_id: Any, channel: Any, content: Any) -> None:
    raise RuntimeError("notification channel down")


async def _seed_inventory(db_session: AsyncSession, available: int) -> None:
    repo = SqlAlchemyInventoryRepository(db_session)
    await repo.save(
        Inventory(product_id="P1", available_quantity=available, reserved_quantity=0)
    )
    await db_session.commit()


async def _count(db_session: AsyncSession, model: Any) -> int:
    result = await db_session.execute(select(func.count()).select_from(model))
    return int(result.scalar_one())


async def _inventory_quantities(
    db_session: AsyncSession,
) -> tuple[int, int]:
    inventory = await SqlAlchemyInventoryRepository(db_session).get_by_product("P1")
    assert inventory is not None
    return inventory.available_quantity, inventory.reserved_quantity


async def _notifications_for(
    db_session: AsyncSession, order_id: UUID
) -> list[NotificationModel]:
    result = await db_session.execute(
        select(NotificationModel).where(NotificationModel.order_id == order_id)
    )
    return list(result.scalars().all())


@pytest_asyncio.fixture
async def session_factory(
    engine,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    yield async_sessionmaker(bind=engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def client(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app()

    async def override_get_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = override_get_session

    async def override_current_user() -> CurrentUser:
        return CurrentUser(
            user_id=UUID("11111111-1111-1111-1111-111111111111"),
            email="e2e-shopper@example.com",
            role="shopper",
        )

    app.dependency_overrides[get_current_user] = override_current_user
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http_client:
        yield http_client


@pytest.fixture
def deterministic_payments() -> Generator[None, None, None]:
    """Swap the authorization adapter the checkout container wires.

    The container builds its provider through ``authorization_provider``, so the
    seam is that DI provider, not the module-level default of ``AuthorizePayment``:
    overriding it keeps the documented approve-below-100 policy the e2e
    scenarios assert.
    """
    checkout_container.authorization_provider.override(
        providers.Object(SimulatedPaymentProvider(_approve_below_100))
    )
    try:
        yield
    finally:
        checkout_container.authorization_provider.reset_override()


@pytest.fixture
def failing_notifier() -> Generator[None, None, None]:
    """Make every SendOrderNotification.execute call fail post-commit."""
    with patch.object(
        SendOrderNotification, "execute", side_effect=RuntimeError("channel down")
    ):
        yield


class TestMissingKeyExecutesPerRequest:
    @pytest.mark.asyncio
    async def test_two_identical_requests_without_key_create_two_orders(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_inventory(db_session, 10)

        first = await client.post(CHECKOUT_URL, json=_valid_body())
        second = await client.post(CHECKOUT_URL, json=_valid_body())

        assert first.status_code == 201
        assert second.status_code == 201
        assert first.json()["status"] == second.json()["status"] == "confirmed"
        assert first.json()["order_id"] != second.json()["order_id"]
        assert await _count(db_session, OrderModel) == 2
        assert await _count(db_session, ProcessedEventModel) == 0
        assert await _inventory_quantities(db_session) == (6, 4)
        assert await _count(db_session, OutboxEventModel) == 4
        assert await _count(db_session, NotificationModel) == 2
        assert await _count(db_session, PaymentModel) == 2


class TestReplayReturnsCachedResponse:
    @pytest.mark.asyncio
    async def test_identical_replay_returns_cached_201_without_reexecution(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_inventory(db_session, 10)
        headers = {"Idempotency-Key": "replay-key"}

        first = await client.post(CHECKOUT_URL, json=_valid_body(), headers=headers)
        second = await client.post(CHECKOUT_URL, json=_valid_body(), headers=headers)

        assert first.status_code == second.status_code == 201
        assert second.json() == first.json()
        assert await _count(db_session, OrderModel) == 1
        assert await _count(db_session, PaymentModel) == 1
        assert await _inventory_quantities(db_session) == (8, 2)
        assert await _count(db_session, OutboxEventModel) == 2
        assert await _count(db_session, NotificationModel) == 1

        claims = (await db_session.execute(select(ProcessedEventModel))).scalars().all()
        assert len(claims) == 1
        assert claims[0].event_id == "replay-key"
        assert claims[0].state == "completed"
        assert claims[0].response_status == 201
        assert claims[0].response_body == first.json()


class TestKeyPayloadMismatchConflicts:
    @pytest.mark.asyncio
    async def test_mismatched_payload_returns_409_and_keeps_first_execution(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_inventory(db_session, 10)
        headers = {"Idempotency-Key": "conflict-key"}

        first = await client.post(CHECKOUT_URL, json=_valid_body(), headers=headers)
        conflict = await client.post(
            CHECKOUT_URL, json=_valid_body(amount="9.99"), headers=headers
        )

        assert first.status_code == 201
        assert conflict.status_code == 409
        assert "different payload" in conflict.json()["detail"]
        assert await _count(db_session, OrderModel) == 1
        assert await _count(db_session, PaymentModel) == 1
        assert await _inventory_quantities(db_session) == (8, 2)
        assert await _count(db_session, OutboxEventModel) == 2

        replay = await client.post(CHECKOUT_URL, json=_valid_body(), headers=headers)
        assert replay.status_code == 201
        assert replay.json() == first.json()


class TestConcurrentDuplicates:
    @pytest.mark.asyncio
    async def test_concurrent_duplicates_execute_once_with_identical_response(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_inventory(db_session, 10)
        headers = {"Idempotency-Key": "race-key"}

        responses = await asyncio.gather(
            client.post(CHECKOUT_URL, json=_valid_body(), headers=headers),
            client.post(CHECKOUT_URL, json=_valid_body(), headers=headers),
        )

        assert [r.status_code for r in responses] == [201, 201]
        assert responses[0].json() == responses[1].json()
        assert await _count(db_session, OrderModel) == 1
        assert await _count(db_session, PaymentModel) == 1
        assert await _inventory_quantities(db_session) == (8, 2)
        assert await _count(db_session, OutboxEventModel) == 2
        assert await _count(db_session, NotificationModel) == 1

        claims = (await db_session.execute(select(ProcessedEventModel))).scalars().all()
        assert len(claims) == 1
        assert claims[0].state == "completed"


class TestNotificationIntentAndFailure:
    @pytest.mark.asyncio
    async def test_confirmed_checkout_emits_one_notification_intent(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_inventory(db_session, 10)

        response = await client.post(
            CHECKOUT_URL,
            json=_valid_body(),
            headers={"Idempotency-Key": "n-confirmed"},
        )

        assert response.status_code == 201
        assert response.json()["status"] == "confirmed"
        notifications = await _notifications_for(
            db_session, UUID(response.json()["order_id"])
        )
        assert len(notifications) == 1
        assert notifications[0].channel == "email"
        assert notifications[0].content == "Your order has been confirmed"

    @pytest.mark.asyncio
    async def test_insufficient_stock_cancel_emits_one_notification_intent(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_inventory(db_session, 1)

        response = await client.post(
            CHECKOUT_URL,
            json=_valid_body(),
            headers={"Idempotency-Key": "n-insufficient"},
        )

        assert response.status_code == 201
        body = response.json()
        assert body["status"] == "cancelled"
        assert body["cancel_reason"] == "insufficient_stock"
        notifications = await _notifications_for(db_session, UUID(body["order_id"]))
        assert len(notifications) == 1
        assert notifications[0].channel == "email"
        assert notifications[0].content == "Your order could not be completed"

    @pytest.mark.asyncio
    async def test_payment_declined_cancel_emits_one_notification_intent(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_inventory(db_session, 10)

        response = await client.post(
            CHECKOUT_URL,
            json=_valid_body(amount="199.99"),
            headers={"Idempotency-Key": "n-declined"},
        )

        assert response.status_code == 201
        body = response.json()
        assert body["status"] == "cancelled"
        assert body["cancel_reason"] == "payment_declined"
        notifications = await _notifications_for(db_session, UUID(body["order_id"]))
        assert len(notifications) == 1
        assert notifications[0].channel == "email"
        assert notifications[0].content == "Your order could not be completed"

    @pytest.mark.asyncio
    async def test_notification_failure_does_not_roll_back_checkout(
        self,
        client,
        db_session,
        deterministic_payments,
        failing_notifier,
        caplog,
    ) -> None:
        await _seed_inventory(db_session, 10)
        caplog.set_level(logging.ERROR)

        response = await client.post(
            CHECKOUT_URL,
            json=_valid_body(),
            headers={"Idempotency-Key": "nf-key"},
        )

        assert response.status_code == 201
        assert response.json()["status"] == "confirmed"
        assert await _count(db_session, OrderModel) == 1
        order = (await db_session.execute(select(OrderModel))).scalars().first()
        assert order is not None
        assert order.status == "confirmed"
        assert await _inventory_quantities(db_session) == (8, 2)
        assert await _count(db_session, PaymentModel) == 1
        assert await _count(db_session, OutboxEventModel) == 2
        assert await _count(db_session, NotificationModel) == 0
        assert any(
            "checkout_notification_failed" in record.message
            for record in caplog.records
        )


E2E_SHOPPER = UUID("11111111-1111-1111-1111-111111111111")
E2E_OTHER = UUID("22222222-2222-2222-2222-222222222222")


async def _seed_cart_user(db_session: AsyncSession, user_id: UUID) -> None:
    db_session.add(
        UserModel(
            id=user_id,
            email=f"{user_id}@example.com",
            password_hash="x",
            role="shopper",
        )
    )
    await db_session.commit()


async def _seed_catalog_product(
    db_session: AsyncSession,
    product_id: str,
    price: str,
    currency: str = "USD",
    active: bool = True,
    stock: int = 10,
) -> None:
    db_session.add(
        ProductModel(
            id=product_id,
            name=f"Product {product_id}",
            description=None,
            price=Decimal(price),
            currency=currency,
            active=active,
        )
    )
    await db_session.flush()
    repo = SqlAlchemyInventoryRepository(db_session)
    await repo.save(
        Inventory(
            product_id=product_id,
            available_quantity=stock,
            reserved_quantity=0,
        )
    )
    await db_session.commit()


async def _seed_cart_line(
    db_session: AsyncSession, owner: UUID, product_id: str, quantity: int
) -> UUID:
    from app.modules.cart.infrastructure.sqlalchemy_repository import (
        SqlAlchemyCartRepository,
    )
    from app.modules.cart.domain.entities import CartLine

    carts = SqlAlchemyCartRepository(db_session)
    cart = await carts.get_or_create(owner)
    await carts.save_line(
        CartLine(cart_id=cart.id, product_id=product_id, quantity=quantity)
    )
    await db_session.commit()
    return cart.id


async def _cart_id(client: httpx.AsyncClient) -> UUID:
    response = await client.get("/api/v1/cart")
    assert response.status_code == 200, response.text
    return UUID(response.json()["cart_id"])


class TestCartShapeRejected:
    @pytest.mark.asyncio
    async def test_mixing_cart_id_with_inline_fields_returns_422(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_cart_user(db_session, E2E_SHOPPER)
        await _seed_catalog_product(db_session, "P1", "19.99")
        cart_id = await _seed_cart_line(db_session, E2E_SHOPPER, "P1", 1)

        for extra in (
            {"items": [{"product_id": "P1", "quantity": 1}]},
            {"amount": "19.99"},
            {"currency": "USD"},
        ):
            response = await client.post(
                CHECKOUT_URL, json={"cart_id": str(cart_id), **extra}
            )
            assert response.status_code == 422, extra
            assert set(response.json()) == {"detail"}

        assert await _count(db_session, OrderModel) == 0


class TestCartCheckoutE2E:
    @pytest.mark.asyncio
    async def test_cart_checkout_derives_amount_and_clears_cart(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_cart_user(db_session, E2E_SHOPPER)
        await _seed_catalog_product(db_session, "P1", "10.00", stock=10)
        await _seed_catalog_product(db_session, "P2", "5.00", stock=10)

        assert (
            await client.post(
                "/api/v1/cart/items", json={"product_id": "P1", "quantity": 2}
            )
        ).status_code == 200
        assert (
            await client.post(
                "/api/v1/cart/items", json={"product_id": "P2", "quantity": 1}
            )
        ).status_code == 200
        cart = (await client.get("/api/v1/cart")).json()
        assert cart["subtotal"] == "25.00"

        response = await client.post(CHECKOUT_URL, json={"cart_id": cart["cart_id"]})

        assert response.status_code == 201, response.text
        assert response.json()["status"] == "confirmed"
        payments = (await db_session.execute(select(PaymentModel))).scalars().all()
        assert len(payments) == 1
        assert payments[0].amount == Decimal("25.00")
        assert payments[0].currency == "USD"
        cleared = (await client.get("/api/v1/cart")).json()
        assert cleared["items"] == []
        assert cleared["subtotal"] == "0.00"
        assert await _count(db_session, OrderModel) == 1

    @pytest.mark.asyncio
    async def test_cart_checkout_uses_live_catalog_price(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_cart_user(db_session, E2E_SHOPPER)
        await _seed_catalog_product(db_session, "P1", "10.00", stock=10)
        assert (
            await client.post(
                "/api/v1/cart/items", json={"product_id": "P1", "quantity": 2}
            )
        ).status_code == 200

        await db_session.execute(
            update(ProductModel)
            .where(ProductModel.id == "P1")
            .values(price=Decimal("14.50"))
        )
        await db_session.commit()
        cart_id = await _cart_id(client)

        response = await client.post(CHECKOUT_URL, json={"cart_id": str(cart_id)})

        assert response.status_code == 201, response.text
        payments = (await db_session.execute(select(PaymentModel))).scalars().all()
        assert len(payments) == 1
        assert payments[0].amount == Decimal("29.00")

    @pytest.mark.asyncio
    async def test_missing_cart_returns_404(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_cart_user(db_session, E2E_SHOPPER)

        response = await client.post(CHECKOUT_URL, json={"cart_id": str(uuid4())})

        assert response.status_code == 404
        assert response.json() == {"detail": "Cart not found"}
        assert await _count(db_session, OrderModel) == 0

    @pytest.mark.asyncio
    async def test_other_owners_cart_returns_404(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_cart_user(db_session, E2E_SHOPPER)
        await _seed_cart_user(db_session, E2E_OTHER)
        await _seed_catalog_product(db_session, "P1", "10.00", stock=10)
        other_cart = await _seed_cart_line(db_session, E2E_OTHER, "P1", 1)

        response = await client.post(CHECKOUT_URL, json={"cart_id": str(other_cart)})

        assert response.status_code == 404
        assert response.json() == {"detail": "Cart not found"}
        assert await _count(db_session, OrderModel) == 0

    @pytest.mark.asyncio
    async def test_empty_cart_returns_422(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_cart_user(db_session, E2E_SHOPPER)
        cart_id = await _cart_id(client)

        response = await client.post(CHECKOUT_URL, json={"cart_id": str(cart_id)})

        assert response.status_code == 422
        assert response.json() == {"detail": "Cart is empty"}
        assert await _count(db_session, OrderModel) == 0

    @pytest.mark.asyncio
    async def test_fully_inactive_cart_returns_422(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_cart_user(db_session, E2E_SHOPPER)
        await _seed_catalog_product(db_session, "P1", "10.00", active=False, stock=10)
        cart_id = await _seed_cart_line(db_session, E2E_SHOPPER, "P1", 1)

        response = await client.post(CHECKOUT_URL, json={"cart_id": str(cart_id)})

        assert response.status_code == 422
        assert response.json() == {"detail": "Cart is empty"}
        assert await _count(db_session, OrderModel) == 0

    @pytest.mark.asyncio
    async def test_mixed_currency_cart_returns_422(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_cart_user(db_session, E2E_SHOPPER)
        await _seed_catalog_product(db_session, "USD-ITEM", "10.00", "USD", stock=10)
        await _seed_catalog_product(db_session, "EUR-ITEM", "8.00", "EUR", stock=10)
        cart_id = await _seed_cart_line(db_session, E2E_SHOPPER, "USD-ITEM", 1)
        await _seed_cart_line(db_session, E2E_SHOPPER, "EUR-ITEM", 1)

        response = await client.post(CHECKOUT_URL, json={"cart_id": str(cart_id)})

        assert response.status_code == 422
        assert set(response.json()) == {"detail"}
        assert await _count(db_session, OrderModel) == 0


class TestCartClearRetainE2E:
    @pytest.mark.asyncio
    async def test_confirmed_checkout_clears_but_stock_cancel_retains(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_cart_user(db_session, E2E_SHOPPER)
        await _seed_catalog_product(db_session, "P1", "10.00", stock=1)
        cart_id = await _seed_cart_line(db_session, E2E_SHOPPER, "P1", 2)

        response = await client.post(CHECKOUT_URL, json={"cart_id": str(cart_id)})

        assert response.status_code == 201
        assert response.json()["status"] == "cancelled"
        assert response.json()["cancel_reason"] == "insufficient_stock"
        retained = (await client.get("/api/v1/cart")).json()
        assert [(i["product_id"], i["quantity"]) for i in retained["items"]] == [
            ("P1", 2)
        ]

    @pytest.mark.asyncio
    async def test_payment_decline_retains_cart(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_cart_user(db_session, E2E_SHOPPER)
        await _seed_catalog_product(db_session, "P1", "199.99", stock=10)
        cart_id = await _seed_cart_line(db_session, E2E_SHOPPER, "P1", 1)

        response = await client.post(CHECKOUT_URL, json={"cart_id": str(cart_id)})

        assert response.status_code == 201
        assert response.json()["status"] == "cancelled"
        assert response.json()["cancel_reason"] == "payment_declined"
        retained = (await client.get("/api/v1/cart")).json()
        assert [(i["product_id"], i["quantity"]) for i in retained["items"]] == [
            ("P1", 1)
        ]


class TestCartIdempotencyE2E:
    @pytest.mark.asyncio
    async def test_replay_after_clear_returns_cached_without_second_order(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_cart_user(db_session, E2E_SHOPPER)
        await _seed_catalog_product(db_session, "P1", "10.00", stock=10)
        cart_id = await _seed_cart_line(db_session, E2E_SHOPPER, "P1", 2)
        headers = {"Idempotency-Key": "cart-e2e-replay-1"}

        first = await client.post(
            CHECKOUT_URL, json={"cart_id": str(cart_id)}, headers=headers
        )
        assert first.status_code == 201, first.text
        assert (await client.get("/api/v1/cart")).json()["items"] == []

        second = await client.post(
            CHECKOUT_URL, json={"cart_id": str(cart_id)}, headers=headers
        )

        assert second.status_code == 201
        assert second.json() == first.json()
        assert await _count(db_session, OrderModel) == 1
        assert await _count(db_session, PaymentModel) == 1


class TestCartTotalCapE2E:
    @pytest.mark.asyncio
    async def test_over_limit_derived_total_returns_422(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_cart_user(db_session, E2E_SHOPPER)
        await _seed_catalog_product(db_session, "P1", "600000000.00", stock=10)
        cart_id = await _seed_cart_line(db_session, E2E_SHOPPER, "P1", 2)

        response = await client.post(CHECKOUT_URL, json={"cart_id": str(cart_id)})

        assert response.status_code == 422
        assert response.json() == {"detail": "Cart total exceeds maximum amount"}
        assert await _count(db_session, OrderModel) == 0


class TestClaimReuseAfterInvalidE2E:
    @pytest.mark.asyncio
    async def test_empty_then_filled_cart_reuses_same_key(
        self, client, db_session, deterministic_payments
    ) -> None:
        await _seed_cart_user(db_session, E2E_SHOPPER)
        await _seed_catalog_product(db_session, "P1", "10.00", stock=10)
        cart_id = await _cart_id(client)
        headers = {"Idempotency-Key": "cart-e2e-reuse-after-invalid-1"}

        rejected = await client.post(
            CHECKOUT_URL, json={"cart_id": str(cart_id)}, headers=headers
        )
        assert rejected.status_code == 422
        assert rejected.json() == {"detail": "Cart is empty"}

        assert (
            await client.post(
                "/api/v1/cart/items", json={"product_id": "P1", "quantity": 1}
            )
        ).status_code == 200

        retried = await client.post(
            CHECKOUT_URL, json={"cart_id": str(cart_id)}, headers=headers
        )

        assert retried.status_code == 201, retried.text
        assert retried.json()["status"] == "confirmed"
        assert await _count(db_session, OrderModel) == 1
