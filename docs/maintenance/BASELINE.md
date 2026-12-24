# Maintenance Baseline (60-Day GitHub Actions Snapshot)

Captured on **2026-12-24** from `lbliii/chirp` GitHub Actions history for runs created 2026-10-25 through 2026-12-24 (1653 runs; fetched by splitting the date range because the API caps listings at 1000). Use this for weekly flaky-test, CI-speed, and tech-debt maintenance.

## 1. CI workflow duration baseline (p50 / p90)

Durations are measured from `run_started_at` to `updated_at` for completed runs with conclusion `success` or `failure`.

| Workflow | File | Event | Runs sampled | Created window (UTC) | Success / Failure / Cancelled | Reruns (attempt > 1) | p50 | p90 |
|---|---|---|---:|---|---|---:|---:|---:|
| CI | `ci.yml` | pull_request | 159/182 | 2026-12-04 .. 2026-12-21 | 137 / 22 / 23 | 7 | 4.5m (269s) | 6.2m (369s) |
| CI | `ci.yml` | push | 95/111 | 2026-12-04 .. 2026-12-21 | 86 / 9 / 16 | 3 | 4.3m (261s) | 5.9m (355s) |
| Install smoke | `install-smoke.yml` | pull_request | 179/182 | 2026-12-04 .. 2026-12-21 | 178 / 1 / 3 | 0 | 0.6m (38s) | 1.9m (112s) |
| Install smoke | `install-smoke.yml` | push | 106/111 | 2026-12-04 .. 2026-12-21 | 106 / 0 / 5 | 0 | 0.6m (38s) | 1.5m (92s) |
| Steward network | `steward-network.yml` | pull_request | 186/186 | 2026-12-04 .. 2026-12-21 | 186 / 0 / 0 | 0 | 0.2m (11s) | 0.3m (18s) |
| Steward network | `steward-network.yml` | push | 111/111 | 2026-12-04 .. 2026-12-21 | 111 / 0 / 0 | 0 | 0.2m (11s) | 0.3m (19s) |
| Issue closure gate | `issue-closure-gate.yml` | pull_request | 201/201 | 2026-12-04 .. 2026-12-21 | 198 / 3 / 0 | 0 | 0.2m (13s) | 0.3m (21s) |
| Contract diff | `contract-diff.yml` | pull_request | 186/186 | 2026-12-04 .. 2026-12-21 | 178 / 8 / 0 | 0 | 0.3m (21s) | 0.5m (28s) |
| Deploy to GitHub Pages | `pages.yml` | push | 107/111 | 2026-12-04 .. 2026-12-21 | 101 / 6 / 4 | 0 | 2.4m (143s) | 3.7m (224s) |
| Benchmarks | `benchmarks.yml` | pull_request | 90/91 | 2026-12-04 .. 2026-12-21 | 87 / 3 / 1 | 4 | 0.8m (48s) | 0.9m (53s) |
| Perch frozen smoke | `desktop-frozen-smoke.yml` | pull_request | 44/44 | 2026-12-10 .. 2026-12-20 | 44 / 0 / 0 | 1 | 0.9m (56s) | 1.1m (68s) |
| Perch frozen smoke | `desktop-frozen-smoke.yml` | schedule | 14/14 | 2026-12-12 .. 2026-12-24 | 14 / 0 / 0 | 0 | 0.9m (53s) | 1.0m (57s) |
| Perch macOS | `desktop-macos.yml` | pull_request | 25/26 | 2026-12-10 .. 2026-12-20 | 24 / 1 / 1 | 0 | 3.2m (195s) | 4.1m (244s) |
| Pinned first-party private API audit | `private-api-audit.yml` | pull_request | 20/20 | 2026-12-11 .. 2026-12-20 | 20 / 0 / 0 | 1 | 0.5m (32s) | 0.7m (42s) |
| Upload Python Package | `python-publish.yml` | release | 11/11 | 2026-12-06 .. 2026-12-20 | 11 / 0 / 0 | 0 | 1.1m (67s) | 1.4m (86s) |
| Backlog reconciliation | `backlog-reconciliation.yml` | schedule | 5/5 | 2026-10-26 .. 2026-11-23 | 5 / 0 / 0 | 0 | 2.3m (137s) | 2.7m (159s) |
| Deploy Lucky Cat demo | `deploy-lucky-cat.yml` (no longer on main) | push | 24/24 | 2026-12-04 .. 2026-12-13 | 0 / 24 / 0 | 0 | 0.2m (12s) | 0.3m (18s) |

Most activity falls between 2026-12-04 and 2026-12-21; no CI runs on main after 2026-12-21 04:24 UTC (2026-12-20 11:24 PM ET).

## 2. Flaky-test and flaky-job inventory

Signals: runs whose attempt 1 failed and a later attempt passed.

### A. Failed then passed on rerun

| Date (UTC) | Run ID | Workflow | Event | SHA | Attempt 1 failure | Later attempt |
|---|---|---|---|---|---|---|
| 2026-12-05 | 47578085622 | CI | pull_request | 1e77990c | `test`: `tests/interop/test_query_wire.py::test_query_redirects_preserve_or_switch_method_per_status` (`RemoteProtocolError: Server disconnected`) | passed |
| 2026-12-05 | 47578592326 | CI | pull_request | 34d3dd26 | `test`: same query-wire test (`ReadTimeout`) | passed |
| 2026-12-10 | 48626696656 | CI | pull_request | dae4128c | `browser-smoke`: Playwright browser install exited 100 | passed |
| 2026-12-10 | 48636675085 | Benchmarks | pull_request | 44238b9a | `core-regression` | passed |
| 2026-12-10 | 48645520673 | CI | pull_request | 915e4112 | `test`: query-wire test (`ReadTimeout`) | passed |
| 2026-12-10 | 48649159397 | CI | push (main) | aed0a5e1 | `test`: `examples/standalone/upload/test_app.py::TestGalleryPage::test_gallery_renders` (`FileNotFoundError` on an upload file) | passed |
| 2026-12-15 | 49559386803 | Benchmarks | pull_request | c57348d4 | `core-regression` | passed |
| 2026-12-15 | 49661421468 | CI | push (main) | e527e7d9 | `browser-smoke`: `examples/standalone/reactive_tasks/test_browser_smoke.py::test_mutations_update_each_tab_once_and_keep_peer_draft` (CSP blocked `wait_for_function` eval, 'unsafe-eval') | passed |
| 2026-12-15 | 49670874709 | Private API audit | pull_request | 0542c6f3 | `desktop-public-imports` | passed |
| 2026-12-15 | 49670875070 | Perch frozen smoke | pull_request | 0542c6f3 | `frozen-smoke` | passed |
| 2026-12-16 | 49879063717 | CI | pull_request | bd52fa92 | `browser-smoke` cancelled on attempt 1 | passed |
| 2026-12-16 | 49883183935 | CI | push (main) | 900856e8 | `browser-smoke`: reactive_tasks CSP eval failure (as above) | passed |
| 2026-12-20 | 50582836237 | Benchmarks | pull_request | 9c5a5cc8 | `core-regression` | passed |
| 2026-12-20 | 50626610296 | CI | pull_request | 4d21ef01 | `ruff`: dependency resolution "No solution found" | passed |
| 2026-12-20 | 50691374114 | CI | pull_request | 0b2f7d82 | `test`: `examples/standalone/tools/test_app.py::TestActivityFeedSSE::test_tool_call_pushes_activity_row_over_sse` | passed |

Benchmarks run 50098737373 (2026-12-17) was rerun and failed again, so it is not counted as flaky.

### B. Main failures after the PR passed

No `(workflow, head_sha)` pair both passed and failed, because PR runs and merge commits have different SHAs. Comparing each failed main push with its PR's last CI run:

| Main SHA | Main run | Failed job / test | PR | PR CI on head |
|---|---|---|---|---|
| dc80f900 | 50697370443 | `browser-smoke`: `examples/standalone/returns_gallery/test_browser_smoke.py::test_gallery_fragments_validation_and_streams` (`ReferenceError: htmx is not defined`) | #1206 | 50696908002 success |
| 5b6f6921 | 50628699788 | `browser-smoke`: reactive_tasks CSP eval failure | #1195 | 50628108450 success |
| 78886e7c | 50097304754 | `browser-smoke`: reactive_tasks CSP eval failure | #1184 | 50095464250 success |
| 739a8b37 | 49671551633 | `browser-smoke`: reactive_tasks CSP eval failure | #1174 | 49670874712 success |
| 74bdb3f1 | 48658693768 | `test`: `tests/cli/test_agent_context.py` (2 tests) | #1121 | 48647287049 success |
| 88954325 | 48664642906 | `test`: `tests/cli/test_agent_context.py` (2 tests) | #1122 | 48663274274 failure (same tests) |

The reactive_tasks CSP eval failure also failed and then passed on rerun twice (49661421468, 49883183935), which points to flakiness rather than a coverage gap. The agent_context failures on 2026-12-10 also failed on PR #1122, so they look deterministic for that period.

### Top flake candidates

1. `examples/standalone/reactive_tasks/test_browser_smoke.py::test_mutations_update_each_tab_once_and_keep_peer_draft` - Playwright `wait_for_function` uses eval, which the page CSP forbids; 5 failures.
2. `tests/interop/test_query_wire.py::test_query_redirects_preserve_or_switch_method_per_status` - disconnects/timeouts; 3 failures.
3. Benchmarks `core-regression` - 3 reruns passed.
4. One-offs: upload gallery `FileNotFoundError`, tools SSE activity row, Playwright install exit 100, dependency resolution failure.

## 3. CI parity (pull request vs push to main)

- `ci.yml` triggers on `pull_request` and `push` to `main` with the same jobs (ruff, ty, test, browser-smoke, query-interop, auth/redis/config/ai-bedrock capability lanes, test-postgres, data-pg-gil-gate). No step or job is conditional on `github.event_name`, and both events exclude `slow` tests with `-m "not slow"`. Unlike Furatena, Chirp has no smoke-vs-full split between PR and main.
- `install-smoke.yml` and `steward-network.yml` also run on both events. `merge_group` is not configured anywhere.
- The main-protection ruleset (id 12870756) requires a pull request but lists no required status checks and no merge queue.
- Post-merge red runs exist (section 2B), but the evidence points to flaky browser tests, not to PR CI running less than main CI.
- **Recommendation:** no workflow change for parity. Fix or quarantine the flaky browser tests, and optionally add required status checks (for example `test` and `browser-smoke`) to the ruleset. A merge queue is not needed for parity here; it would only re-test the merge result. Any ruleset change is the owner's decision.
