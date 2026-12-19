# Chirp Verify

Give Claude Code or Codex the Chirp contract checker before it finishes
editing an app. The shared skill describes typed responses, named blocks, and
where to inspect routing and fragment metadata. The Stop hook reuses the
installed Chirp CLI. Nothing is added to the Python package.

## Install from a checkout

Use macOS or Linux, Python 3.10+ for the hook, and the project's Python 3.14+
environment with bengal-chirp 0.15.2 or later on the agent process's PATH.
The hook does not install or sync dependencies.

- Claude Code: run `claude --plugin-dir /absolute/path/to/chirp/plugins/chirp-verify`,
  or add the checkout with `/plugin marketplace add /absolute/path/to/chirp`
  and run `/plugin install chirp-verify@chirp`.
- Codex: run `codex plugin marketplace add /absolute/path/to/chirp`,
  then `codex plugin add chirp-verify@chirp`. Review the hook in `/hooks`
  and follow client and organization trust prompts.

## Opt in and authorize the project

At the root of the app, add **.chirp-verify.json**:

```json
{"app": "app:app", "warnings_as_errors": false}
```

The app is a Python import path, not a command. Warnings are reported but not
failing by default; set `warnings_as_errors` to `true` to make them fail.

**Chirp check imports project code and may call an app factory.** The plugin
does not launch a server or make requests, but cannot guarantee that your
app's imports, factory, or plugins won't have side effects. Only opt in for a
checkout you trust, and select an offline development entrypoint that doesn't
need production credentials. Installing the hook or adding a repo file does
not authorize imports.

To enable the hook, launch the agent with the exact app root authorized from
your shell (or equivalent local client launch environment):

```sh
cd /path/to/your/app
export CHIRP_VERIFY_TRUST_ROOT="$(pwd -P)"
claude  # or: codex
```

Do not export this from an untrusted repo's activation script. An opt-in file
in a different checkout, including a nested Git checkout, is ignored. Unset
the variable and restart the agent to turn off automatic verification.

On Stop the hook runs `chirp check APP --coverage`, with a 20-second timeout.
If it fails, the agent gets one chance to fix it. A second failure is surfaced
without another automatic continuation. Coverage counters describe inspected
contracts, not execution or browser coverage.

## Run manually or in CI

```sh
python3 -I /absolute/path/to/chirp/plugins/chirp-verify/hooks/verify.py \
  --root "$PWD" --trust-project
```

This exits nonzero on failure. In CI, use it only in a job already authorized
to run the checked-out app code. For structured diagnostics and separate
inspection, use `chirp check APP --coverage --json` or
`chirp inspect APP --agent-context --json` with the same import precautions.
Validate real requests and UI behavior separately against test fixtures.

Format references: [Claude Code plugins](https://code.claude.com/docs/en/plugins/manifest-reference)
and [Codex hook trust and lifecycle](https://learn.chatgpt.com/docs/hooks).
