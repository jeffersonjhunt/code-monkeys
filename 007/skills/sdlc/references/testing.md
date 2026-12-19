# Testing in proportion to the change

Testing effort can become a project's throughput limit without any single step being wrong. One
campaign measured it: about 195 gate runs and 39 hours of gates in a week. After the rules below,
37 gates and 9 hours covered 41 merges. The owner's words: *"the level of effort on testing is
killing our throughput"* and *"only code that's changed should be under test."*

## Size testing to the blast radius

| The change | What it gets |
|---|---|
| **Content** — a demo program, doc text, data, a comment | Edit, rebuild what carries it, run the one suite that directly exercises it (or none). No new guard, no negative test, no mutant, no full gate, no review. |
| **Behaviour** | The suites mapped to each unit as you go; one gate at the end of the branch; one review round. |
| **A fix during a release** | Only the steps it touches: rebuild the asset, re-vendor, re-scan, smoke. Never restart; never repeat a tier, drill or full end-to-end run that already passed that day on the same code. |

## Change-based selection

- Keep a **path → suite map** and choose suites from the diff. Give the map its own self-test.
- **A build-file change must not select everything.** Map changed statements to the suite that owns
  them; only what is genuinely shared (functions, variables, fixtures, resource locks, anything you
  cannot parse) selects everything.
- Split long suites into shares balanced by **measured** time, with a check that every case runs
  exactly once.
- **Committed generated artifacts widen gates**: a generated file mapped to a broad label drags that
  whole label into unrelated gates. Prefer building them per change.

## Gates

- **One per branch, at its end.** Not per commit, not per unit.
- **Main after a merge:** no gate if the branch was gated against the main it merged into. Gate main
  only when two or more branches have landed since the last gated main, and only on what changed
  since then.
- **The slow tier** (sanitizers, full matrix) only for a release whose core code changed since the
  last slow tier. A staging build has to take minutes, not half an hour.
- **One gate on a host at a time.** A lock file holding the holder's name, waited on before any gate
  or browser run and released after, or on stop. Parallel gates on a shared host cause real flakes.

## Measurement tests are not guards

- Timing, cycle and size figures are **records**. No fix loops on them. When one moves, bring it to
  the owner **once**: what it measures, what moved, why, options with a recommendation.
- Before believing a figure is flaky, check what it is counting. "Flaky" timings are often the
  measurement including work that is not the code under test (interrupt service, background steals).
- Ceilings are set at the new figure plus a small margin, once. A lower figure is never a
  regression; do not let a floor fail on it.
- **Incidental figures are not checked** — free space, record counts, sizes that move with unrelated
  changes. Drop the check rather than re-pin it.

## Mutants and negative tests: rarely

- Default: none. Run one only when a guard protects real behaviour against a failure plausible in
  real use **and** it is not obvious from reading the test that it can fail.
- Never for content, docs, demos, records, figures or wording.
- New guard tests need the same bar. Periodically delete guards that exist only because a recipe
  demanded one.

## No wall-clock time

The clock is the commonest hidden input: an object file carrying a source file's modified time, a
copy stamped "now", a profile of a program that reads the date. Each makes two runs of the same
code differ, and the difference looks like a bug or a measurement.

- **One switch, on by default.** Every tool the project builds or runs that stamps a time honours
  `SOURCE_DATE_EPOCH` (the reproducible-builds convention): set, it replaces the clock and files'
  modified times, as UTC. The gate script sets it to a fixed time unless it is already set, so no
  test, bench or profile script has to remember a flag.
- **Compare content, never dates.** Two builds are the same when their bytes are. Never write a check
  that proves a clock was set (running twice and comparing assumes the clock is what differed).
- **A test about dates owns its clock.** It sets the time it needs and says so in its name; it is
  the only place a time is checked.
- **Suspect the clock first** when a result varies between runs, before load, order or the change.
- A tool that ignores the switch is the bug to fix, once, in the tool; not a flag in each script.

## Brittle tests

- A test that stops the system mid-operation and reads half-done state should **wait for the state
  it means**. Change it when it bites, and name the change as a test-method change.
- End-to-end tests that wait on a transient (a blink, a 40 ms flash) flake under load. Wait for the
  stable end state.
- A flake seen only under load: re-run it once alone, report it, then fix the wait.
- Version strings in test expectations break on every release. Derive them.
- Do not chase a secondary platform beyond a smoke test unless the owner asks for it.

## Worktrees

- A worktree lacks gitignored files. Link fixtures and dependency folders with one **directory**
  symlink each; per-file links break suites that enumerate a folder.
- Never reinstall dependencies per worktree; link them from the main checkout.
- A green run with missing fixtures may be hiding skips. Read the skipped count.
