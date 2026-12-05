# Islands + App Shell

Islands inside a persistent ChirpUI shell with managed htmx 4.0.2 navigation. Demonstrates:
- Islands in `#main` with sidebar navigation
- Ticker and counter cleanup when navigating away, with a fresh mount on return
- OOB updates for breadcrumbs, title, sidebar

## Run

```bash
pip install chirp[ui]
PYTHONPATH=src python examples/chirpui/islands_shell/app.py
```

Navigate between Home, Dashboard, and About. Open the console to see
`chirp:island:mount`, `chirp:island:unmount`, and `chirp:island:remount` events.

The layout declares one navigation domain and the main outlet so sidebar
clicks replace page content in the existing shell. The ticker adapter clears
its old interval on unmount. Returning to Overview mounts a fresh counter.

Run the HTTP and Chromium checks with:

```bash
uv run pytest examples/chirpui/islands_shell -q
```
