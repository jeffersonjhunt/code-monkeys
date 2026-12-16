# Project-level overrides

The lifecycle ships with defaults. A project changes them from **its own `CLAUDE.md`** (or `AGENTS.md`) — the file
agents already read first — inside a sentinel block, so the same text is both the human-readable
policy and the machine-readable configuration. One location, so the rule and its enforcement cannot
drift apart.

```markdown
## SDLC

<!-- sdlc:begin -->
tiers.trivial.phases: isolate, implement, land
tiers.standard.phases: intake, plan, isolate, implement, verify, review, land, deploy, observe
phases.deploy: required
release.merge_by: host
<!-- sdlc:end -->
```

The block is found by the markers, not by heading, so it can live anywhere in the file. Lines are
`key: value`; `#` comments and blank lines are ignored. Unknown keys are reported by
`lifecycle.py status` rather than silently dropped — a typo in a policy file that quietly does nothing
is the same class of bug as a check that examines nothing.

## Keys

| key | values | meaning |
|---|---|---|
| `tiers.<tier>.phases` | comma-separated phase names | exactly which phases that tier requires |
| `phases.<phase>` | `required` / `optional` / `skip` | force a phase on or off for every tier |
| `release.merge_by` | `host` / `agent` | who merges, in the final `release` phase. Defaults to `host`. `land.merge_by` is still accepted as an alias — `land` stopped meaning "merge" when release became its own phase, and renaming outright would have silently un-configured projects using the old name |
| `verify.require_negative` | `true` / `false` | whether `verify` evidence must mention a negative test. Only ever asked of `behaviour` and `interface` classes, and waived per change by `advance verify --no-new-guard` |
| `tracker` | `gitea` / `github` / `gitlab` / `none` | where the work is tracked. Anything but `none` switches on the coordination pattern ([`coordination.md`](coordination.md)): `init` needs `--issue`, and the two keys below default to `pull-request` and `required`. Defaults to `none`: a project without it works as before |
| `merge.via` | `pull-request` / `direct` | how a change reaches `main`. `pull-request`: the agent opens one and the owner merges it (`land` needs `--pr`, `release` needs `--merge-commit`). `direct`: the agent merges on the owner's word, as the Git section says. Defaults to `pull-request` with a tracker, `direct` without |
| `release.acceptance` | `required` / `none` | whether the owner uses and accepts what ships to users before it is released: a lifecycle that deploys needs `--accepted` at `release`. Defaults to `required` with a tracker, `none` without |
| `roles.coordinator`, `roles.builder` | an account name | the forge accounts the coordinating agent and the builders work as. Recorded in the state and shown by `status`; never the owner's account |
| `release.model` | `branch` / `train` | `branch` (default): each change is deployed from its branch and observed before it merges. `train`: an ordinary change drops `deploy` and `observe` and merges on the owner's word after verify and review; a `release`-class lifecycle later carries the batch through deploy and observe. `train` is applied after the `tiers.<tier>.phases` lists, so it removes `deploy` and `observe` even from a list that names them; only an explicit `phases.deploy: required` or `phases.observe: required` keeps one, and that is reported as a conflict. See [`release.md`](release.md) |

## Resolution order

1. Skill defaults.
2. The `<!-- sdlc:begin -->` block in the project's `CLAUDE.md`, or its `AGENTS.md` (searched
   upward from the working directory, so a worktree finds the repo's file). In one directory a
   `CLAUDE.md` with a block wins over an `AGENTS.md` with one; a `CLAUDE.md` without a block still
   ends the search, and an `AGENTS.md` without one is passed over.
3. Explicit flags on the command line.

Later wins. `lifecycle.py status` prints which overrides were found and from which file, so an
override that is not being applied is visible rather than mysterious.

## Deliberately not overridable

`merge.via: direct` and `release.acceptance: none` turn parts of the coordination pattern down for a
project that has a tracker but no protected `main`, or nothing a user tries. `release.merge_by: agent` is honoured, but **never `main` as a working branch**, **never a deployment
artifact as a workspace**, and **never merging before the candidate has been deployed and observed**
where those phases apply. Those are not policy knobs; a project that needs to violate them has a
different problem to solve.

`release.model: train` does not loosen the last of these — it moves it. The change merges
un-deployed, but the release that carries it still deploys a pinned build, observes it and proves
its rollback before anything is called shipped, and production still waits for the owner's word.
`lifecycle.py init --class release` refuses a tier whose phases lack `deploy` or `observe`.

## Project rulings belong here too

The class dial has defaults, and an owner will tune them ("no mutants here", "this browser gets a
smoke test only", "sanitizer suites only for a release whose core changed"). Write each ruling in
the project's `CLAUDE.md` next to the block, with its date and the reason, so the next agent starts
from the ruling instead of rediscovering it by annoying the owner.
