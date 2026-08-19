import asyncio
import json
import os
import random
import time
import uuid
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

SERVICE = "orders"
LOG_DIR = os.environ.get("LOG_DIR", "/var/log/app")
AUTH_URL = os.environ.get("AUTH_URL", "http://auth:8000")
FLAKE_RATE = float(os.environ.get("FLAKE_RATE", "0.005"))
UNLOGGED_PATHS = {"/health", "/_chaos"}

chaos = {"latency_ms": 0}
orders: dict[str, dict] = {}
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


async def verify_token(token: str) -> None:
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            r = await client.post(f"{AUTH_URL}/verify", json={"token": token})
    except httpx.TimeoutException:
        log("ERROR", "timeout calling auth", event="downstream_error", target="auth")
        raise HTTPException(status_code=504, detail="auth timed out")
    except httpx.HTTPError as exc:
        log("ERROR", f"auth unreachable: {exc.__class__.__name__}",
            event="downstream_error", target="auth")
        raise HTTPException(status_code=502, detail="auth unavailable")
    if r.status_code != 200:
        raise HTTPException(status_code=401, detail="invalid token")


class OrderRequest(BaseModel):
    token: str
    items: list[str]


@app.post("/orders")
async def create_order(req: OrderRequest):
    if not req.items:
        raise HTTPException(status_code=400, detail="items must not be empty")
    await verify_token(req.token)
    await asyncio.sleep(random.uniform(0.003, 0.012))  # simulated inventory check
    if random.random() < FLAKE_RATE:
        log("ERROR", "inventory backend connection reset", event="inventory_error")
        raise HTTPException(status_code=500, detail="inventory unavailable")
    order_id = f"ord_{uuid.uuid4().hex[:12]}"
    orders[order_id] = {"order_id": order_id, "items": req.items, "status": "created"}
    return orders[order_id]


@app.get("/orders/{order_id}")
async def get_order(order_id: str):
    if order_id not in orders:
        raise HTTPException(status_code=404, detail="order not found")
    return orders[order_id]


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
