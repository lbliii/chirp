# Dashboard

A live dashboard example that combines Chirp, Kida, and streaming UI patterns.
It renders a weather-style dashboard with live sensor data, cached fragments,
and server-driven updates. Chirp loads managed htmx 4.0.2 and opens one SSE
connection. Each sensor reading replaces its card and the summary bar by ID.

## Run

```bash
PYTHONPATH=src python examples/standalone/dashboard/app.py
```

## Test

```bash
pytest examples/standalone/dashboard/
```
