---
name: sdlc
description: The default software development lifecycle every agent follows — intake, plan, isolate, implement, verify, review, land, deploy, observe, release — with a class dial (content / behaviour / interface / release) that scales testing and review to the change's blast radius. Use at the start of any coding task, when deciding how much testing or review a change deserves, and whenever deciding whether work is ready to deploy or ready to merge.
license: Apache-2.0
metadata:
  author: ooe
  version: "1.5.1"
dependencies:
  - review-adversarial
---

# sdlc

The lifecycle every instance follows unless a project overrides it. Ten phases; the merge is the
LAST act, not an early one. You do the work; the scripts hold
state and refuse invalid transitions, so a skipped phase is a visible decision rather than a silent
omission.

**Scale the ceremony to the blast radius of the change, not to the recipe.** Every heavy step here
is defensible on its own — gate before merge, prove the check can fail, review before landing.
Applied uniformly they make a two-line fix cost an hour. Two choices at intake keep that from
happening: the **tier** says which phases apply, the **class** says how much testing and review
happens inside them.

Projects override it in their own `CLAUDE.md` or `AGENTS.md` — see [`references/overrides.md`](references/overrides.md).

**With a tracker** (`tracker: gitea|github|gitlab` in the project's sdlc block) the work is run as
[`references/coordination.md`](references/coordination.md) says: every piece of work is an issue on
a board, each agent role works as its own forge account, branches name their issue, the owner merges
pull requests into a protected `main`, and nothing that ships to users is released before the owner
has used and accepted it. Without one, everything below works as it always has.

## Start here

```bash
python scripts/preflight.py                          # is this a safe place to work at all?
python scripts/lifecycle.py init --tier standard --class behaviour --task "add X" --why "one service, reversible"
python scripts/lifecycle.py status
```

`--why` is required. A tier is a claim about the risk of the work, and an unjustified claim is the
thing this skill exists to prevent. `init` prints the testing and review the class calls for.

## Tiers

Pick with two questions, not one "how big is it" judgement:

```
does it change behaviour? ── no ──> trivial
         │ yes
does it ship to a runtime on its own? ── no ──> undeployed
         │ yes
one unit, reversible? ── yes ──> standard
         │ no
                        campaign
```

| tier | when | phases |
|---|---|---|
| `trivial` | docs, comments, formatting — **no behaviour change** | isolate, implement, land, release |
| `undeployed` | real change that **ships nothing**: tests, dev tooling, specs, CI | all except deploy, observe |
| `standard` | a feature or bug fix in one place, reversible, deployed | all ten |
| `campaign` | multi-host, multi-artifact, or hard to reverse | all ten **+ survey**, per-unit verification, declared stop/resume point |

`undeployed` is not a discount tier — it keeps `verify` and `review`, which is the whole point.
Without it, work that ships nothing had to either claim `standard` and walk through `deploy` and
`observe` that do not apply, or claim `trivial` and skip the verification it genuinely needs. Every
tier still ends in `release`: everything gets merged eventually, the question is only what has to be
true first.

Choosing `trivial` for something that changes behaviour is the failure mode. If you are unsure
between two tiers, say which and why and **ask** — reaching for the heavier one every time is the
other failure mode, and it is the one that slowly stops a project.

## The dial: class

The tier fixes the phases. The class fixes how heavy they are.

| class | what it is | testing | review |
|---|---|---|---|
| `content` | docs, comments, demo or sample programs, data — nothing that decides behaviour | rebuild what carries it; the one suite that exercises it, or none | none — read your own diff |
| `behaviour` | code that decides what the system does | suites mapped to what changed; **one gate at the end of the branch** | one adversarial round after the gate |
| `interface` | anything another program, repo or person builds against | as behaviour, plus every known consumer checked | the **plan** first, then one round on the change |
| `release` | moving already-merged work to a runtime | the tier the changed code needs; nothing re-run that passed on the same code today | the decisions file, not the code |

A `content` change gets **no new guard test, no negative test, no mutant, no full gate and no review
round**, whatever its tier. A one-line fix to a demo program that ships is `content`: edit, rebuild,
run the suite that boots it, land.

`--class` defaults to `behaviour` for any tier with a verify phase and `content` otherwise. Three
refusals keep the dial honest:

- A tier with no verify phase by design (`trivial`) carries only `content`.
- Declaring `content` or `release` on a tier that verifies switches off the guard gate, so it needs
  `--class-why "..."` — the same justification the tier needs. It is shown by `status` and `summary`.
- `release` needs a tier that requires `deploy` and `observe`.

The owner sets the dial. If they say a class of work is getting too much process, that is a ruling
— write it into the project's `CLAUDE.md` and stop doing it.

## The phases

**1 Intake** — restate the ask in your own words. Declare the tier and why. Name the **unit of work**
(the smallest thing that can be built, verified and reverted on its own). State what "done" means.

**2 Plan** — every tier except `trivial`: write the plan (units, files, tests, risks), put
numbered questions to the owner with a recommendation on each, record their answers verbatim, *then*
write code. With a tracker the plan, the questions and the answers (quoted, dated) go **on the
issue**, a long design on a wiki page linked from it; without one, in a file. If the ask is ambiguous in a way that changes
the work, ask before planning, not after building. See *Working with the owner* below.

**3 Isolate** — a branch, in a worktree. **Never `main`.** Never a deployment artifact (a clone that
exists to run code, not host it). A shared checkout has one HEAD: if someone else switches it, your
commits land on their branch and nothing errors.

**4 Implement** — small commits. The message says *why*; the diff already says what.

**5 Verify** — the phase that fails silently, so it has its own rules below.

**6 Review** — read your own diff as an adversary before anyone else does. For `behaviour` and
`interface` work, chain to the `review-adversarial` skill: one round, by a fresh read-only reviewer,
after the gate. Every finding goes to the owner for a disposition before anything is fixed.
`content` gets no round.

**7 Land** — push the **branch**, and stop there. This is *not* the merge. Report what is ready and
what you did not do. With `merge.via: pull-request` (the default with a tracker), open the pull
request now: it closes the issue and quotes the gate's result. Pushing a branch commit onward to main after every commit is developing on main
with extra steps.

**8 Deploy** — deploy **the branch's sha**, not main. Deploy tooling takes any ref; the point of
pinned artifacts and a proven rollback is that a candidate can go on real hardware and come off again
cheaply. The artifact is pinned (a digest, a sha — never a mutable tag), there is a health gate, and
the rollback path has been *run*, not just written. A rollback that has never executed is not a
rollback path.

**9 Observe** — verify in situ, not just that the deploy command exited 0. Record state. Re-check the
specific failure the change was supposed to prevent.

**10 Release** — *now* merge, on the evidence from 8 and 9. **The host merges**, and only on their
word. With `merge.via: pull-request` the owner merges the pull request themself; you check the branch
is in `main` and record the merge commit. With `release.acceptance: required`, a lifecycle that
deploys is first used and **accepted by the owner**: under a release train, a build of `main` before
the release is prepared; otherwise the branch's build, once deployed. Each carries its own
pre-release version and build number, and goes with a list of what to try. Record it with
`--accepted` on whichever phase it happens
([`coordination.md`](references/coordination.md#acceptance-first)). If observation went badly the alternative is redeploying the previous digest and fixing the
branch — no merge to unwind.

> Merging before deploying inverts this: it makes main a promise rather than a record, and throws
> away the cheap way out. While a candidate is under test the repo *will* show declared-vs-running
> drift on that host — that is the expected state, not a reason to merge early.

**Release trains.** Some projects ship many changes at once: a branch cannot sensibly be deployed
alone. With `release.model: train` in the project's overrides, an ordinary change drops `deploy` and
`observe` and merges on the owner's word after verify and review; a later lifecycle of class
`release` carries the batch through staging, observation, a rollback drill and production. Nothing
reaches users un-observed — it is the release that does the observing. The procedure is in
[`references/release.md`](references/release.md).

## Verify

How much to test is set by the class; the full rules are in
[`references/testing.md`](references/testing.md). The short form:

- **Test what changed.** Pick suites from the diff, not from habit. If the project has a
  path → suite map, use it; if it does not and gates are slow, building one is worth more than any
  other test work.
- **One gate per branch, at its end** — not one per commit. Main needs no gate after a merge if the
  branch was gated against the main it merged into.
- **One gate on a host at a time.** Parallel gates on a shared machine produce flakes that look like
  bugs. Use a lock file naming the holder; wait on it; release it on stop.
- **A measurement is a record, not a guard.** Timings, sizes and counts that move for unrelated
  reasons do not get fix loops: bring a moved figure to the owner once, plainly. Drop checks on
  incidental figures (bytes free, record counts) rather than re-pinning them.
- **Mid-release, re-run only what the fix touches.** Never restart a release for a small fix.
- **No wall-clock time in a test, gate, bench or profile.** Compare content, never file dates; never
  write a check that proves a clock was set. Tools that stamp a time honour `SOURCE_DATE_EPOCH`, and
  the project's gate sets it to one fixed time; a test about dates sets its own clock and is named
  for it. **When a result varies between runs, suspect the clock first.**

### Checks that pass while being wrong

These apply to every class — they cost nothing and each comes from a check that lied.

- **Zero examined is a failure, not a pass.** `all([])` is `True`. If a check enumerated nothing, it
  must say so and fail — never report success on an empty set.
- **A precondition must test what the work needs.** Probing for the wrong thing silently disables the
  check everywhere — e.g. testing for a binary that is only ever run containerized.
- **Cover both sides of an environment fork.** If one host, platform or path differs, testing the
  convenient one covers half the code and looks like full coverage.
- **Distinguish "failed" from "found nothing".** They are different answers; collapsing them into one
  empty string turns an error into a clean result.
- **A worktree is a different environment.** It omits every gitignored file, so tests gated on local
  config or fixtures *silently skip* there — a green run in a worktree can be hiding failures that
  only appear in the main checkout. Check the skipped count, not just the passed count. Link what is
  missing with one **directory** symlink each (fixtures, `node_modules`); never reinstall per
  worktree.
- **Prefer a fixture to ambient config.** A test that reads the maintainer's local file runs on one
  machine and skips everywhere else, which is how five stale assertions survived unnoticed in
  `spark-build` (since folded into `primate-refresh`). Give the script a seam and feed it a fixture; then every test runs everywhere.
- **On any test failure: stop.** Write down what failed and the proposed fix, and check with the host
  before changing code or tests. Never chase green.

### New guards: prove they can fail — when it is worth proving

A guard never seen to fail is an assumption. So when `behaviour` or `interface` work **adds** a guard
that protects real behaviour, run the negative case: break the thing deliberately and confirm the
guard catches it. `lifecycle.py advance verify` expects the evidence to say so.

That rule has a scope, and outside it the rule is waste:

- If the change added no guard (existing tests cover it), say so: `advance verify --no-new-guard`.
- If it is obvious from reading the test that it can fail, reading it is the proof.
- Never for `content`: no guard that pins a demo's pixels or a document's wording, and no negative
  test for one. `content` and `release` lifecycles are not asked for a negative test at all.
- Mutation runs are the expensive form of this. Default to none; run one only for a guard on real
  behaviour whose ability to fail is genuinely unclear.
- Delete guards that exist only because a recipe demanded one. They cost a gate run forever.

## Working with the owner

The detail and the reasons are in [`references/owner-loop.md`](references/owner-loop.md).

- **Questions are numbered, few, and each carries a recommendation**, so the owner can answer "as
  recommended" or "1 yes, 2 b". Record the answer verbatim before building. If a question had no
  single recommended option, "as recommended" does not answer it — ask that one again.
- **A review finding is a proposal, not a work order.** Present every finding; get fix / dispute /
  accept; only then fix. (`review-adversarial`, *the triage gate*.)
- **Merge on the owner's word. Production on the owner's explicit word**, run from the session the
  owner is talking to — not relayed to a subagent.
- **"Do X" before X is ready means "do X when it is ready".** Say the work is still running, treat
  the instruction as the go-ahead for when it passes, and name the stop condition ("if anything
  fails I bring it to you first"). Never report a result that has not arrived.
- **If a decision rested on a fact that turns out false, go back** with the corrected fact and a
  revised recommendation. Do not quietly do something different.
- **Report shape:** the outcome in one line; then what is in it and what needs their word, numbered;
  findings as a table; end with exactly what they can say next, the approval question last in its
  own paragraph. If something you did broke something, that is the first line.
- **Verify, don't relay.** When another agent did the work, read its diff, logs and checksums
  yourself before telling the owner it is ready ([`coordination.md`](references/coordination.md#coordinator-and-builders)).

## Git

- One worktree per branch, off the current remote main. Never build on main.
- **Never stash, amend, rebase or force-push.** Commit work in progress instead; correct a wrong
  message in the next commit's message.
- `git add` **named paths** — `git add -u` and `-A` pull in files that are not yours.
- Commit messages from a file (`git commit -F`); inline quoting breaks on the first apostrophe.
- **With `merge.via: pull-request`, you never merge:** open the pull request; the owner merges it.
  Push as the role's own account, never with the owner's key.
- With `merge.via: direct`, on the owner's word: merge `--no-ff`, from a detached worktree at
  `origin/main`, pushing `HEAD:refs/heads/main` — the owner's main checkout may hold unrelated edits
  and must not be disturbed. First check the branch
  contains current main (`git merge-base --is-ancestor origin/main <branch>`); if it does, the
  branch's gate counts for main.
- Never delete a branch or repository on any remote unless the owner names it.
- Someone else's repo is read-only. An approved change there goes on a branch in its own worktree.

## References

| file | when to read it |
|---|---|
| [`references/testing.md`](references/testing.md) | choosing suites, gates, measurement tests, mutants, brittle tests |
| [`references/owner-loop.md`](references/owner-loop.md) | plans, questions, rulings, reporting, memory |
| [`references/release.md`](references/release.md) | staging → observe → rollback drill → production; stopping and resuming |
| [`references/interfaces.md`](references/interfaces.md) | versioning, freezing an interface, downstream consumers |
| [`references/environment.md`](references/environment.md) | container, shell and long-run traps |
| [`references/coordination.md`](references/coordination.md) | a tracker, agent accounts, pull requests, coordinator and builders, acceptance first |
| [`references/overrides.md`](references/overrides.md) | changing any of this per project |

## Scripts

### `preflight.py` — is this a safe place to work?

```bash
python scripts/preflight.py                  # JSON verdict, exit 1 if unsafe
python scripts/preflight.py --format plain
```

Checks: on a branch and not `main`/`master`; working tree clean; inside a git repo; not inside a
directory that looks like a deployment artifact. Exit non-zero names what to do instead.

### `lifecycle.py` — state and transitions

```bash
python scripts/lifecycle.py init --tier campaign --class behaviour --task "stamp all config images" --why "24 artifacts, 5 hosts"
python scripts/lifecycle.py init --tier standard --class content --class-why "one-line demo program fix" --task "fix sunset demo" --why "ships in the catalog"
python scripts/lifecycle.py advance implement --evidence "3 commits on branch"
python scripts/lifecycle.py advance verify --evidence "negative test: gate fails on main, passes on branch"
python scripts/lifecycle.py advance verify --no-new-guard --evidence "mapped suites pass; no guard added"   # instead
python scripts/lifecycle.py advance land --evidence "pushed branch feat/x, not merged"
python scripts/lifecycle.py advance release --evidence "observed healthy on minerva; merged"
python scripts/lifecycle.py status
python scripts/lifecycle.py summary

# with a tracker: the issue at init, the pull request at land, the merge at release; the owner's
# acceptance on whichever phase they give it (release refuses to go on without it)
python scripts/lifecycle.py init --tier standard --task "add X" --why "one service" --issue 123
python scripts/lifecycle.py advance land --evidence "pushed feat/123-x" --pr 124
python scripts/forge.py pr new myrepo --head feat/123-x --title "Add X" --body-file /tmp/pr.md   # with a tracker
python scripts/forge.py card myrepo 123 "Ready to merge"
python scripts/forge.py pr show myrepo 124          # merged? merge_commit for advance release
python scripts/lifecycle.py advance release --evidence "merged by the owner" --merge-commit 3f2a9c1 \
    --accepted "\"looks good\", 2026-12-16"
```

`advance` refuses a phase whose prerequisites are unmet — `land` before `verify` has evidence, and
`release` before `deploy` and `observe` have theirs, where the lifecycle requires them (an
`undeployed` tier, or an ordinary change under `release.model: train`, does not). `--evidence` is a free-text claim about what was actually done; it is recorded, not
validated — the point is that the claim exists and is attributable. With a tracker, `init` needs
`--issue`; with `merge.via: pull-request`, `land` needs `--pr` and `release` needs `--merge-commit`;
with `release.acceptance: required`, a lifecycle that deploys needs `--accepted` by `release` (given
on any phase). `--pr` and `--merge-commit` are refused on any other phase. For `behaviour` and `interface`
classes, `verify` evidence must mention a negative test or be given with `--no-new-guard`; the
waiver is recorded and shown by `summary` and `status` (`verify_no_new_guard`), so a waived check
never reads like one that ran.

State lives in `.sdlc-state.json` **at the repo root**, so it is found from any subdirectory;
`status` prints its resolved path. Override with `--state`, which is taken exactly as given.
Add it to `.gitignore`.

## Overrides

A project changes any of this from its own `CLAUDE.md` or `AGENTS.md`. See
[`references/overrides.md`](references/overrides.md).
