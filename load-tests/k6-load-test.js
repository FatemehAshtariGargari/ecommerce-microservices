// k6 load test of the whole system through the API gateway.
//
//   k6 run load-tests/k6-load-test.js                                  (k6 installed locally)
//   docker run --rm -i -e BASE_URL=http://host.docker.internal:8080 grafana/k6 run - < load-tests/k6-load-test.js
//
// Traffic mix per iteration: 70% browse/search the catalog, 20% read own orders, 10% place an order.
import http from 'k6/http';
import { check, sleep } from 'k6';
import { Counter, Rate, Trend } from 'k6/metrics';

const BASE = __ENV.BASE_URL || 'http://localhost:8080';
const ADMIN = { email: __ENV.ADMIN_EMAIL || 'admin@example.com', password: __ENV.ADMIN_PASSWORD || 'Admin-pass-123' };
const USERS = parseInt(__ENV.USERS || '20');
const JSON_HEADERS = { 'Content-Type': 'application/json' };

const ordersPaid = new Counter('orders_paid');
const orderFailures = new Rate('order_failures');
const orderLatency = new Trend('order_latency', true);

export const options = {
  scenarios: {
    ramp: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: '30s', target: parseInt(__ENV.VUS || '50') },
        { duration: __ENV.HOLD || '1m', target: parseInt(__ENV.VUS || '50') },
        { duration: '15s', target: 0 },
      ],
      gracefulRampDown: '10s',
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'],                 // < 1% transport/5xx errors
    'http_req_duration{kind:browse}': ['p(95)<300'], // reads must stay fast
    'http_req_duration{kind:order}': ['p(95)<1500'], // an order = reserve + payment + DB writes
    order_failures: ['rate<0.01'],
  },
};

function login(email, password) {
  const r = http.post(`${BASE}/api/auth/login`, JSON.stringify({ email, password }), { headers: JSON_HEADERS });
  check(r, { 'login ok': (x) => x.status === 200 });
  return r.json('access_token');
}

export function setup() {
  const adminToken = login(ADMIN.email, ADMIN.password);
  const auth = { headers: { ...JSON_HEADERS, Authorization: `Bearer ${adminToken}` } };

  const run = Date.now();
  const products = [];
  for (let i = 0; i < 10; i++) {
    const r = http.post(`${BASE}/api/products`, JSON.stringify({
      sku: `LT-${run}-${i}`, name: `Load test item ${i}`, description: 'k6 generated',
      price: 5 + i, category: i % 2 ? 'books' : 'tools', stock: 1000000,
    }), auth);
    check(r, { 'product created': (x) => x.status === 201 });
    products.push(r.json('id'));
  }

  const tokens = [];
  for (let i = 0; i < USERS; i++) {
    const email = `lt-${run}-${i}@example.com`;
    http.post(`${BASE}/api/auth/register`, JSON.stringify({ email, password: 'S3cure-pass!', full_name: `Load User ${i}` }),
      { headers: JSON_HEADERS });
    tokens.push(login(email, 'S3cure-pass!'));
  }
  return { products, tokens };
}

export default function (data) {
  const token = data.tokens[__VU % data.tokens.length];
  const auth = { headers: { ...JSON_HEADERS, Authorization: `Bearer ${token}` } };
  const roll = Math.random();

  if (roll < 0.7) {
    const q = ['item', 'load', 'test'][Math.floor(Math.random() * 3)];
    const list = http.get(`${BASE}/api/products?q=${q}&size=10`, { tags: { kind: 'browse' } });
    check(list, { 'search 200': (r) => r.status === 200 });
    const id = data.products[Math.floor(Math.random() * data.products.length)];
    const one = http.get(`${BASE}/api/products/${id}`, { tags: { kind: 'browse' } });
    check(one, { 'product 200': (r) => r.status === 200 });
  } else if (roll < 0.9) {
    const r = http.get(`${BASE}/api/orders?size=5`, { ...auth, tags: { kind: 'browse' } });
    check(r, { 'orders 200': (x) => x.status === 200 });
  } else {
    const items = [{ product_id: data.products[Math.floor(Math.random() * data.products.length)], quantity: 1 }];
    const r = http.post(`${BASE}/api/orders`, JSON.stringify({
      items, card_number: '4242424242424242', shipping_address: '1 Load Test Street',
    }), { ...auth, tags: { kind: 'order' } });
    const ok = r.status === 201 && r.json('status') === 'PAID';
    check(r, { 'order paid': () => ok });
    orderFailures.add(!ok);
    orderLatency.add(r.timings.duration);
    if (ok) ordersPaid.add(1);
  }
  sleep(Math.random() * 0.5 + 0.1);
}
