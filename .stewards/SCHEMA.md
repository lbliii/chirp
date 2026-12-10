# Steward Manifest Schema

`.stewards/manifest.toml` is the source of truth. Generated `AGENTS.md` maps stay
short: the root map is at most 40 lines (commands, gotchas, pointers) and each
nested map is at most 15 lines. `verify.py` enforces those line caps and the
active-chain byte budget (`max_active_bytes`, 24 KiB).

Each `[check.<id>]` registers an exact command and an existing proof location.
Optional `proof_contains` text prevents a check from being wired to an unrelated
file merely because the path exists. A machine invariant shows that command.
Manual invariants keep an evidence file and anchor. `verification = "none"`
records a claim with no command and no anchor.

Each `[[steward]]` owns one generated map. Guardrails hold the non-obvious
rules that do not fit a command. Nested maps render invariants, then as many
guardrails and ownership lines as fit in 15 lines. Edges stay in the manifest
for the verifier and are not copied into the map.

Validate with:

```bash
python .stewards/project.py --check
python .stewards/verify.py --coverage
```
