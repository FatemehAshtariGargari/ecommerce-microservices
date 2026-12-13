def _create(client, admin, **over):
    body = {"sku": "KB-001", "name": "Mechanical Keyboard", "description": "Clicky switches",
            "price": 89.9, "category": "peripherals", "stock": 10}
    body.update(over)
    return client.post("/api/products", json=body, headers=admin)


def test_create_requires_admin(client, customer):
    body = {"sku": "X", "name": "X", "price": 1}
    assert client.post("/api/products", json=body).status_code == 401
    assert client.post("/api/products", json=body, headers=customer).status_code == 403


def test_crud_flow(client, admin):
    r = _create(client, admin)
    assert r.status_code == 201
    pid = r.json()["id"]

    assert client.get("/api/products/" + pid).json()["name"] == "Mechanical Keyboard"

    upd = client.put("/api/products/" + pid, json={"price": 79.5, "stock": 7}, headers=admin)
    assert upd.status_code == 200
    assert upd.json()["price"] == 79.5 and upd.json()["name"] == "Mechanical Keyboard"

    assert client.delete("/api/products/" + pid, headers=admin).status_code == 204
    assert client.get("/api/products/" + pid).status_code == 404
    assert client.delete("/api/products/" + pid, headers=admin).status_code == 404


def test_duplicate_sku_and_validation(client, admin):
    assert _create(client, admin).status_code == 201
    assert _create(client, admin).status_code == 409
    assert _create(client, admin, sku="NEG", price=-5).status_code == 422
    assert client.get("/api/products/not-an-object-id").status_code == 404


def test_search_filters_and_paging(client, admin):
    _create(client, admin, sku="A1", name="Red Mug", category="kitchen", price=10, stock=5)
    _create(client, admin, sku="A2", name="Blue Mug", category="kitchen", price=15, stock=0)
    _create(client, admin, sku="A3", name="Laptop Stand", category="office", price=40, stock=3)

    r = client.get("/api/products", params={"q": "mug"}).json()
    assert r["total"] == 2
    assert {p["sku"] for p in r["items"]} == {"A1", "A2"}

    assert client.get("/api/products", params={"category": "office"}).json()["total"] == 1
    assert client.get("/api/products", params={"min_price": 12, "max_price": 50}).json()["total"] == 2
    assert client.get("/api/products", params={"in_stock": True}).json()["total"] == 2

    page = client.get("/api/products", params={"size": 2, "page": 2, "sort": "price"}).json()
    assert page["total"] == 3 and len(page["items"]) == 1 and page["items"][0]["sku"] == "A3"


def test_search_is_not_regex_injectable(client, admin):
    _create(client, admin, sku="A1", name="Plain Item")
    assert client.get("/api/products", params={"q": ".*"}).json()["total"] == 0


def test_reserve_and_release_stock(client, admin, internal):
    pid = _create(client, admin, stock=5).json()["id"]
    url = "/api/products/%s/reserve" % pid

    assert client.post(url, json={"quantity": 2}).status_code == 403  # no internal token
    ok = client.post(url, json={"quantity": 2}, headers=internal)
    assert ok.status_code == 200 and ok.json()["stock"] == 3

    too_many = client.post(url, json={"quantity": 4}, headers=internal)
    assert too_many.status_code == 409
    assert client.get("/api/products/" + pid).json()["stock"] == 3  # unchanged

    rel = client.post("/api/products/%s/release" % pid, json={"quantity": 2}, headers=internal)
    assert rel.json()["stock"] == 5


def test_health_ready_metrics(client):
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200
    assert "http_requests_total" in client.get("/metrics").text
