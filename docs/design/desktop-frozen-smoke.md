# Frozen desktop smoke and budgets

Status: design for [chirp#1108](https://github.com/lbliii/chirp/issues/1108).
Not implemented. Not already fixed: `.github/workflows/` has no desktop
job, and the prototype README still says no `.app` is produced in CI.

Related measurements: [chirp#1048](https://github.com/lbliii/chirp/issues/1048),
[chirp#1046](https://github.com/lbliii/chirp/issues/1046). Signing and
notarization stay out of this issue.

## What to prove

A frozen fixture app, built with `chirp desktop build`, serves a page
that uses a Kida template, htmx, a form, and one SSE response. The
process is frozen, the free-threaded build reports the GIL disabled, and
the run opens no non-loopback socket.

Two tiers, because a hosted GitHub macOS runner may not have a GUI
session:

| Tier | Where | What |
| --- | --- | --- |
| `service` | any macOS arm64 runner, and Linux 3.14t as a stand-in for the freeze | Launch the frozen executable in the `--service` / windowless mode from [desktop-attach-or-start.md](desktop-attach-or-start.md). Fetch a page with the launch-ticket cookie. Read one SSE event. Shut down and assert the pid and port are gone. |
| `window` | a runner with a GUI session, or a manual release check if the hosted runner has none | The existing `--smoke-test` / `verify(window)` path. Do not block the `service` tier on this. |

The fixture does not call Ollama. The current manual smokes
(`prototypes/chirp_desktop/checks/ollama_window.py` and the CSV inspector)
stay manual.

Assertions for `service`:

- `sys.frozen` is true
- on 3.14t, `sys._is_gil_enabled()` is false
- the page contains a known rendered string from the Kida template
- one SSE event arrives
- a connection attempt to a non-loopback address fails or is absent
  (the app is not given a network, or the test watches the process)
- after shutdown, no child and no listening port

Run the job on pull requests that touch `prototypes/chirp_desktop`, the
Kida loader or bytecode cache, Pounce's server startup, or packaging.
Also nightly, and on release tags before the signing workflow.

## Budgets

Measure before enforcing. Each run writes `desktop-smoke.json`:

```json
{
  "schema": "chirp.desktop-smoke/1",
  "app_bytes": 0,
  "zip_bytes": 0,
  "cold_launch_s": 0.0,
  "warm_launch_s": 0.0,
  "idle_rss_bytes": 0,
  "rendered_rss_bytes": 0,
  "phases": {
    "import_s": 0.0,
    "listen_s": 0.0,
    "first_byte_s": 0.0
  }
}
```

Phases are optional until each layer has a hook. Do not block the first
job on a perfect phase split. [chirp#1048](https://github.com/lbliii/chirp/issues/1048)
is the schema to align with if it lands first; keep
`chirp.desktop-smoke/1` as a thin document that can point at that schema
rather than inventing a second set of names for the same numbers.

After three consecutive `service` runs, commit budgets at the baseline
plus a margin (start at 15% for size and 25% for time, and record the
three runs in the commit message). A later run that exceeds a budget
fails. Changing a budget is its own commit. The failure names the field
that regressed (`app_bytes`, `cold_launch_s`, …), not "smoke failed".

## Local run

Document one command, `chirp desktop smoke` or the workflow's script
path, that builds the fixture and runs the `service` tier on the
developer's machine. Budgets are the committed file. The GUI tier is
described as manual when no window server is available.

## Why one job

A Kida loader regression, a Pounce startup regression, and a missing
vendored asset ([desktop-local-assets.md](desktop-local-assets.md)) all
show up as this job failing. Unit tests in the three repos stay. This
job is the one that boots the combination the desktop app actually ships.

## Not in this issue

Signing, notarization, and publishing. The smoke runs before that
workflow. Peer credentials and multi-window policy are specified in
[desktop-attach-or-start.md](desktop-attach-or-start.md); the smoke uses
one service client and one page, which is enough to prove the freeze.
