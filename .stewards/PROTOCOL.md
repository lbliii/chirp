# Steward Review Protocol

This file is on-demand governance guidance for explicit review, audit, and
steward-network maintenance. It is not part of ordinary implementation context.

## Review flow

1. Read the root map and only scoped maps for affected paths.
2. Identify invariants and exact focused checks before exploring broadly.
3. Record findings with evidence, user impact, required fix, proof, collateral,
   confidence, and verification status.
4. Preserve minority reports when stewards disagree; the implementing agent
   owns synthesis.
5. Human reviewers approve. Stewards advise.

## Finding format

```text
Steward:
Area:
Severity: P0/P1/P2/P3
Invariant:
Evidence: <source-file:line> [-> <doc-file:line>]
User Impact:
Required Fix:
Required Proof:
Collateral:
Confidence:
Verification Status: machine-verified / manual-confirmation-needed / not-machine-verifiable
```

Assign severity from the affected invariant and observed user impact. A P0 must
show a breach of a P0 invariant or comparable blocking impact. Include a
reproduction through the affected entry point, or record what still needs
confirmation and cite the source evidence. Agreement prompts a closer
evidence check and preserves each reviewer's reasoning. It carries no severity
weight by itself.

If evidence points to a shared cause, check the affected sibling paths. Record
remaining risk and the evidence for any wider search.

Cross-surface changes include steward notes naming consulted maps, accepted
and deferred findings, proof run, collateral updated, and unresolved dissent.
