import httpx
from fastapi import HTTPException

import app as app_module


def fake_call(responses):
    """responses: list of (status_code, json_body) popped per downstream call."""
    queue = list(responses)

    async def _call(method, name, url, **kwargs):
        status, body = queue.pop(0)
        return httpx.Response(status, json=body, request=httpx.Request(method, url))

    return _call


def test_checkout_happy_path(client, monkeypatch):
    monkeypatch.setattr(app_module, "call", fake_call([
        (200, {"charge_id": "ch_1", "status": "succeeded"}),
        (200, {"order_id": "ord_1", "items": ["x"], "status": "created"}),
    ]))
    r = client.post("/api/checkout", json={"token": "tok_a", "amount": 10, "items": ["x"]})
    assert r.status_code == 200
    assert r.json() == {"charge_id": "ch_1", "order_id": "ord_1"}


def test_checkout_forwards_downstream_4xx(client, monkeypatch):
    monkeypatch.setattr(app_module, "call", fake_call([
        (400, {"detail": "amount must be positive"}),
    ]))
    r = client.post("/api/checkout", json={"token": "tok_a", "amount": -1, "items": ["x"]})
    assert r.status_code == 400


def test_checkout_maps_downstream_timeout_to_504(client, monkeypatch):
    async def timeout_call(method, name, url, **kwargs):
        raise HTTPException(status_code=504, detail=f"{name} timed out")

    monkeypatch.setattr(app_module, "call", timeout_call)
    r = client.post("/api/checkout", json={"token": "tok_a", "amount": 10, "items": ["x"]})
    assert r.status_code == 504


def test_login_proxies_auth(client, monkeypatch):
    monkeypatch.setattr(app_module, "call", fake_call([
        (200, {"token": "tok_xyz", "user": "alice"}),
    ]))
    r = client.post("/api/login", json={"username": "alice", "password": "pw"})
    assert r.status_code == 200
    assert r.json()["token"] == "tok_xyz"


def test_chaos_flag_roundtrip(client):
    client.post("/_chaos", json={"latency_ms": 100})
    assert client.get("/_chaos").json()["latency_ms"] == 100
    client.post("/_chaos", json={"latency_ms": 0})
