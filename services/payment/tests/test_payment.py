import app as app_module


async def fake_verify(token):
    return None


def test_charge_succeeds(client, monkeypatch):
    monkeypatch.setattr(app_module, "verify_token", fake_verify)
    r = client.post("/charge", json={"token": "tok_abc", "amount": 25.0})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "succeeded"
    assert body["charge_id"].startswith("ch_")


def test_charge_rejects_non_positive_amount(client, monkeypatch):
    monkeypatch.setattr(app_module, "verify_token", fake_verify)
    r = client.post("/charge", json={"token": "tok_abc", "amount": -5.0})
    assert r.status_code == 400


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["service"] == "payment"


def test_chaos_flag_roundtrip(client):
    r = client.post("/_chaos", json={"latency_ms": 1500})
    assert r.status_code == 200
    assert client.get("/_chaos").json()["latency_ms"] == 1500
    client.post("/_chaos", json={"latency_ms": 0})
    assert client.get("/_chaos").json()["latency_ms"] == 0
