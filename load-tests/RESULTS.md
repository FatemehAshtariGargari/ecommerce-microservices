# Load test results

All runs on one Windows laptop (16 GB RAM) with Docker Desktop. Traffic mix: 70% catalog browse/search, 20% list own
orders, 10% place an order (stock reservation + payment + database writes). Latencies in milliseconds.

| File | Target | VUs | Requests | Throughput (req/s) | Errors | p95 browse | p95 order list | p95 place order |
|---|---|---|---|---|---|---|---|---|
| `results-docker-compose.json` | Docker Compose, gateway | 50 | 8176 | 107.7 | 0 | 249.5 | 1206.7 | 2290.7 |
| `results-k6-docker-compose.txt` | Docker Compose, gateway, **k6** | 20 | 3562 | 35.0 | 0 | 251.4 | - | 1060 |
| `results-docker-compose-2.json` | Docker Compose while the Kubernetes cluster was also running | 40 | 6293 | 59.3 | 0 | 571.4 | 2456.3 | 4402.2 |
| `results-kubernetes.json` | Kubernetes, ingress-nginx, 2 replicas (HPA still scaling) | 50 | 3749 | 49.5 | 61 orders | 3009.6 | 945.5 | 2628.4 |
| `results-kubernetes-scaled.json` | Kubernetes, ingress-nginx, after HPA scaled to 6 replicas | 50 | 4201 | 51.8 | 21 orders | 2457.4 | 654.6 | 2821.1 |
| `results-local-native.json` | services as native processes, SQLite + in-memory Mongo fake, no RabbitMQ | 20 | 3897 | 70.3 | 0 | 103.3 | 124.4 | 309.4 |

Notes

* The k6 run passed all its thresholds (`http_req_failed < 1%`, browse p95 < 300 ms, order p95 < 1500 ms) at 20 VUs.
  At 50 VUs the order p95 of the Compose run (2.3 s) is above the 1.5 s threshold.
* The Kubernetes runs are worse than Compose because ~25 pods, the databases, the ingress controller and the load
  generator share one Docker Desktop VM; they say nothing about a real multi-node cluster.
* The native run is only a functional baseline (no real databases, no broker).

Reproduce: `python load-tests/load_test.py --base http://localhost:8080 --vus 50 --duration 60 --ramp 15`
or `k6 run load-tests/k6-load-test.js`.
