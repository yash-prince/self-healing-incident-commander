import app as app_module


async def fake_verify(token):
    return None


def test_create_and_get_order(client, monkeypatch):
    monkeypatch.setattr(app_module, "verify_token", fake_verify)
    r = client.post("/orders", json={"token": "tok_abc", "items": ["widget"]})
    assert r.status_code == 200
    order_id = r.json()["order_id"]
    r = client.get(f"/orders/{order_id}")
    assert r.status_code == 200
    assert r.json()["items"] == ["widget"]


def test_empty_items_rejected(client, monkeypatch):
    monkeypatch.setattr(app_module, "verify_token", fake_verify)
    r = client.post("/orders", json={"token": "tok_abc", "items": []})
    assert r.status_code == 400


def test_get_missing_order_404(client):
    r = client.get("/orders/ord_nope")
    assert r.status_code == 404


def test_chaos_flag_roundtrip(client):
    client.post("/_chaos", json={"latency_ms": 800})
    assert client.get("/_chaos").json()["latency_ms"] == 800
    client.post("/_chaos", json={"latency_ms": 0})
