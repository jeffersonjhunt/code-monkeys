# Changelog — sdlc

## [1.5.1] - 2026-12-18

- No wall-clock time in tests, gates, benches or profiles: `SOURCE_DATE_EPOCH` as the one switch,
  set by the gate; compare content, never dates; a test about dates owns its clock; suspect the clock
  first when a result varies (SKILL.md › Verify, references/testing.md › No wall-clock time).

## [1.5.0] - 2026-12-16

- `scripts/forge.py`: the forge calls of the coordination pattern in one script — `issue new`
  (labels and milestone by name, `--column` for the card), `issue show`, `issue comment`,
  `issue close`, `card`, `pr new` and `pr show` (merged, and the merge commit `advance release`
  wants). Gitea through its API with its boards; GitHub through `gh`, without boards. Settings from
  the environment or a private `--env` file; the token is never printed, and is redacted if the
  forge echoes it; a token with a control character is refused. A wrong label, milestone or column
  is refused before anything is filed. An issue filed or closed whose card could not be placed is
  still reported, with exit 3, so it is not filed twice. Standard library only; tested against a
  fake Gitea and a stand-in `gh`.

## [1.4.1] - 2026-12-16

- The settings block is read from a project's `AGENTS.md` as well as its `CLAUDE.md`. Projects that
  keep their agent instructions only in `AGENTS.md` could not switch the coordination pattern on
  without a second file. In each directory going upward, a `CLAUDE.md` with a block wins, then an
  `AGENTS.md` with one; a `CLAUDE.md` without a block still ends the search, and an `AGENTS.md`
  without one is passed over, so no existing project's settings change.

## [1.4.0] - 2026-12-16

The coordination pattern, from a set of ten repositories run by one owner, a coordinating agent and
builder agents, in a generic form. It switches on with one line, `tracker:`, in a project's sdlc
block; a project without it works exactly as before.

- **`references/coordination.md`**: every piece of work is an issue on a board (columns that say
  whose move it is), the owner's decisions quoted on the issue with the date, and the repo keeping
  only what belongs with the code; branches named for their issue and pull requests that close it,
  merged by the owner into a protected `main`; each agent role working as its own forge account;
  coordinator and builders (a brief that stands alone, verify don't relay, the report shape);
  acceptance first, with pre-release versions and unique build numbers; pins between repos.
- **New override keys:** `tracker`, `merge.via` (`pull-request` / `direct`), `release.acceptance`
  (`required` / `none`), `roles.coordinator`, `roles.builder`. `merge.via` and `release.acceptance`
  follow `tracker` when unset: `pull-request` and `required` with one, `direct` and `none` without.
- **`lifecycle.py`** records the issue, the pull request, the merge commit and the owner's
  acceptance. With a tracker `init` needs `--issue`; with `merge.via: pull-request`, `land` needs
  `--pr` and `release` needs `--merge-commit`; with acceptance required, a lifecycle that deploys
  needs `--accepted` by `release` (under a release train, the release lifecycle, not each change),
  given on whichever phase the owner accepts. `--pr` and `--merge-commit` are refused on any other
  phase. `release.merge_by: agent` with pull requests, and skipping the phase that records the pull
  request, the merge or the acceptance, are reported as override problems. `status` and `summary` show them, and `summary` names the
  owner's merge and acceptance as the next step when they are.
- `SKILL.md`: the plan goes on the issue with a tracker; land opens the pull request; the Git
  section's own merge applies only under `merge.via: direct`; the report ends with the approval
  question in its own paragraph. `release.md` gains step 0, acceptance.

## [1.3.0] - 2026-12-01

Folded in the lessons of a weeks-long multi-agent campaign whose single biggest finding was that
process had been scaled to the recipe instead of the risk — and this skill was doing the same.

- **The class dial.** `lifecycle.py init --class content|behaviour|interface|release` sets how much
  testing and review a change gets; the tier still sets which phases apply. Defaults to `behaviour`
  for any tier with a verify phase and `content` otherwise, so existing invocations and in-flight
  state files behave as before. A tier without verify carries only `content`; `content` or `release`
  on a tier that verifies needs `--class-why`; `release` needs a tier with `deploy` and `observe`.
- **The negative-test gate is scoped.** `verify` asks for a negative-test claim only from
  `behaviour` and `interface` lifecycles, and `advance verify --no-new-guard` records that the
  change added no guard to prove — shown by `summary` and `status`, so a waiver never reads like a
  check that ran. Before, every tier with a verify phase had to claim one — a doc fix or a demo
  program included.
- **Release trains.** New override `release.model: train`: an ordinary change drops `deploy` and
  `observe` and merges on the owner's word; a `release`-class lifecycle carries the batch through
  staging, observation and a rollback drill. An explicit `phases.deploy: required` wins over
  `train` and the conflict is reported. `summary` no longer says "Deployed and observed" for a
  lifecycle that never deploys.
- **Verify rewritten** around proportion: test what changed, one gate per branch, one gate per host,
  measurements are records not guards, mutants rarely. The silent-failure rules stay for every class.
- "If unsure, take the tier with more phases" is gone; ask instead.
- New sections *Working with the owner* and *Git*, and five references: `testing.md`,
  `owner-loop.md`, `release.md`, `interfaces.md`, `environment.md`.

## [1.2.1] - 2026-08-07

- Description names the release phase; it had lagged the v1.2.0 phase split.

## [1.2.1] - 2026-08-07

- Version bump (patch)

## [1.2.0] - 2026-08-07

- Split land into land (push the branch) and release (merge, last). Deploy the branch sha and observe BEFORE merging; release.merge_by replaces land.merge_by, which stays as an alias.

## [1.2.0] - 2026-08-07

- Version bump (minor)

## [1.1.2] - 2026-08-07

- State file resolves at the repo root instead of cwd, so a lifecycle survives changing directory; status reports its path.

## [1.1.2] - 2026-08-07

- Version bump (patch)

## [1.1.1] - 2026-08-07

- Verify rules: a worktree omits gitignored files so config-gated tests silently skip there; prefer a fixture over ambient config.

## [1.1.1] - 2026-08-07

- Version bump (patch)

## [1.1.0] - 2026-08-07

- Add the 'undeployed' tier for substantive work that ships nothing (tests, dev tooling, specs) — keeps verify and review, drops deploy and observe.

## [1.1.0] - 2026-08-07

- Version bump (minor)

## [1.0] - 2026-08-07

- Initial release: nine-phase lifecycle, three tiers, gate scripts and CLAUDE.md overrides.
