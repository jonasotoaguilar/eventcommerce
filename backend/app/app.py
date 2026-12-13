import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from sqlalchemy import text

from app.messaging_runtime import create_messaging_runtime
from app.modules.cart.api.container import cart_container
from app.modules.cart.api.routes import router as cart_router
from app.modules.catalog.api.container import catalog_container
from app.modules.catalog.api.routes import router as catalog_router
from app.modules.checkout.api.container import checkout_container
from app.modules.checkout.api.routes import router as checkout_router
from app.modules.iam.api.container import iam_container
from app.modules.iam.api.routes import router as iam_router
from app.modules.inventory.api.container import inventory_container
from app.modules.inventory.api.routes import router as inventory_router
from app.modules.notifications.api.container import notifications_container
from app.modules.notifications.api.routes import router as notifications_router
from app.modules.operator.api.container import operator_container
from app.modules.operator.api.routes import router as operator_router
from app.modules.orders.api.container import orders_container
from app.modules.orders.api.routes import router as orders_router
from app.modules.payments.api.container import payments_container
from app.modules.payments.api.routes import router as payments_router
from app.shared.config import get_settings
from app.shared.db.session import get_engine, get_session_factory
from app.shared.observability.metrics import render as render_metrics
from app.shared.observability.middleware import RequestContextMiddleware

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    session_factory = get_session_factory()
    runtime = create_messaging_runtime(settings, session_factory)
    app.state.messaging_runtime = runtime
    try:
        await runtime.start()
    except Exception:  # noqa: BLE001
        logger.exception("messaging_runtime_start_failed")
    try:
        yield
    finally:
        try:
            await asyncio.wait_for(runtime.stop(), timeout=10.0)
        except asyncio.TimeoutError:
            logger.error("messaging_runtime_shutdown_timeout")
        except Exception:  # noqa: BLE001
            logger.exception("messaging_runtime_stop_failed")


async def _database_ready() -> bool:
    try:
        async with get_engine().connect() as connection:
            await connection.execute(text("SELECT 1"))
        return True
    except Exception:  # noqa: BLE001
        logger.warning("readiness_database_unavailable")
        return False


def _messaging_status(app: FastAPI) -> dict[str, bool]:
    runtime = getattr(app.state, "messaging_runtime", None)
    status = getattr(runtime, "status", None)
    if not callable(status):
        return {"messaging": False}
    try:
        result = status()
    except Exception:  # noqa: BLE001
        return {"messaging": False}
    if not isinstance(result, dict):
        return {"messaging": False}
    return {f"messaging.{name}": bool(ok) for name, ok in result.items()}


def create_app() -> FastAPI:
    settings = get_settings()

    orders_container.wire(modules=["app.modules.orders.api.routes"])
    inventory_container.wire(modules=["app.modules.inventory.api.routes"])
    notifications_container.wire(modules=["app.modules.notifications.api.routes"])
    payments_container.wire(modules=["app.modules.payments.api.routes"])
    checkout_container.wire(modules=["app.modules.checkout.api.routes"])
    catalog_container.wire(modules=["app.modules.catalog.api.routes"])
    cart_container.wire(modules=["app.modules.cart.api.routes"])
    iam_container.wire(modules=["app.modules.iam.api.routes"])
    operator_container.wire(modules=["app.modules.operator.api.routes"])

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
        lifespan=lifespan,
    )
    app.add_middleware(RequestContextMiddleware)

    @app.get("/health", tags=["health"])
    def healthcheck() -> dict[str, str]:
        """Liveness: the process answers. Dependencies are reported by /ready."""
        return {"status": "ok", "service": settings.app_name}

    @app.get("/ready", tags=["health"])
    async def readiness(response: Response) -> dict[str, object]:
        """Readiness: the dependencies this process needs are usable."""
        checks: dict[str, bool] = {"database": await _database_ready()}
        checks.update(_messaging_status(app))
        ready = all(checks.values())
        response.status_code = 200 if ready else 503
        return {"status": "ready" if ready else "not_ready", "checks": checks}

    @app.get("/metrics", tags=["health"])
    def metrics() -> Response:
        return Response(
            content=render_metrics(),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    app.include_router(orders_router, prefix="/api/v1")
    app.include_router(inventory_router, prefix="/api/v1")
    app.include_router(payments_router, prefix="/api/v1")
    app.include_router(notifications_router, prefix="/api/v1")
    app.include_router(checkout_router, prefix="/api/v1")
    app.include_router(catalog_router, prefix="/api/v1")
    app.include_router(cart_router, prefix="/api/v1")
    app.include_router(iam_router, prefix="/api/v1")
    app.include_router(operator_router, prefix="/api/v1")

    return app


app = create_app()
