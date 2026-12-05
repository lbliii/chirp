# Chirp maintainer roadmap

**December 5, 2026.** Prioritize framework startup, dependency boundaries and evidence that a released application can still use Chirp. Use native GitHub issues to assign work. The [plan inventory](inventory.md) records which earlier proposals still apply. The [previous roadmap](https://github.com/lbliii/chirp/blob/f35d8ab92cb6f792c9d7a015aad23af4e151f73e/plan/roadmap.md) preserves the May release ranking and its rationale.

## What changed the order

At the start of this review, GitHub had 226 open issues, 409 closed issues, and zero open PRs. The live selector returned 41 eligible leaves. Of these, 36 had an effective priority of P1, including 29 whose own label was P2 or P3. The selector inherits priority from ancestors, then uses direct unlocks and age. Its first result was a product editor decision. The Railway catalog and Workspace product trees together held 65 open issues. Choose a portfolio before taking its highest-ranked leaf. [Selection rules](../docs/backlog-automation.md#choosing-the-next-workable-issue) · [Catalog](https://github.com/lbliii/chirp/issues/748) · [Workspace](https://github.com/lbliii/chirp/issues/757)

| Order | Work to select | Evidence that justifies the investment |
| --- | --- | --- |
| 1 | Enforce the expiring dependency-warning budget in [#918](https://github.com/lbliii/chirp/issues/918). | A passing outgoing-import check allowed three production imports through Kida’s deprecated exception shim. The exact-path repair catches recurrence. A warning-budget fixture should also distinguish a new warning, a still-owned allowance and an expired allowance in the relevant profile. |
| 2 | Resolve the lifecycle and inspection decision in [#1056](https://github.com/lbliii/chirp/issues/1056). | The pinned consumer inventory identifies the exact private accesses, owners and operations. Select one recurring operation, demonstrate the supported replacement against a consumer fixture, then remove its allowance after adoption. Changes to the public lifecycle still require the RFC decision. [Private API inventory](../docs/design/first-party-private-api-inventory.md) |
| 3 | Decide the release-candidate canary matrix in [#1047](https://github.com/lbliii/chirp/issues/1047). | The source scan checks pinned consumer code for unrecorded private accesses. A canary must also exercise application behavior with an installed package and specify what a failure means for release. [Release policy](../docs/release-policy.md) |
| After grooming | Once the two leaves have an immediate action and pass the live selector, repair the startup regression in [#1070](https://github.com/lbliii/chirp/issues/1070) or pin the negotiated-version matrix in [#1069](https://github.com/lbliii/chirp/issues/1069). | A browser assertion inside the application’s first Alpine listener and a follow-up `tools/list` after MCP initialization each observe the failure at the caller. Both are bounded enough to review independently. |

Keep [#1060](https://github.com/lbliii/chirp/issues/1060) open for the lock decision and remaining deployment diagnostics. The merged packaging work already built, installed and served all nine scaffold profiles. Six still produced deployment warnings in that run. [PR #1080](https://github.com/lbliii/chirp/pull/1080)

## What can wait

- **Product expansion.** Keep catalog launches, editors and cross-product features in their existing issue trees. Promote a framework change when a consumer demonstrates a missing capability or a reproducible defect.
- **New architecture checks.** The structural-contract decision accepted narrow, provable cases. Generic folder weights, duplicate-surface heuristics, and an aggregate architecture score have no approved failure criterion. [RFC 028](../docs/rfcs/028-structural-anti-spaghetti-contract-families.md)
- **Performance work.** Measure the actual import or request path. A count of unexpected asset reads makes a stable startup regression test. Two specific leads remain. In the development environment, importing `App` also loads the optional Rosettes highlighter. Measure that against explicit highlighting before widening the startup rule. `UploadFile.save()` opens and writes a file synchronously inside an async method. Observe scheduler progress during a representative upload before choosing an event-loop rule. Use the existing benchmark work when timing matters. [DevTools highlighter](../src/chirp/server/devtools/__init__.py) · [UploadFile.save](../src/chirp/http/forms.py) · [Stack benchmark artifacts](https://github.com/lbliii/chirp/issues/947)
- **Platform decisions.** Keep upstream-dependent htmx changes, Pelt extraction, and public signal or machine-HTTP surfaces behind their named release or design decisions. Contributor-reserved issues remain available to external contributors. [htmx adoption](https://github.com/lbliii/chirp/issues/536) · [Pelt extraction](https://github.com/lbliii/chirp/issues/694) · [Private signal contract](../docs/rfcs/023-private-signal-backplane.md) · [Machine HTTP RFC](https://github.com/lbliii/chirp/issues/1015)

## Keeping the plan current

Run the backlog doctor before selecting a batch. At the review baseline, 13 internally blocked leaves had only closed native blockers. The dependency-profile and test-budget issues are good places to review the blocker decision against the evidence. An independently satisfied dependency, an unmet approval and a new upstream dependency require different updates. Check each before changing its label. Repair the journaled resume defect before relying on the bulk-edit tool for an interruptible multi-phase migration. [Dependency profiles](https://github.com/lbliii/chirp/issues/899) · [Test feedback](https://github.com/lbliii/chirp/issues/900) · [Resume defect](https://github.com/lbliii/chirp/issues/1064)

```sh
uv run python scripts/backlog.py doctor --strict
uv run python scripts/backlog.py next --limit 5
uv run python scripts/backlog.py explain 918
```

Before widening a factory gate, demonstrate one previously accepted bad case and one supported neighbor. The outward import check scans production source. The inward check validates a ledger or compares pinned consumer source when supplied. Fresh-process import tests observe the runtime, and the navigation mutation pilot tests whether a selected contract suite detects an omitted header. Each has its own evidence. The local Graphify index covers committed Python and JavaScript under `src/chirp`; use source and executable checks to verify graph leads. [Contributor factory](../docs/contributor-factory.md)

Route listing, autodoc and static URL enumeration share a read-only route table. The contract snapshot supplies fragment targets, live-block declarations and registered service types. Signal audience checks use the frozen graph, and the OOB producer check recognizes blocks rendered by primary and derived signals. Each run now captures plugins, severity overrides, middleware and priorities together. Skill validation and publishing share the ordered manifests captured at freeze. Next, move setup-time tool scopes and signing-key presence behind a skill-owned read interface used by mounting and the console. Live-block export still needs route matching, and session seeding and worker launch need their own runtime data. [App private-state inventory](../docs/audits/app-private-state.md)
