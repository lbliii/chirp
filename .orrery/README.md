# Orrery project onboarding

This directory registers Chirp with Orrery under the `chirp/` prefix. See the application steps in [project-applications.md](https://github.com/lbliii/orrery/blob/main/docs/project-applications.md).

Skill Stars need no `endpoint` and no publisher consent file. Orrery ingests the skill from a verified default-branch commit and serves it to agents over MCP.

During the application, write the one-time challenge to `.orrery/namespace-proof.txt` with no trailing newline. Remove that file after verification.
