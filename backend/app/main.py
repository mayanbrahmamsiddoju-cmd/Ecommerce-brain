from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="AI E-commerce Operations Brain")


class HealthResponse(BaseModel):
    status: str


@app.get("/api/v1/health", response_model=HealthResponse, tags=["health"])
def health() -> HealthResponse:
    return HealthResponse(status="ok")
