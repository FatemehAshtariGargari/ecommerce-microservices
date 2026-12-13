# E-commerce microservices

A microservice-based online shop: five independent services, each with its own database, talking over REST and
RabbitMQ, containerised with Docker, deployable to Kubernetes, with CI/CD (GitHub Actions) and monitoring
(Prometheus / Grafana / Alertmanager).

![architecture](docs/images/architecture.png)

| Service | Port | Database | Responsibility |
|---|---|---|---|
| user-service | 8001 | PostgreSQL `user_db` | register / login (JWT, bcrypt), profile management |
| product-service | 8002 | MongoDB `products` | catalog CRUD, search, atomic stock reservation |
| order-service | 8003 | PostgreSQL `order_db` | order lifecycle, calls product + payment, publishes events (transactional outbox) |
| payment-service | 8004 | PostgreSQL `payment_db` | simulated gateway: success / decline / errors / fault injection (internal only) |
| notification-service | 8005 | MongoDB `notifications` | consumes order events from RabbitMQ, sends e-mail / SMS |

Stack: Python 3.11, FastAPI (automatic OpenAPI/Swagger), SQLAlchemy, PyMongo, httpx, pika, prometheus-client.

## Run everything locally (Docker Compose)

```bash
docker compose up --build -d
python scripts/e2e_smoke.py                         # end-to-end scenario (needs only Python 3)
PAYMENT_URL=http://localhost:8004 python scripts/e2e_smoke.py   # ... including fault injection
```

| URL | What |
|---|---|
| http://localhost:8080 | API gateway (nginx). Swagger UIs: `/api/users/docs`, `/api/products/docs`, `/api/orders/docs`, `/api/notifications/docs` |
| http://localhost:8025 | Mailpit - the e-mails sent to customers and the Alertmanager alerts |
| http://localhost:15672 | RabbitMQ management (guest / guest) |
| http://localhost:9090 / :9093 | Prometheus / Alertmanager |
| http://localhost:3000 | Grafana (admin / admin) - dashboard "Shop microservices overview" |

Bootstrap administrator (needed to create products): `admin@example.com` / `Admin-pass-123` (see `.env.example`).

Optional settings (put them in a `.env` file next to `docker-compose.yml`, see `.env.example`):

* `GATEWAY_PORT=8088` - publish the gateway on another port when 8080 is already taken
  (then use `BASE_URL=http://localhost:8088` for the scripts).
* `REGISTRY=docker.arvancloud.ir/` - pull every image (and the Python base image of the services) through a
  Docker Hub mirror when Docker Hub is not reachable.

### Try it by hand

```bash
BASE=http://localhost:8080
TOKEN=$(curl -s $BASE/api/auth/login -H 'Content-Type: application/json' \
        -d '{"email":"admin@example.com","password":"Admin-pass-123"}' | python -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
curl -s $BASE/api/products -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
     -d '{"sku":"KB-1","name":"Keyboard","price":49.9,"stock":10}'
```

Test cards for the payment simulator: `...0000` declined, `...1111` insufficient funds, `...2222` expired,
`...9999` gateway error (HTTP 503, retried), anything else succeeds.

### Without Docker

`python scripts/run_local.py` starts the five services natively with SQLite / an in-memory MongoDB fake and **no
RabbitMQ** (so no notifications). Handy for development; `SKIP_NOTIFICATIONS=1 python scripts/e2e_smoke.py` runs the
scenario against it.

## Fault tolerance

* `order-service/app/resilience.py` - retry with exponential backoff + jitter, and a circuit breaker
  (closed / open / half-open), both unit-tested with an injected clock.
* Payment calls are idempotent (`Idempotency-Key = <order>:<attempt>`), so they can be retried safely. Stock reservation is
  **not** idempotent, so it is only retried when the connection was refused (request provably not delivered).
* If the payment service is down the order is accepted as `PAYMENT_PENDING` (HTTP 202) and can be paid later with
  `POST /api/orders/{id}/pay`.
* Events go through a transactional outbox: they are never lost when RabbitMQ is down. The notification consumer is
  idempotent and dead-letters poison / undeliverable messages.
* Demo: `python scripts/chaos_demo.py` (breaks the payment gateway, shows retries, fail-fast and recovery).

## Kubernetes

```bash
minikube start --memory 6144 && minikube addons enable ingress && minikube addons enable metrics-server
./scripts/k8s-deploy.sh            # builds the images, applies k8s/ (kustomize), waits for the rollouts
echo "$(minikube ip) shop.local grafana.shop.local prometheus.shop.local mail.shop.local" | sudo tee -a /etc/hosts
curl http://shop.local/api/products
```

With Docker Desktop's built-in Kubernetes instead of minikube, install the two add-ons yourself:

```bash
kubectl apply -f https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.8.2/deploy/static/provider/cloud/deploy.yaml
# metrics-server (needed by the HPAs). Docker Desktop's kubelet uses a self-signed certificate, so the
# deployment needs the extra argument --kubelet-insecure-tls (acceptable for a local cluster only).
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.6.4/components.yaml
./scripts/k8s-deploy.sh
HOST_HEADER=shop.local BASE_URL=http://127.0.0.1 python scripts/e2e_smoke.py      # through the ingress
powershell -File scripts/demo_kubernetes.ps1 -Python python                       # the recorded demo (docs/demo)
```

The manifests contain Deployments with
probes / resource limits / non-root read-only containers, Services, HPAs, PodDisruptionBudgets, a NetworkPolicy that
isolates the payment service, StatefulSets for PostgreSQL / MongoDB / RabbitMQ, an Ingress, and Prometheus (pod
discovery) + Alertmanager + Grafana.

## Tests

```bash
cd <service> && pip install -r requirements-dev.txt && python -m pytest -q       # 91 tests in total
python load-tests/load_test.py --vus 20 --duration 60                              # no extra tools
k6 run load-tests/k6-load-test.js                                                  # with k6
docker run --rm -i -e BASE_URL=http://host.docker.internal:8080 grafana/k6 run - < load-tests/k6-load-test.js   # k6 without installing it
```

Recorded results: `load-tests/RESULTS.md`, screenshots of the monitoring stack in `docs/screenshots/`, the
Kubernetes demo video in `docs/demo/`.

## CI/CD

`.github/workflows/ci.yml`: per-service tests -> config validation (compose, promtool, amtool, kubeconform) ->
end-to-end run with docker compose -> end-to-end run on a kind cluster -> push images to GHCR -> deploy to the
cluster in the `KUBE_CONFIG` secret (skipped if the secret is absent).

## Repository layout

```
user-service/ product-service/ order-service/ payment-service/ notification-service/   app/ + tests/ + Dockerfile
gateway/        nginx gateway for docker compose           k8s/         Kubernetes manifests (kustomize)
monitoring/     Prometheus, Alertmanager, Grafana           load-tests/  k6 + dependency-free load generator
docs/openapi/   OpenAPI contract of every service           docs/images/ diagrams
scripts/        e2e_smoke, chaos_demo, run_local, export_openapi, make_diagrams, k8s-deploy
```

## Known limitations / future work

Reserved stock is not released automatically for abandoned `PAYMENT_FAILED` orders (needs an expiry job); a failed
compensation (stock release) is only logged; refunds are out of scope; JWT uses a shared HS256 secret (RS256 + JWKS
would be better); a single PostgreSQL / MongoDB instance hosts the per-service databases (separate instances in
production).
