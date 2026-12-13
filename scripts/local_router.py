#!/usr/bin/env python3
"""Tiny path-based reverse proxy (stand-in for the gateway/ingress when services are reached via port-forward).

    python scripts/local_router.py          # listens on :8080

Routes (same table as gateway/nginx.conf and k8s/30-ingress.yaml):
    /api/auth, /api/users -> :8001   /api/products -> :8002   /api/orders -> :8003   /api/notifications -> :8005
Standard library only.
"""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROUTES = [
    ("/api/auth", 8001),
    ("/api/users", 8001),
    ("/api/products", 8002),
    ("/api/orders", 8003),
    ("/api/notifications", 8005),
]
HOP_BY_HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "proxy-authorization"}


class Router(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _proxy(self):
        port = next((p for prefix, p in ROUTES if self.path.startswith(prefix)), None)
        if port is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP | {"host"}}
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            conn.request(self.command, self.path, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if k.lower() not in HOP_BY_HOP | {"content-length"}:
                    self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            self.send_response(502)
            self.send_header("Content-Length", "0")
            self.end_headers()
        finally:
            conn.close()

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _proxy

    def log_message(self, fmt, *args):  # keep CI output quiet
        pass


if __name__ == "__main__":
    print("router listening on http://0.0.0.0:8080")
    ThreadingHTTPServer(("0.0.0.0", 8080), Router).serve_forever()
