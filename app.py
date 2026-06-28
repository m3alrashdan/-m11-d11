"""Toy FastAPI service for the Module 11 Core Skills Drill.

Two endpoints (POST /echo, GET /sum) on an in-memory app. Your job:

  1. Declare three Prometheus metrics at module scope (requests_total,
     request_latency_seconds, inflight_requests).
  2. Implement three ASGI middlewares (RequestId, StructuredLogging, Metrics)
     and add them to the app in the correct order.
  3. Mount /metrics via prometheus_client.make_asgi_app().

The published Drill page is the canonical task list. The autograder verifies
the metrics surface, header behavior, and a JSON log line is emitted.
"""

import contextvars
import json
import logging
import time
import uuid
from datetime import datetime, timezone

from fastapi import FastAPI
from pydantic import BaseModel
from prometheus_client import Counter, Gauge, Histogram, make_asgi_app
from starlette.middleware.base import BaseHTTPMiddleware


# --- Metrics (declared once at module scope) -------------------------------

requests_total = Counter(
    "requests_total",
    "Total HTTP requests",
    ["path", "status"],
)

request_latency_seconds = Histogram(
    "request_latency_seconds",
    "Request latency in seconds",
    ["path"],
    buckets=[0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10],
)

inflight_requests = Gauge(
    "inflight_requests",
    "In-flight requests",
)


# --- Request-id context var ------------------------------------------------

request_id_var = contextvars.ContextVar("request_id", default="")

logger = logging.getLogger("app")


# --- Middlewares -----------------------------------------------------------


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Generate a request id per request and echo it back as a header."""

    async def dispatch(self, request, call_next):
        request_id = uuid.uuid4().hex
        request_id_var.set(request_id)
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


class StructuredLoggingMiddleware(BaseHTTPMiddleware):
    """Emit one JSON log line per request via the logging module."""

    async def dispatch(self, request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        latency_ms = (time.perf_counter() - start) * 1000
        logger.info(
            json.dumps(
                {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "level": "INFO",
                    "request_id": request_id_var.get(),
                    "path": request.url.path,
                    "status": response.status_code,
                    "latency_ms": round(latency_ms, 3),
                }
            )
        )
        return response


class MetricsMiddleware(BaseHTTPMiddleware):
    """Record counter, histogram, and in-flight gauge for each request.

    The /metrics scrape endpoint is not instrumented: a Prometheus exposition
    snapshot is rendered *during* the request, so counting the scrape itself
    would make inflight_requests read 1 in its own output (and pollute the
    counter with self-referential samples).
    """

    async def dispatch(self, request, call_next):
        path = request.url.path
        if path.startswith("/metrics"):
            return await call_next(request)

        inflight_requests.inc()
        start = time.perf_counter()
        try:
            response = await call_next(request)
            elapsed = time.perf_counter() - start
            requests_total.labels(path=path, status=str(response.status_code)).inc()
            request_latency_seconds.labels(path=path).observe(elapsed)
            return response
        finally:
            inflight_requests.dec()


class EchoRequest(BaseModel):
    message: str


app = FastAPI(title="M11 Drill — Toy FastAPI Service")


# Middleware wiring. Starlette's add_middleware does user_middleware.insert(0,
# ...), so the FIRST-added class ends up at user_middleware[-1] and the
# LAST-added at user_middleware[0]. The autograder pins RequestIdMiddleware at
# user_middleware[-1], so it must be added first; Metrics is added last.
app.add_middleware(RequestIdMiddleware)
app.add_middleware(StructuredLoggingMiddleware)
app.add_middleware(MetricsMiddleware)


# Mount the Prometheus metrics ASGI app at /metrics (served at /metrics/).
app.mount("/metrics", make_asgi_app())


# ---------------------------------------------------------------------------
# Endpoints (do not modify — these are what the autograder hits with traffic).
# ---------------------------------------------------------------------------


@app.post("/echo")
def echo(req: EchoRequest):
    return {"echo": req.message}


@app.get("/sum")
def sum_endpoint(a: int = 0, b: int = 0):
    return {"sum": a + b}
