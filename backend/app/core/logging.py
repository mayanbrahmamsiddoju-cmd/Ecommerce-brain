import json
import logging
from datetime import UTC, datetime

logger = logging.getLogger("operations_brain.requests")
logger.setLevel(logging.INFO)
if not logger.handlers:
    logger.addHandler(logging.StreamHandler())
logger.propagate = False


def log_request(
    request_id: str, method: str, status_code: int, duration_ms: float
) -> None:
    logger.info(
        json.dumps(
            {
                "timestamp": datetime.now(UTC).isoformat(),
                "level": "INFO",
                "service": "api",
                "event": "request_completed",
                "request_id": request_id,
                "method": method,
                "status_code": status_code,
                "duration_ms": round(duration_ms, 2),
            }
        )
    )
