# Islands + htmx Fragment Swap

Chirp loads htmx with `AppConfig(htmx=True)`. The widget fragment contains a
counter island with a JavaScript adapter that attaches a click handler when
the island mounts and removes it when the island unmounts.

## Run

```bash
PYTHONPATH=src python examples/standalone/islands_swap/app.py
```

Click **Load widget**, then **Click to increment**. **Reload (unmount + remount)**
replaces the counter with a fresh instance starting at zero. The runtime
dispatches `chirp:island:unmount` for the old element before the swap and
`chirp:island:mount` for the new element after the swap. The events are
available on `document` for inspection.
