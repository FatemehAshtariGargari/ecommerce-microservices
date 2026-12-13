#!/usr/bin/env python3
"""Renders docs/openapi/*.openapi.json into one printable HTML API reference (docs/api-documentation.html).

    python scripts/export_openapi.py      # refresh the contracts first
    python scripts/export_api_docs.py
    chrome --headless --print-to-pdf=docs/api-documentation.pdf docs/api-documentation.html

Standard library only.
"""
import html
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ORDER = ["user", "product", "order", "payment", "notification"]
ACCESS_NOTES = {
    "payment": "Internal service: not routed through the gateway / ingress. Callers must send X-Internal-Token "
               "(or an administrator JWT).",
}

CSS = """
body { font-family: Segoe UI, Arial, sans-serif; font-size: 10.5pt; color: #1f2933; margin: 28px; }
h1 { color: #1f3864; border-bottom: 3px solid #2f5496; padding-bottom: 6px; }
h2 { color: #2f5496; margin-top: 34px; border-bottom: 1px solid #b0bec5; padding-bottom: 4px; page-break-before: always; }
h2.first { page-break-before: auto; }
h3 { color: #37474f; margin: 18px 0 6px; }
table { border-collapse: collapse; width: 100%; margin: 6px 0 14px; }
th, td { border: 1px solid #cfd8dc; padding: 4px 7px; vertical-align: top; text-align: left; }
th { background: #e3eaf5; }
tr:nth-child(even) td { background: #f7f9fc; }
code { font-family: Consolas, monospace; font-size: 9.5pt; }
.m { font-weight: bold; font-family: Consolas, monospace; }
.GET { color: #1565c0; } .POST { color: #2e7d32; } .PUT { color: #ef6c00; } .DELETE { color: #c62828; }
.note { background: #fff8e1; border-left: 4px solid #f9a825; padding: 6px 10px; }
.small { color: #607d8b; font-size: 9pt; }
"""


def esc(value):
    return html.escape(str(value))


def type_of(schema):
    if not schema:
        return ""
    if "$ref" in schema:
        return schema["$ref"].split("/")[-1]
    if "anyOf" in schema:
        return " | ".join(type_of(s) for s in schema["anyOf"])
    if schema.get("type") == "array":
        return "array of " + type_of(schema.get("items", {}))
    return schema.get("type", "object")


def constraints(schema):
    keys = ["minLength", "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "pattern",
            "default", "format", "minItems", "maxItems"]
    out = []
    for source in [schema] + schema.get("anyOf", []):
        for k in keys:
            if k in source and k + "=" not in " ".join(out):
                out.append("%s=%s" % (k, source[k]))
    return ", ".join(out)


def endpoint_rows(spec):
    rows = []
    for path, methods in spec["paths"].items():
        for method, op in methods.items():
            auth = "JWT" if op.get("security") else ""
            params = ", ".join(
                "%s (%s%s)" % (p["name"], p["in"], ", required" if p.get("required") else "")
                for p in op.get("parameters", [])
            )
            body = ""
            rb = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
            if rb:
                body = type_of(rb)
            short = {"Successful Response": "", "Validation Error": "invalid input"}
            responses = ", ".join(
                ("%s %s" % (code, short.get(r.get("description", ""), r.get("description", "")))).strip()
                for code, r in sorted(op.get("responses", {}).items())
            )
            rows.append(
                "<tr><td class='m %s'>%s</td><td><code>%s</code></td><td>%s</td><td>%s</td><td>%s</td>"
                "<td><code>%s</code></td><td>%s</td></tr>"
                % (method.upper(), method.upper(), esc(path), esc(op.get("summary", "")), esc(auth), esc(params),
                   esc(body), esc(responses))
            )
    return "\n".join(rows)


def schema_tables(spec):
    out = []
    for name, schema in spec.get("components", {}).get("schemas", {}).items():
        if name in ("HTTPValidationError", "ValidationError"):
            continue
        required = set(schema.get("required", []))
        rows = "".join(
            "<tr><td><code>%s</code></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
            % (esc(prop), esc(type_of(ps)), "yes" if prop in required else "", esc(constraints(ps)),
               esc(ps.get("description", "")))
            for prop, ps in schema.get("properties", {}).items()
        )
        out.append("<h3>%s</h3><table><tr><th>Field</th><th>Type</th><th>Required</th><th>Constraints</th>"
                   "<th>Description</th></tr>%s</table>" % (esc(name), rows))
    return "\n".join(out)


def main():
    parts = ["<!doctype html><html><head><meta charset='utf-8'><title>API documentation</title>",
             "<style>%s</style></head><body>" % CSS,
             "<h1>E-commerce microservices - API documentation</h1>",
             "<p>Generated from the OpenAPI 3.1 contracts in <code>docs/openapi/</code> (produced by FastAPI from the "
             "code). Public paths are served through the API gateway / ingress under <code>/api/...</code>; "
             "interactive Swagger UIs are available at <code>/api/&lt;service&gt;/docs</code>. Authentication: "
             "<code>Authorization: Bearer &lt;JWT&gt;</code> obtained from <code>POST /api/auth/login</code>.</p>",
             "<p class='small'>Every service also exposes GET /health (liveness), GET /ready (readiness) and "
             "GET /metrics (Prometheus).</p>",
             "<h3>Error conventions (all services)</h3>"
             "<p>The tables below list the responses declared in each OpenAPI contract. In addition, every service "
             "uses the following status codes consistently; the body is always <code>{\"detail\": ...}</code>.</p>"
             "<table><tr><th>Status</th><th>Meaning</th><th>Typical endpoints</th></tr>"
             "<tr><td>400</td><td>Request understood but rejected (e.g. wrong current password)</td>"
             "<td>PUT /api/users/me/password</td></tr>"
             "<tr><td>401</td><td>Missing, malformed or expired JWT; wrong login</td><td>every JWT-protected path, "
             "POST /api/auth/login</td></tr>"
             "<tr><td>403</td><td>Authenticated but not allowed (administrator role or internal token required)</td>"
             "<td>product write paths, /api/users/{id}, order status, all payment paths, reserve/release</td></tr>"
             "<tr><td>404</td><td>Unknown resource, or a resource owned by another user (ids cannot be probed)</td>"
             "<td>/{id} paths</td></tr>"
             "<tr><td>409</td><td>Conflict with the current state: duplicate e-mail or SKU, insufficient stock, "
             "order not in a state that allows the action</td><td>register, create product, place / pay / cancel order"
             "</td></tr>"
             "<tr><td>422</td><td>Input validation failed (FastAPI / Pydantic)</td><td>all paths with input</td></tr>"
             "<tr><td>202</td><td>Order stored but the payment service is unavailable (status PAYMENT_PENDING)</td>"
             "<td>POST /api/orders, POST /api/orders/{id}/pay</td></tr>"
             "<tr><td>503</td><td>A dependency is unavailable (database, product service, payment gateway); "
             "Retry-After header is set</td><td>/ready, POST /api/orders, POST /api/payments</td></tr></table>"]
    for key in ORDER:
        with open(os.path.join(ROOT, "docs", "openapi", key + ".openapi.json"), encoding="utf-8") as fh:
            spec = json.load(fh)
        info = spec["info"]
        parts.append("<h2 class='%s'>%s <span class='small'>v%s</span></h2><p>%s</p>"
                     % ("first" if key == ORDER[0] else "", esc(info["title"]), esc(info["version"]),
                        esc(info.get("description", ""))))
        if key in ACCESS_NOTES:
            parts.append("<p class='note'>%s</p>" % esc(ACCESS_NOTES[key]))
        parts.append("<h3>Endpoints</h3><table><tr><th>Method</th><th>Path</th><th>Summary</th><th>Auth</th>"
                     "<th>Parameters</th><th>Body</th><th>Responses</th></tr>%s</table>" % endpoint_rows(spec))
        parts.append("<h3>Schemas</h3>" + schema_tables(spec))
    parts.append("</body></html>")
    out = os.path.join(ROOT, "docs", "api-documentation.html")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(parts))
    print("written", os.path.relpath(out, ROOT))


if __name__ == "__main__":
    main()
