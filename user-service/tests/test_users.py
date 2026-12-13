import jwt

USER = {"email": "alice@example.com", "password": "S3cure-pass!", "full_name": "Alice Example"}


def _login(client, email, password):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def _auth(token):
    return {"Authorization": "Bearer " + token}


def test_register_and_duplicate(client):
    r = client.post("/api/auth/register", json=USER)
    assert r.status_code == 201
    body = r.json()
    assert body["email"] == USER["email"]
    assert body["role"] == "customer"
    assert "password" not in body and "password_hash" not in body

    dup = client.post("/api/auth/register", json=USER)
    assert dup.status_code == 409


def test_register_validation(client):
    r = client.post("/api/auth/register", json={**USER, "email": "bad", "password": "short"})
    assert r.status_code == 422


def test_login_success_returns_valid_jwt(client):
    r = _login(client, USER["email"], USER["password"])
    assert r.status_code == 200
    token = r.json()["access_token"]
    claims = jwt.decode(token, "test-secret-test-secret-test-secret-123", algorithms=["HS256"])
    assert claims["email"] == USER["email"]
    assert claims["role"] == "customer"


def test_login_wrong_password_and_unknown_user_look_the_same(client):
    a = _login(client, USER["email"], "wrong-password")
    b = _login(client, "ghost@example.com", "whatever123")
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()


def test_profile_requires_token(client):
    assert client.get("/api/users/me").status_code == 401
    assert client.get("/api/users/me", headers=_auth("garbage")).status_code == 401


def test_profile_read_update(client):
    token = _login(client, USER["email"], USER["password"]).json()["access_token"]
    me = client.get("/api/users/me", headers=_auth(token))
    assert me.status_code == 200
    r = client.put("/api/users/me", headers=_auth(token), json={"phone": "+15550001111", "address": "1 Main St"})
    assert r.status_code == 200
    assert r.json()["phone"] == "+15550001111"
    assert r.json()["full_name"] == USER["full_name"]  # untouched fields are preserved


def test_change_password(client):
    token = _login(client, USER["email"], USER["password"]).json()["access_token"]
    bad = client.put(
        "/api/users/me/password", headers=_auth(token),
        json={"current_password": "nope-nope", "new_password": "New-S3cure-pass"},
    )
    assert bad.status_code == 400
    ok = client.put(
        "/api/users/me/password", headers=_auth(token),
        json={"current_password": USER["password"], "new_password": "New-S3cure-pass"},
    )
    assert ok.status_code == 204
    assert _login(client, USER["email"], USER["password"]).status_code == 401
    assert _login(client, USER["email"], "New-S3cure-pass").status_code == 200


def test_admin_only_endpoint(client):
    user_token = _login(client, USER["email"], "New-S3cure-pass").json()["access_token"]
    admin_token = _login(client, "admin@example.com", "Admin-pass-123").json()["access_token"]
    uid = client.get("/api/users/me", headers=_auth(user_token)).json()["id"]
    assert client.get("/api/users/" + uid, headers=_auth(user_token)).status_code == 403
    assert client.get("/api/users/" + uid, headers=_auth(admin_token)).status_code == 200
    assert client.get("/api/users/does-not-exist", headers=_auth(admin_token)).status_code == 404


def test_health_ready_metrics(client):
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/ready").status_code == 200
    m = client.get("/metrics")
    assert m.status_code == 200 and "http_requests_total" in m.text
