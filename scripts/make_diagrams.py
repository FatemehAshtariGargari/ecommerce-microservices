#!/usr/bin/env python3
"""Draws the architecture / sequence / state diagrams used in docs and in the report.

    pip install matplotlib
    python scripts/make_diagrams.py        -> docs/images/*.png
"""
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs", "images")
os.makedirs(OUT, exist_ok=True)

C = {
    "client": "#e8eaf6", "gateway": "#ffe0b2", "service": "#c8e6c9", "sql": "#bbdefb",
    "mongo": "#d7ccc8", "mq": "#ffcdd2", "obs": "#e1bee7", "mail": "#fff9c4",
}


def box(ax, x, y, w, h, text, color, fs=10, bold=False, style="round,pad=0.02,rounding_size=0.12"):
    ax.add_patch(FancyBboxPatch((x - w / 2, y - h / 2), w, h, boxstyle=style, fc=color, ec="#37474f", lw=1.3))
    ax.text(x, y, text, ha="center", va="center", fontsize=fs, fontweight="bold" if bold else "normal", linespacing=1.3)


def arrow(ax, p1, p2, label="", color="#263238", style="-|>", ls="-", rad=0.0, lx=0.0, ly=0.0, fs=8.5, both=False):
    a = FancyArrowPatch(p1, p2, arrowstyle="<|-|>" if both else style, mutation_scale=14, lw=1.4, color=color,
                        linestyle=ls, connectionstyle="arc3,rad=%s" % rad)
    ax.add_patch(a)
    if label:
        ax.text((p1[0] + p2[0]) / 2 + lx, (p1[1] + p2[1]) / 2 + ly, label, ha="center", va="center", fontsize=fs,
                color=color, bbox=dict(fc="white", ec="none", pad=1.2, alpha=0.9))


def canvas(w, h, title):
    fig, ax = plt.subplots(figsize=(w, h))
    ax.set_xlim(0, w)
    ax.set_ylim(0, h)
    ax.axis("off")
    ax.set_title(title, fontsize=14, fontweight="bold", pad=10)
    return fig, ax


def architecture():
    fig, ax = canvas(17.5, 10.4, "E-commerce microservice architecture")
    box(ax, 8.7, 9.6, 3.2, 0.7, "Clients (browser / mobile / k6)", C["client"], 10)
    box(ax, 8.7, 8.3, 11.5, 0.9, "API gateway  -  nginx (docker compose)  /  Ingress controller (Kubernetes)\n"
                                 "path routing, rate limit on login, payment service NOT exposed", C["gateway"], 9.5, True)
    arrow(ax, (8.7, 9.25), (8.7, 8.77), "HTTPS + JWT")

    ys = 6.0
    svc = [(2.3, "User Service\n:8001", "user_db\nPostgreSQL", C["sql"]),
           (5.8, "Product Service\n:8002", "products\nMongoDB", C["mongo"]),
           (9.3, "Order Service\n:8003", "order_db\nPostgreSQL\n+ outbox", C["sql"]),
           (12.8, "Payment Service\n:8004", "payment_db\nPostgreSQL", C["sql"])]
    for x, name, db, color in svc:
        box(ax, x, ys, 2.7, 1.1, name, C["service"], 10.5, True)
    # databases (own database per service)
    db_pos = {2.3: 2.3, 5.8: 5.8, 9.3: 8.2, 12.8: 12.8}
    for x, _, db, color in svc:
        dx = db_pos[x]
        box(ax, dx, 4.15, 1.9, 1.0, db, color, 9)
        arrow(ax, (dx, 5.45), (dx, 4.65), both=True)
    for x in (2.3, 5.8, 9.3):
        arrow(ax, (x, 7.85), (x, 6.55), "REST" if x == 2.3 else "", lx=0.35)
    arrow(ax, (12.8, 7.85), (12.8, 6.55), "", ls=":", color="#b71c1c")
    ax.text(13.45, 7.15, "internal only", fontsize=8, color="#b71c1c")

    # synchronous calls
    arrow(ax, (7.95, 6.1), (7.15, 6.1), "", color="#1b5e20")
    arrow(ax, (10.65, 6.1), (11.45, 6.1), "", color="#1b5e20")
    ax.text(7.55, 6.55, "reserve /\nrelease\nstock", fontsize=8, ha="center", color="#1b5e20")
    ax.text(11.05, 6.55, "charge\n(retry +\ncircuit\nbreaker)", fontsize=8, ha="center", color="#1b5e20")

    # messaging
    box(ax, 10.7, 2.25, 3.4, 1.0, "RabbitMQ\nexchange 'orders' (topic)\nqueue notifications + DLQ", C["mq"], 9, True)
    arrow(ax, (9.9, 5.4), (10.2, 2.8), "order.* events\n(outbox relay)", color="#b71c1c", lx=-1.0, ly=0.25)
    box(ax, 14.9, 2.25, 2.7, 1.0, "Notification Service\n:8005", C["service"], 10.5, True)
    arrow(ax, (12.4, 2.25), (13.55, 2.25), "consume", color="#b71c1c", ly=0.35)
    box(ax, 14.9, 0.7, 2.2, 0.8, "Mailpit / SMTP\n(e-mail, SMS stub)", C["mail"], 9)
    arrow(ax, (14.9, 1.75), (14.9, 1.1), "")
    box(ax, 16.6, 4.15, 1.7, 1.0, "notifications\nMongoDB", C["mongo"], 8.5)
    arrow(ax, (15.7, 2.75), (16.4, 3.65), "")

    # observability
    box(ax, 2.6, 2.25, 2.6, 0.9, "Prometheus\nscrapes /metrics", C["obs"], 9.5, True)
    box(ax, 2.6, 0.7, 2.6, 0.7, "Grafana dashboards", C["obs"], 9.5)
    box(ax, 6.0, 0.7, 2.6, 0.7, "Alertmanager\n(e-mail alerts)", C["obs"], 9)
    arrow(ax, (2.6, 1.8), (2.6, 1.07), "")
    arrow(ax, (3.9, 2.0), (5.5, 1.05), "alerts", lx=0.3, ly=0.1)
    arrow(ax, (2.0, 2.7), (2.1, 3.65), "", color="#6a1b9a", ls=":")
    ax.text(0.45, 3.2, "scrape every\nservice", fontsize=8, color="#6a1b9a")
    arrow(ax, (4.0, 2.7), (5.3, 5.4), "", color="#6a1b9a", ls=":")

    ax.text(0.3, 0.1, "Solid green = synchronous REST   |   red = asynchronous messaging   |   purple dotted = monitoring",
            fontsize=8.5, color="#37474f")
    fig.savefig(os.path.join(OUT, "architecture.png"), dpi=160, bbox_inches="tight")
    plt.close(fig)


def sequence():
    fig, ax = canvas(15, 9.2, "Place an order: reserve stock, charge, publish event")
    actors = [(1.5, "Client"), (3.9, "Gateway"), (6.3, "Order\nService"), (8.7, "Product\nService"),
              (11.1, "Payment\nService"), (13.5, "RabbitMQ /\nNotification")]
    for x, name in actors:
        box(ax, x, 8.3, 1.9, 0.8, name, C["service"], 9.5, True)
        ax.plot([x, x], [7.85, 0.3], color="#90a4ae", lw=1, ls="--")
    steps = [
        (1.5, 3.9, 7.5, "POST /api/orders (JWT, items, card)", "-"),
        (3.9, 6.3, 6.9, "forward", "-"),
        (6.3, 8.7, 6.3, "POST /products/{id}/reserve  (atomic stock decrement)", "-"),
        (8.7, 6.3, 5.7, "200 {price, name}   |  409 insufficient stock", "--"),
        (6.3, 6.3, 5.1, "INSERT order PENDING + history (price from catalog)", "self"),
        (6.3, 11.1, 4.2, "POST /payments  Idempotency-Key = order:attempt  [retry x3 + circuit breaker]", "-"),
        (11.1, 6.3, 3.6, "SUCCEEDED | FAILED     (503 -> retried; breaker open -> PAYMENT_PENDING)", "--"),
        (6.3, 6.3, 2.9, "UPDATE status PAID + INSERT outbox row (same DB transaction)", "self"),
        (6.3, 1.5, 2.1, "201 order PAID   (202 PAYMENT_PENDING when payment is down)", "--"),
        (6.3, 13.5, 1.5, "outbox relay publishes  order.placed  (async, at-least-once)", "-"),
        (13.5, 13.5, 0.9, "consumer: idempotent insert -> send e-mail / SMS", "self"),
    ]
    for x1, x2, y, label, kind in steps:
        if kind == "self":
            ax.add_patch(FancyArrowPatch((x1, y), (x1, y - 0.35), arrowstyle="-|>", mutation_scale=12, lw=1.3,
                                         connectionstyle="arc3,rad=-1.8", color="#263238"))
            if x1 < 12:
                ax.text(x1 + 0.45, y - 0.2, label, fontsize=8.5, va="center", ha="left")
            else:
                ax.text(x1 - 0.45, y - 0.2, label, fontsize=8.5, va="center", ha="right")
        else:
            arrow(ax, (x1, y), (x2, y), ls="--" if kind == "--" else "-", color="#263238")
            ax.text((x1 + x2) / 2, y + 0.2, label, ha="center", fontsize=8.5)
    fig.savefig(os.path.join(OUT, "order-sequence.png"), dpi=160, bbox_inches="tight")
    plt.close(fig)


def breaker():
    fig, ax = canvas(11, 5.2, "Circuit breaker state machine (order service -> payment / product service)")
    box(ax, 2.0, 2.6, 2.4, 1.1, "CLOSED\nnormal calls", "#c8e6c9", 11, True)
    box(ax, 8.9, 2.6, 2.4, 1.1, "OPEN\nfail fast", "#ffcdd2", 11, True)
    box(ax, 5.45, 0.9, 2.6, 1.0, "HALF-OPEN\n1 trial call", "#fff9c4", 11, True)
    arrow(ax, (3.2, 3.0), (7.7, 3.0), "5 consecutive failures", ly=0.3)
    arrow(ax, (7.7, 2.2), (6.7, 1.45), "after 20 s", lx=0.6, ly=0.15, rad=0.0)
    arrow(ax, (4.2, 1.45), (2.9, 2.05), "trial succeeds", lx=-0.9, ly=-0.1)
    arrow(ax, (6.75, 0.75), (8.6, 2.0), "trial fails", lx=1.15, ly=-0.35, rad=0.25)
    ax.text(5.45, 4.5, "Only network errors, time-outs and HTTP 5xx count as failures.\n"
                       "Business answers (404, 409, 402-style declines) prove the service is alive.",
            ha="center", fontsize=9)
    fig.savefig(os.path.join(OUT, "circuit-breaker.png"), dpi=160, bbox_inches="tight")
    plt.close(fig)


def order_states():
    fig, ax = canvas(14, 5.6, "Order status lifecycle")
    pos = {"PENDING": (1.6, 3.0), "PAID": (5.2, 4.3), "PAYMENT_FAILED": (5.2, 1.7), "PAYMENT_PENDING": (8.7, 1.7),
           "SHIPPED": (8.7, 4.3), "DELIVERED": (12.2, 4.3), "CANCELLED": (12.2, 1.7)}
    col = {"PAID": "#c8e6c9", "SHIPPED": "#c8e6c9", "DELIVERED": "#a5d6a7", "CANCELLED": "#ffcdd2",
           "PAYMENT_FAILED": "#ffe0b2", "PAYMENT_PENDING": "#fff9c4", "PENDING": "#e3f2fd"}
    for name, (x, y) in pos.items():
        box(ax, x, y, 2.5, 0.8, name, col[name], 9.5, True)
    arrow(ax, (2.85, 3.3), (3.95, 4.1), "payment ok")
    arrow(ax, (2.85, 2.7), (3.95, 1.9), "card declined")
    arrow(ax, (1.6, 2.6), (7.9, 1.3), "payment service down", rad=0.3, lx=-0.6, ly=-1.25, ls="--", color="#8d6e63")
    arrow(ax, (6.45, 4.3), (7.45, 4.3), "admin")
    arrow(ax, (9.95, 4.3), (10.95, 4.3), "admin")
    arrow(ax, (7.45, 1.85), (6.45, 1.85), "retry: declined", ly=0.28)
    arrow(ax, (5.2, 2.15), (5.2, 3.85), "retry with\nnew card", color="#1b5e20")
    arrow(ax, (8.7, 2.15), (6.4, 4.0), "retry: paid", rad=-0.2, lx=0.8, ly=0.2, color="#1b5e20")
    arrow(ax, (5.9, 1.3), (11.7, 1.3), "cancel (only PENDING / PAYMENT_FAILED; stock released)", ly=-0.75, rad=0.3,
          color="#b71c1c", ls="--")
    fig.savefig(os.path.join(OUT, "order-states.png"), dpi=160, bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    architecture()
    sequence()
    breaker()
    order_states()
    print("diagrams written to", OUT)
