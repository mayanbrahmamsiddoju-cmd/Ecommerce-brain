from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config import ConfigurationError
from app.core.logging import log_request
from app.database.session import get_engine

app = FastAPI(title="AI E-commerce Operations Brain")


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = str(uuid4())
    request.state.request_id = request_id
    started = perf_counter()
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    log_request(
        request_id,
        request.method,
        response.status_code,
        (perf_counter() - started) * 1000,
    )
    return response


class HealthResponse(BaseModel):
    status: str


@app.get("/api/v1/health", response_model=HealthResponse, tags=["health"])
def health() -> HealthResponse:
    return HealthResponse(status="ok")


@app.get("/api/v1/ready", tags=["health"])
def readiness(request: Request):
    try:
        with get_engine().connect() as connection:
            connection.execute(text("SELECT 1"))
    except (ConfigurationError, SQLAlchemyError):
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": "DEPENDENCY_UNAVAILABLE",
                    "message": "The service is not ready.",
                    "details": [],
                    "request_id": request.state.request_id,
                }
            },
        )
    return {"status": "ready"}
