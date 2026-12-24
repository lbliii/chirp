"""Suspense Dashboard — instant shell, deferred data.

Demonstrates Chirp's Suspense return type: the page shell renders instantly
with skeleton placeholders, then each card fills in as its data arrives.
Chirp provisions htmx 4.0.2.

Run:
    python app.py
"""

import asyncio
import random
from pathlib import Path

from kida.template import Markup

from chirp.app import App
from chirp.config import AppConfig
from chirp.templating.integration import create_environment
from chirp.templating.returns import Suspense

TEMPLATES_DIR = Path(__file__).parent / "templates"

config = AppConfig(template_dir=TEMPLATES_DIR, worker_mode="async", htmx=True)
env = create_environment(config, {}, {})
app = App(config=config, kida_env=env)

# Imports in a Suspense template make its dependencies opaque. Render this
# constant macro once so each card can still stream as its own data arrives.
ORDERS_PENDING = Markup(
    env.from_string(
        '{% from "chirp/status.html" import pending_region %}'
        '{{ pending_region("Loading recent orders") }}'
    ).render()
)


# ---------------------------------------------------------------------------
# Simulated slow data sources
# ---------------------------------------------------------------------------


async def load_revenue() -> dict:
    """Simulate a slow database query for revenue stats."""
    await asyncio.sleep(random.uniform(0.3, 0.8))
    return {
        "total": f"${random.randint(80, 120)},{random.randint(100, 999)}",
        "change": round(random.uniform(-5, 15), 1),
        "period": "last 30 days",
    }


async def load_orders() -> list[dict]:
    """Simulate a slow API call for recent orders."""
    await asyncio.sleep(random.uniform(0.5, 1.0))
    names = ["Alice", "Bob", "Charlie", "Diana", "Eve"]
    return [
        {
            "id": 1000 + i,
            "customer": random.choice(names),
            "amount": f"${random.randint(20, 500)}",
            "status": random.choice(["shipped", "processing", "delivered"]),
        }
        for i in range(5)
    ]


async def load_visitors() -> dict:
    """Simulate an analytics service call."""
    await asyncio.sleep(random.uniform(0.2, 0.6))
    return {
        "current": random.randint(80, 350),
        "peak_today": random.randint(400, 800),
        "source": random.choice(["organic", "referral", "direct"]),
    }


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.route("/")
def dashboard():
    """Shell renders instantly, data blocks fill in as they resolve."""
    return Suspense(
        "dashboard.html",
        title="Sales Dashboard",
        orders_pending=ORDERS_PENDING,
        revenue=load_revenue(),
        orders=load_orders(),
        visitors=load_visitors(),
    )


if __name__ == "__main__":
    app.run()
