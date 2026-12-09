from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.auth import router as auth_router
from app.api.v1.ingestion import router as ingestion_router
from app.api.v1.ingestion_mappings import router as ingestion_mappings_router
from app.api.v1.users import router as users_router
from app.config import ConfigurationError
from app.core.exceptions import ApiError
from app.core.logging import log_request
from app.database.session import get_engine

app = FastAPI(title="AI E-commerce Operations Brain")
app.include_router(auth_router)
app.include_router(ingestion_router)
app.include_router(ingestion_mappings_router)
app.include_router(users_router)


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "details": [],
                "request_id": request.state.request_id,
            }
        },
        headers={"WWW-Authenticate": "Bearer"} if exc.status_code == 401 else None,
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": "The request could not be processed.",
                "details": [],
                "request_id": request.state.request_id,
            }
        },
    )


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
