---
name: verify-chirp-downstream
description: Verify Chirp from the downstream consumer persona - the public API and contract suites, and Furatena's ci-fast pytest suite run against this Chirp checkout.
---

# Verify Chirp - Downstream Consumer Persona

Downstream packages (Furatena pins `bengal-chirp[forms,sessions]>=0.15.3,<0.16`) import both top-level `chirp` names and submodule APIs such as `chirp.middleware.sessions`, `chirp.middleware.csrf`, `chirp.http.request`, `chirp.server.dev`, and `chirp.testing`.

## Deterministic check (pass/fail gate)

~~~sh
PYTHON_GIL=0 .venv/bin/python scripts/verify/persona_checks.py downstream --furatena /Users/lbeezr/Developer/furatena --run-id <run-id>
~~~

1. Chirp `tests/test_public_api_docs.py tests/test_lazy_imports.py tests/test_app_public_usage.py tests/contracts tests/test_response_return_types.py` pass. `import chirp` must leave `importlib.metadata` unloaded until `chirp.__version__` is read, and routes must accept `StreamingResponse` and `FileResponse`.
2. Creates a detached temporary worktree of Furatena `origin/main` (never touching the Furatena checkout), runs `uv sync --group dev`, then installs this Chirp checkout editable with `uv pip install --no-deps -e <chirp>`.
3. Confirms Furatena imports `chirp` from this checkout.
4. Runs Furatena's `ci-fast` pytest paths (read from Furatena's Makefile, 97 paths) with `-m "not browser"`. Result on b2508da1 against Furatena 73e164aa: 1181 passed in about 100 s.
5. Removes the temporary Furatena worktree.

Without `--furatena`, only step 1 runs and the report notes the skip.

Evidence: `.verify-artifacts/downstream/<run-id>/` (`report.md`, `chirp-contract-tests.txt`, `furatena-ci-fast-tests.txt`).

## Advisory critique rubric (report only, not a gate)

- **Upgrade clarity:** would a downstream maintainer learn about behavior changes from `CHANGELOG.md` and the stability labels in `docs/public-api.md`?
- **Submodule reliance:** does the change touch submodule APIs Furatena imports, which `docs/public-api.md` may classify as internal or provisional?
- **Contract diff:** does the PR's Contract diff check flag hypermedia contract changes?

See [../features/downstream.md](../features/downstream.md).
