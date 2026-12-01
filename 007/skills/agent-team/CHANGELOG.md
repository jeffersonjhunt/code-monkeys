# Changelog — agent-team

## [1.2.0] - 2026-12-01

Folded in the delegation lessons from a weeks-long multi-agent campaign.

- New **`references/coordinator.md`**: the eight things every builder brief must contain, reviewer
  briefs, treating agent reports as claims, permission laundering, parallelism (one gate per host),
  and resuming an agent instead of respawning it.
- New **When not to use** section: content changes and single bug fixes do not go through the
  eight-phase flow.
- Important Rules 8–11: reports are claims; one gate at a time; resume, don't respawn; never
  launder a refusal. (Findings-are-proposals is now rule 12.)
- Developer prompt: explicit stop conditions, "check every file:line, trust the code", proportional
  testing, exact reporting; `lifecycle.py init` now takes `--class` (needs `sdlc` ≥ 1.3.0).
- Reviewer prompt: check against the code not the docs, real / guard / contrived, verdicts, an
  empty review is valid.
- Tester prompt: test what changed, no guards on content or incidental figures, report the skipped
  count.

## [1.1.0] - 2026-09-07

- **Findings are proposals, not work orders** (new Important Rule 8). Never dispatch a fix for a
  tester or reviewer finding the human has not dispositioned.
- Review Loop now requires a **per-finding** disposition with the orchestrator's own
  recommendation on each; approving "the rework" as a block is explicitly not a disposition, since
  the point is to kill findings that should not be acted on at all. Only the `fix` set goes back to
  implementation.
- The same gate now explicitly covers the **Tester's** output, not just the Reviewer's.

## 1.0 (2026-08-12)

- Initial release
- Orchestrator state machine with 8 phases
- Agent config management (install/list/uninstall)
- HITL checkpoint protocol (approve/revise/skip/abort)
- SDLC integration for developer and reviewer agents
- Context threading between phases
- Review loop with max 2 iterations
