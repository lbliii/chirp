# Running the Chirp contributor factory

Start with a user action an engineer can reproduce. For Chirp, “a boosted link lands on the right content” gives a planner, worker and reviewer a shared target. Decide whether the claim concerns an HTTP response, a browser swap or a released downstream application. Each has a different finish line.

## Start a session

From the repository root, install the development environment with `uv sync --group dev`. The root agent map and the nearest map on the changed path identify the owner and focused checks. The framework reference covers rendering, layout and conventions. [Root map](../AGENTS.md) · [Development reference](claude-development-guide.md) · [Human contributor guide](../CONTRIBUTING.md)

A maintainer can paste this into a new personal-account session:

> Read the root and relevant scoped map. Use my requested task, or run `python scripts/backlog.py next` to recommend an eligible leaf. For that leaf, identify the public entry point, the two most informative cases, the files to change, and the evidence that would settle it. Honor the contributor reservations. Resolve design decisions before assigning a bounded change to an inexpensive worker. Have an independent reviewer check the diff and the evidence. Return the outcome, revision, commands, unresolved risks and what the proof covers.

### From request to reviewed change

| When | Who does what | What the next person receives |
| --- | --- | --- |
| Choosing work | The maintainer or planner reads the live leaf, its blockers and overlapping PRs. `python scripts/backlog.py explain N` explains selection. A direct request can specify the work. | One user outcome, source of the decision, exclusions and owner. |
| Resolving design | The planner traces the entry point and names two similar inputs or orderings with different expected results. For an import boundary, these might be a supported facade and a private submodule. | Exact path, cases, observable outputs and a focused check. |
| Handing off a consequential decision | Use the fresh-reader exercise below when a plausible misunderstanding changes what a worker would ship or test. | Corrected brief, agreed expectations and any remaining human decision. |
| Implementing | Delegate to an economical worker once the decisions are settled. Give each concurrent worker disjoint files or a separate checkout. Serialize changes to a shared interface or generator. | A diff, the before/after result, relevant collateral and a record of any skipped check. |
| Verifying and landing | A separate reader reviews the actual revision. Exercise the path named in the claim, including its adjacent control. Resolve findings by evidence and follow the repository's GitHub review and authorization process. | Revision and commands, named assertions or artifacts, remaining work and its owner. |

**Elephant and goldfish.** The planner with the design history writes down its expected outcomes before commissioning a fresh reader. Give one inexpensive read-only agent just the worker's brief and referenced material, without the planning chat or answer key. Ask “What would you build, what would you test, and what would you need decided?” Compare against the recorded intent. Fix consequential omissions in the brief, let the maintainer settle genuine trade-offs, and rerun a fresh read when the meaning changes. The later diff review still exercises the implementation. [Google’s Elephant and Goldfish Model](https://github.com/google/elephant-goldfish-model)

**Poteto’s verification practice.** Give the worker access to the same observation the maintainer would use. For an HTTP claim use Chirp’s TestClient and inspect the status, headers and body. For a browser claim drive a rendered example with Playwright and inspect the target after the swap. For performance, alternate old and new revisions with the same workload, check that useful output reached the caller, and record timing spread and setup cost. Capture the smallest artifact the next person can challenge. Increase autonomy for a class of work after its verifier demonstrates it can catch a plausible regression. Publication and release follow the maintainer's authorization. [Lauren Tan’s pstack verification guide](https://github.com/cursor/plugins/blob/4d765844c6c93c170ea776e338068c78f9d56030/pstack/docs/guide/06-verify-and-ship.md)

## Find a caller, then check the boundary

Use a direct source lookup for a named symbol. When the question crosses files, build the optional local graph and query a specific symbol. On the first build, uv can download the pinned public Graphify extractor and a separate standard CPython 3.13 interpreter for its parsers. Queries use local files. It reads committed Python and JavaScript under `src/chirp`. The ignored index records HEAD. Rebuild after changing commits and inspect the working diff for pending edits. [Source map](../scripts/source_map.py) · [Graphify](https://github.com/Graphify-Labs/graphify)

```sh
uv run python scripts/source_map.py build
uv run python scripts/source_map.py neighbors src/chirp/templating/render_plan.py --symbol build_render_plan
```

For example, the map leads from `build_render_plan` to its caller `_render_composition` in `src/chirp/server/negotiation.py` and to sibling calls for executing and serializing that plan. Read the caller to see where it attaches the plan's headers to the HTTP response. Template lookup, runtime dispatch and browser behavior require their own evidence. [Response negotiation](../src/chirp/server/negotiation.py)

Chirp has two different package-boundary questions:

| Direction | Run | What it establishes |
| --- | --- | --- |
| Chirp imports a sibling dependency | `uv run poe check-dependency-imports` | Scans the working production Python tree for private modules and symbols in the governed dependency set. It also flags Kida’s deprecated `kida.environment.exceptions` shim and names the canonical `kida.exceptions` module. It checks static absolute imports and directly spelled `importlib.import_module` calls with literal names, including literal relative names with a literal package. Dunder metadata such as `__version__` is allowed. The same command runs in preflight and PR CI. Use the dependency’s documented facade, or ask its owner for the missing public capability. |
| A downstream app reaches into Chirp | `uv run python scripts/private_api_ratchet.py` validates the checked-in ledger. Supply `--pinned --repo NAME=PATH` with a matching checkout to compare actual accesses. | Identifies the consumer, private surface and classification against the existing allowance. The ledger-only invocation validates records. A live downstream comparison requires its source. |

The graph can point to a suspicious edge. The outward check can reject `from kida import _parser` even when no external package appears in the source map. Aliased dynamic loaders, computed runtime imports and private attributes reached through arbitrary objects need source inspection. A public-looking module name can also be outside a dependency's supported API. [Outward check](../scripts/check_dependency_imports.py) · [Downstream ratchet](../scripts/private_api_ratchet.py)

Kida 0.12 preserves its compiled syntax tree by default. Chirp uses the tree for local component calls, fragment bindings, unreachable blocks and per-block Shape reads. Keep access to it in the [contract adapter](../src/chirp/contracts/_kida_ast.py) until Kida exposes these facts on a supported API. Setting `preserve_ast=False` disables the syntax-dependent findings. The checker still runs independent checks such as Shape registry drift.

For dependencies inside Chirp, follow the private import to the caller an application actually uses. Importing `Database` in a fresh interpreter should leave `chirp.contracts` unloaded. Calling `MCPClient.list_tools()` should leave `chirp.ai` unloaded both when HTTP succeeds and when its optional transport is missing. In both cases, a fresh process exposes work that an already-imported test module can conceal. [Import regressions](../tests/test_lazy_imports.py) · [MCP transport tests](../tests/test_tools/test_mcp_client.py)

Private state can also couple two modules without an import. The migration-policy test runs the same app through ASGI lifespan and `TestClient` with migrations enabled and disabled. It checks how many times the migration actually runs. This catches a second implementation of startup that drifts from production. [Lifespan tests](../tests/test_app/test_lifespan.py)

## Challenge a “machine-backed” invariant

A generated steward map identifies the command a worker will run. To test its sensitivity, temporarily break the shipped decision in an isolated copy and predict the observable failure before running that command. A collection error, import failure or unrelated exception is an invalid experiment. A mutant survives if the command still passes. For an equivalent edit, explain why the observable behavior could never differ.

The navigation pilot uses the omission of an outer layout wrapper. An htmx 2 boosted response must set `HX-Reselect` to `*` so the client can select the returned fragment. The existing htmx 4 partial and ordinary-fragment controls expect the header to be absent. These are HTTP assertions. A browser swap is a separate observation. [Original regression](https://github.com/lbliii/chirp/issues/585) · [Contract tests](../tests/contracts/test_shell_outlet_boosted_navigation.py)

```sh
uv run python scripts/check_navigation_mutants.py
```

The command uses a temporary Git archive of HEAD and the current development environment. Use `--revision COMMIT` to replay a compatible revision. It runs both tests in each phase, checks that failures occur at the intended header assertion and replays clean source.

| Phase | Explicit replace mode | Registry omits outer layouts |
| --- | --- | --- |
| Clean baseline | Pass | Pass |
| Return `#page-content` in the header | Fails at the header | Fails at the header |
| Drop just the registry-omission branch | Pass | Fails at the header |
| Restored baseline | Pass | Pass |

At `b7a50f6`, the templating steward's selected suite reported 134 passes and one skip with or without the registry branch. The existing registry test caught the defect. Adding its file to the registered command and regenerating the map yielded 140 passes and one skip on clean source. Removing the branch then failed exactly the registry test. The skip was for an unreleased Kida API. A future change to the contract should update the expected behavior and the pilot together. [Pilot runner](../scripts/check_navigation_mutants.py) · [Templating map](../src/chirp/templating/AGENTS.md)

## Improve the process with evidence

When a bug escapes or the same review finding returns, keep the smallest reproducer, input revision and user-visible symptom. Derive the expected result separately from the accepted contract. Try the bad case and its nearest valid neighbor. A missing prerequisite, skipped browser or empty test selection gets recorded as unobserved.

Choose the owner of the repair. Change an interface that makes bad states easy to represent. Use a deterministic check for a dependency rule. Add a regression for a behavioral defect. Fix the steward selection if the right test already exists. Use prose for decisions that still require judgment. Change the canonical manifest and regenerate its maps with `python .stewards/project.py`. Check them with `python .stewards/project.py --check` and `python .stewards/verify.py --coverage`. Remove duplicate guidance once the executable check explains the repair. [pstack on correcting repeat mistakes](https://github.com/cursor/plugins/blob/4d765844c6c93c170ea776e338068c78f9d56030/pstack/docs/guide/09-make-it-yours.md)

For a process experiment, choose comparable completed changes before changing the workflow. Record the verification result, confirmed repeat finding, distinct review-driven repair revisions, and setup/agent/CI wait time where available. Count several comments fixed in one revision as one repair round. Test an unseen neighboring fault before claiming broader protection. Keep a practice when it catches consequential errors at an acceptable cost. Narrow or retire it when matched evidence shows added work without added protection. Use the ordinary PR’s testing section to keep this receipt:

```text
Claim and revision:
Entry point and paired outcomes:
Expected failing assertion / baseline / changed / restored:
Independent review and resulting fix:
What remains unobserved:
Factory change worth keeping, and evidence to revisit:
```

## Boot the next personal project

1. Pick a supported user journey and a real escaped bug. Identify the caller, the owning package, one valid neighbor and the smallest observable output.
2. Inventory the repo's actual commands, current CI and agent instructions. Put navigation and authority in one short root file. Keep package facts and proof commands near their owners. Point tool-specific adapters to the same source.
3. Establish one real dependency rule and a failing/allowed fixture pair. Put the same checker in preflight and CI. Where a graph helps, index only this project's tracked source and bind the artifact to its revision.
4. Run one owned change from brief to independently verified result. Test a real fault at the user entry point and a fresh handoff where ambiguity matters. Save the result with the exact revision.
5. Replay a second comparable change. Let actual escapes, review rounds and verification cost decide whether to add another agent, scheduled mutation campaign, broader browser lane or stronger gate.
