def test_login_returns_token(client):
    r = client.post("/login", json={"username": "alice", "password": "hunter2"})
    assert r.status_code == 200
    assert r.json()["token"].startswith("tok_")


def test_login_requires_credentials(client):
    r = client.post("/login", json={"username": "", "password": ""})
    assert r.status_code == 400


def test_verify_accepts_valid_token(client):
    token = client.post("/login", json={"username": "a", "password": "b"}).json()["token"]
    r = client.post("/verify", json={"token": token})
    assert r.status_code == 200
    assert r.json()["valid"] is True


def test_verify_rejects_bad_token(client):
    r = client.post("/verify", json={"token": "garbage"})
    assert r.status_code == 401


def test_chaos_flag_roundtrip(client):
    client.post("/_chaos", json={"latency_ms": 300})
    assert client.get("/_chaos").json()["latency_ms"] == 300
    client.post("/_chaos", json={"latency_ms": 0})
