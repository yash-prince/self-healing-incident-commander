"""Synthetic traffic against the gateway: day/night sinusoid + jitter."""
import asyncio
import math
import os
import random
import time

import httpx

GATEWAY = os.environ.get("GATEWAY_URL", "http://gateway:8000")
BASE_RPS = float(os.environ.get("BASE_RPS", "4"))
PERIOD_S = float(os.environ.get("PERIOD_S", "600"))
CATALOG = ["widget", "gizmo", "sprocket", "flange", "doohickey", "gadget"]

tokens: list[str] = []
order_ids: list[str] = []
stats = {"sent": 0, "ok": 0, "client_err": 0, "server_err": 0, "net_err": 0}


def current_rate(elapsed: float) -> float:
    diurnal = 0.65 + 0.35 * math.sin(2 * math.pi * elapsed / PERIOD_S)
    return max(0.5, BASE_RPS * diurnal * random.uniform(0.85, 1.15))


async def do_action(client: httpx.AsyncClient) -> httpx.Response:
    roll = random.random()
    if not tokens or roll < 0.15:
        r = await client.post(f"{GATEWAY}/api/login", json={
            "username": f"user{random.randint(1, 50)}", "password": "hunter2"})
        if r.status_code == 200:
            tokens.append(r.json()["token"])
            del tokens[:-100]
        return r
    token = random.choice(tokens)
    if roll < 0.65:
        amount = -5.0 if random.random() < 0.03 else round(random.uniform(5, 200), 2)
        r = await client.post(f"{GATEWAY}/api/checkout", json={
            "token": token, "amount": amount,
            "items": random.sample(CATALOG, k=random.randint(1, 3))})
        if r.status_code == 200:
            order_ids.append(r.json()["order_id"])
            del order_ids[:-200]
        return r
    order_id = random.choice(order_ids) if order_ids and random.random() > 0.05 else "ord_missing"
    return await client.get(f"{GATEWAY}/api/orders/{order_id}")


async def one_request(client: httpx.AsyncClient) -> None:
    stats["sent"] += 1
    try:
        r = await do_action(client)
    except httpx.HTTPError:
        stats["net_err"] += 1
        return
    if r.status_code < 400:
        stats["ok"] += 1
    elif r.status_code < 500:
        stats["client_err"] += 1
    else:
        stats["server_err"] += 1


async def main() -> None:
    start = time.monotonic()
    last_report = start
    async with httpx.AsyncClient(timeout=8.0) as client:
        while True:
            asyncio.create_task(one_request(client))
            now = time.monotonic()
            if now - last_report > 30:
                print(f"[traffic] rate={current_rate(now - start):.1f}rps {stats}", flush=True)
                last_report = now
            await asyncio.sleep(1.0 / current_rate(now - start))


if __name__ == "__main__":
    asyncio.run(main())
