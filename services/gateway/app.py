import asyncio
import json
import os
import time
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

SERVICE = "gateway"
LOG_DIR = os.environ.get("LOG_DIR", "/var/log/app")
AUTH_URL = os.environ.get("AUTH_URL", "http://auth:8000")
PAYMENT_URL = os.environ.get("PAYMENT_URL", "http://payment:8000")
ORDERS_URL = os.environ.get("ORDERS_URL", "http://orders:8000")
DOWNSTREAM_TIMEOUT_S = float(os.environ.get("DOWNSTREAM_TIMEOUT_S", "3.0"))
UNLOGGED_PATHS = {"/health", "/_chaos"}

chaos = {"latency_ms": 0}
app = FastAPI(title=SERVICE)


def log(level: str, message: str, **fields) -> None:
    line = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "service": SERVICE,
        "level": level,
        "message": message,
        **fields,
    }
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(os.path.join(LOG_DIR, f"{SERVICE}.jsonl"), "a") as f:
        f.write(json.dumps(line) + "\n")


@app.middleware("http")
async def observe(request: Request, call_next):
    if request.url.path in UNLOGGED_PATHS:
        return await call_next(request)
    if chaos["latency_ms"]:
        await asyncio.sleep(chaos["latency_ms"] / 1000)
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception as exc:
        log("ERROR", f"unhandled {exc.__class__.__name__}: {exc}", event="request",
            method=request.method, path=request.url.path, status=500,
            latency_ms=round((time.perf_counter() - start) * 1000, 2))
        return JSONResponse({"detail": "internal server error"}, status_code=500)
    latency_ms = round((time.perf_counter() - start) * 1000, 2)
    level = "ERROR" if response.status_code >= 500 else "INFO"
    log(level, "request handled", event="request", method=request.method,
        path=request.url.path, status=response.status_code, latency_ms=latency_ms)
    return response


async def call(method: str, name: str, url: str, **kwargs) -> httpx.Response:
    try:
        async with httpx.AsyncClient(timeout=DOWNSTREAM_TIMEOUT_S) as client:
            return await client.request(method, url, **kwargs)
    except httpx.TimeoutException:
        log("ERROR", f"timeout calling {name}", event="downstream_error", target=name)
        raise HTTPException(status_code=504, detail=f"{name} timed out")
    except httpx.HTTPError as exc:
        log("ERROR", f"{name} unreachable: {exc.__class__.__name__}",
            event="downstream_error", target=name)
        raise HTTPException(status_code=502, detail=f"{name} unavailable")


class LoginRequest(BaseModel):
    username: str
    password: str


@app.post("/api/login")
async def api_login(req: LoginRequest):
    r = await call("POST", "auth", f"{AUTH_URL}/login", json=req.model_dump())
    return JSONResponse(r.json(), status_code=r.status_code)


class CheckoutRequest(BaseModel):
    token: str
    amount: float
    items: list[str]


@app.post("/api/checkout")
async def api_checkout(req: CheckoutRequest):
    pay = await call("POST", "payment", f"{PAYMENT_URL}/charge",
                     json={"token": req.token, "amount": req.amount})
    if pay.status_code != 200:
        return JSONResponse(pay.json(), status_code=pay.status_code)
    order = await call("POST", "orders", f"{ORDERS_URL}/orders",
                       json={"token": req.token, "items": req.items})
    if order.status_code != 200:
        return JSONResponse(order.json(), status_code=order.status_code)
    return {"charge_id": pay.json()["charge_id"], "order_id": order.json()["order_id"]}


@app.get("/api/orders/{order_id}")
async def api_get_order(order_id: str):
    r = await call("GET", "orders", f"{ORDERS_URL}/orders/{order_id}")
    return JSONResponse(r.json(), status_code=r.status_code)


@app.get("/health")
async def health():
    return {"status": "ok", "service": SERVICE}


class ChaosConfig(BaseModel):
    latency_ms: int = 0


@app.post("/_chaos")
async def set_chaos(cfg: ChaosConfig):
    chaos["latency_ms"] = cfg.latency_ms
    log("WARNING", f"chaos config set: latency_ms={cfg.latency_ms}", event="chaos")
    return chaos


@app.get("/_chaos")
async def get_chaos():
    return chaos
