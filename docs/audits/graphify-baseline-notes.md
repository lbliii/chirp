# Reading this baseline

Read with `docs/audits/graphify-baseline.md`. The embedded revision is the `src/chirp` tree this report scanned; this branch does not change that package.

- `chirp.app` is the coupling hub (fan-out 25, fan-in 15, 214 imports out). Next: stop new app imports of server, pages, and middleware private names; route them through the public surface the internal-import ratchet already freezes.
- Heaviest edge is `chirp.server` → `chirp.templating` (67). Next: keep server on templating's public render types.
- One component cycle ties 21 core components together, and one module cycle contains 131 modules under `chirp.app`. Next: break `chirp.app` ↔ `chirp.server` (28 and 17 imports) before touching the small codec cycles.
- Worst internal-reach files are `src/chirp/realtime/sse.py` (13), `src/chirp/server/sender.py` (9), and `src/chirp/server/handler.py` (8). Next: give those private targets a public name in the owning subpackage and delete the baseline rows.
- The import ratchet freezes 93 path/symbol sites. This scan counts 98 cross-component private imports, including private modules the ratchet's symbol rule does not list the same way. Next: burn `sse.py` down first; do not treat either number as a target to grow.
