import logging
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI

from app.agents.registry import log_agent_roster
from app.api.router import router
from app.core.settings import settings
from app.domain.schemas import HealthStatus

logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s: %(message)s")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Settings rejects any non-demo value at import time; this is a runtime echo
    # of that guarantee so operators see the active boundary in the logs.
    logger.info(
        "Demo boundary active: app_env=%s demo_mode=%s trading_execution_enabled=%s",
        settings.app_env,
        settings.demo_mode,
        settings.trading_execution_enabled,
    )
    log_agent_roster()
    yield


app = FastAPI(
    title="AI Trading Intelligence Demo API",
    description=(
        "Demo-only API. Market data and trade records are simulated; "
        "this service cannot execute trades."
    ),
    version="0.1.0",
    docs_url="/api/trading/docs",
    openapi_url="/api/trading/openapi.json",
    lifespan=lifespan,
)
app.include_router(router, prefix="/api/trading")


@app.get("/", response_model=HealthStatus, include_in_schema=False)
def service_root() -> HealthStatus:
    return HealthStatus()
