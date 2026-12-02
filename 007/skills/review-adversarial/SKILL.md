---
name: review-adversarial
description: Adversarial code review with structured findings and a review loop. Use when asked to critically review code, diffs, or design docs with an adversarial mindset.
license: Apache-2.0
metadata:
  author: ooe
  version: "1.2.0"
---

# review-adversarial

Adversarial review skill with state-tracked review loops. You (the agent) perform
the review; the scripts manage findings state and loop convergence.

## When to Use

- User asks for a critical/adversarial review of code, a diff, or a design doc
- User wants iterative review passes until issues are resolved
- User asks you to "poke holes" or "find what's wrong"

## How much review — decide this first

Review effort follows the blast radius of the change, not a fixed recipe.

| The change is | Review |
|---|---|
| Content only — doc text, a comment, demo or sample data | **None.** Read your own diff and move on |
| Behaviour code | **One round**, by a fresh read-only reviewer, after the builder's tests pass and before the merge |
| A fix made in response to a finding | A second round **only if** the fix itself drew real findings |
| A plan for large or permanent work (an interface freeze, a migration, a release procedure) | Review the **plan** before any code — it is far cheaper to find a missing mechanism there |
| Docs that are about to become the authority (an interface reference before a freeze) | A thorough round **against the code**: every number, offset, error code and version |

One round is the default; `--max-rounds` defaults to 2 so the fixes can be checked once. A review
that keeps producing findings descended from its own fixes is circling — `loop.py summary` counts
them (see *Lineage*) so you can stop and take what is left to the user.

## Review Loop Protocol

```
1. Initialize:  python scripts/loop.py init [--max-rounds N] [--state PATH]
2. You review the target artifact using an adversarial perspective
3. Record:      python scripts/review.py --state .review-state.json [--normalize] < findings.json
4. Present findings to the user                       <-- TRIAGE GATE, see below
5. User dispositions each one: fix / dispute / accept  <-- do NOT skip or infer
6. Respond:     python scripts/respond.py --state .review-state.json --resolve <id>=<disposition> ...
7. Check:       python scripts/loop.py next --state .review-state.json
   → "continue" — unresolved findings remain or you found new issues; go to step 2
   → "converged" — all findings resolved; done
   → "max_rounds" — hit the limit; produce summary
8. Summary:     python scripts/loop.py summary --state .review-state.json
9. Promote (optional): python scripts/promote.py --state .review-state.json --output docs/reviews/
   → Converts findings to markdown files for tracking via docs-issues skill
```


## The triage gate (steps 4-6) — do not skip it

**A finding is a proposal, not a work order. Nothing gets fixed before the user has dispositioned
it.** This is the step most likely to be skipped, because a well-written finding reads like an
instruction and fixing it feels like progress.

Present every finding and get one of three answers:

| Disposition | Meaning |
|---|---|
| `fixed` | the user wants it fixed — only now may you write code |
| `disputed` | the finding is wrong, or the premise does not hold; record the rationale |
| `accepted` | real, but not worth fixing; accepted as risk |

Batch obviously-correct one-liners into a single question rather than asking one at a time, but
un-triaged means un-implemented. Applies to findings you generated yourself, and to findings from
a subagent — a tester or reviewer calling something a "regression" is that agent's opinion, not a
verdict.

**Why this is a hard gate, not advice.** Real case (code-monkeys, 2026-09): a tester reported that
a config file was unreachable inside containers and labelled it a regression. It was dispatched
for fixing within a minute. Correct triage was "do nothing — that code path was already broken in
there and nobody uses it". Instead the fix added a dockerfile COPY, a sync line and a two-path
resolver; the resolver's failure mode then hung the interactive shell on TAB; that took two more
review rounds to find and fix, and the whole design was reverted a day later. **Every round of
that work descended from one un-triaged finding.** The cost of asking is one message. The cost of
not asking compounds silently, because each fix is individually defensible.

Two questions worth putting to the user with the findings, not after:
- Is this finding *real*, and is the premise behind it true?
- Should the behaviour it asks for exist at all — or is refusing/deleting the better answer?

## Scripts

### loop.py — Orchestration & State

```bash
# Initialize a new review session
python scripts/loop.py init --max-rounds 3 --state .review-state.json

# Advance to next round (returns: continue, converged, or max_rounds)
python scripts/loop.py next --state .review-state.json

# Show current status
python scripts/loop.py status --state .review-state.json

# Produce final summary
python scripts/loop.py summary --state .review-state.json
```

### review.py — Record Findings

```bash
# Pipe findings JSON into the state file
echo '[{"id":"F1","severity":"major","category":"security","location":"auth.py:42","description":"SQL injection via string interpolation","suggestion":"Use parameterized queries"}]' | python scripts/review.py --state .review-state.json

# Or pass a file
python scripts/review.py --state .review-state.json --file findings.json
```

Each finding is a JSON object with fields:
- `id` — unique within the round (e.g., "F1", "F2")
- `severity` — critical, major, minor, nit
- `category` — security, correctness, performance, clarity, maintainability, edge-case
- `location` — file:line or section reference
- `description` — what's wrong
- `suggestion` — how to fix it

Optional, and worth asking every reviewer for — they turn the user's triage into one line each:
- `realism` — `real` (bites in normal use), `guard` (worth a check, unlikely to bite), `contrived`
  (needs an input nobody produces). Keep contrived few; a padded review buries the real ones.
- `lineage` — `new`, or `revision-of:<id>` when the finding exists because of an earlier fix.
- `verdict` — free text: fix now or document, and how big the fix is.

**Reviewers do not write our vocabulary.** Subagents report `high`/`medium`/`low`/`info` and
categories like `bug` or `style`. `--normalize` maps those onto the schema and lists each value it
changed in its output; anything it does not recognise still fails, so nothing is guessed.

**One findings file per round.** Recording replaces the round's findings — it does not append — so
a second file for the same round silently discards the first. Merge them before recording.

### respond.py — Record Resolutions

```bash
# Mark findings as resolved
python scripts/respond.py --state .review-state.json --resolve F1=fixed F2=disputed F3=accepted

# Disputed findings require rationale (prompted interactively or via --rationale)
python scripts/respond.py --state .review-state.json --resolve F2=disputed --rationale "F2:Rate limiting is handled at the LB layer"
```

Dispositions: `fixed`, `disputed`, `accepted` (accept-risk)

### promote.py — Convert Findings to Tracked Issues (optional)

After the review loop converges (or hits max rounds), you can promote findings
into docs/reviews/ markdown files for long-term tracking. This integrates with
the `docs-issues` skill for export to GitHub/GitLab/todo.md.

```bash
# Auto-classify by category (security/correctness/edge-case→bug, others→debt)
python scripts/promote.py --state .review-state.json --output docs/reviews/

# Explicit classification per finding
python scripts/promote.py --state .review-state.json --output docs/reviews/ \
    --classify F1=bug F2=feature F3=debt F4=question

# Skip nits and disputed findings (default behavior)
python scripts/promote.py --state .review-state.json --output docs/reviews/ \
    --skip nit,disputed

# Preview without writing
python scripts/promote.py --state .review-state.json --output docs/reviews/ --dry-run
```

Promoted findings are marked `promoted: true` in the state file, so re-running
is idempotent. Each finding becomes one markdown file in
`docs/reviews/{kind}s/{date}-{slug}.md` with full schema (see `docs-issues` skill).

## Lineage: noticing a review that is circling

Tag each finding `new` or `revision-of:<id>`. `loop.py summary` reports `by_lineage` and
`lineage_by_round`, and adds a `warning` when the findings after round 1 are mostly descendants of
earlier fixes. That is the point to stop fixing and ask the user whether the remaining ones are
worth it — each fix in such a chain looks reasonable on its own.

## Briefing a separate reviewer

A reviewer you delegate to knows only what the brief says. Use
[`assets/templates/reviewer-brief.md`](assets/templates/reviewer-brief.md); the parts that matter:

- **Read only.** It edits nothing, commits nothing, runs no gates.
- **What the change does**, in a few bullets, and the exact diff command.
- **The specific seams to attack** — concurrency, edge values, state shared across modules, what a
  later version could break, what a downstream consumer relies on. Not "find bugs".
- **Check against the code, not the design docs.** Design notes drift, and a reviewer that checks
  the notes reports things that are not true of the code. The one exception is a frozen interface
  whose reference is the authority: there the document is right and the code is the bug.
- **Confirm or refute** anything the builder reported as a bug, with a fix-or-document verdict.
- **Findings as JSON** in the schema above, plus one line per finding in the reply.

The reviewer's findings are still proposals: they come back through the triage gate above.

## Presenting findings

One table, most severe first, so each row can be answered with a word:

| # | Kind | Finding | Recommendation |
|---|---|---|---|
| F1 | major · real | carry leaks between the two additions; trap misses every 256th byte | fix, ~3 lines |
| F2 | minor · contrived | overflow at 2^31 entries | accept |

End with exactly what the user can say ("say 'as recommended' and I'll fix F1 and record F2 as
accepted"). If a recommendation is not a single option, "as recommended" does not answer it — ask.

## Adversarial Perspectives

Pick the one or two that fit the change — this is a menu, not a cycle. The pedantic pass is for
when the user asks for it; style findings on a behaviour change bury the ones that matter. (Prompt
template: `assets/templates/review-prompt.md`.)

| Perspective | Focus |
|---|---|
| Attacker | Injection, auth bypass, data exfiltration, privilege escalation |
| Skeptical User | Error handling, edge cases, misleading behavior, data loss |
| Future Maintainer | Readability, coupling, hidden assumptions, missing docs |
| Ops Engineer | Failure modes, resource leaks, observability, deployment risks |
| Pedantic Reviewer | Naming, consistency, dead code, style violations |

## Agent Instructions

When performing an adversarial review:

0. **Decide whether a review is warranted at all** (*How much review*, above)
1. **Initialize** the loop state with `loop.py init`
2. **Read** the target artifact thoroughly — the code itself, not a description of it
3. **Adopt** the one or two adversarial perspectives that fit the change
4. **Generate** findings as structured JSON (use the schema above), each tagged with its realism
5. **Record** findings with `review.py`
6. **Present** findings to the user in a readable format (table or list)
7. **STOP and wait** for a disposition on each (fix, dispute, or accept). Writing a fix for an
   un-triaged finding is the single most expensive mistake this skill exists to prevent — see
   *The triage gate* above. Never mark everything `fixed` at the end as bookkeeping.
8. **Record** responses with `respond.py`
9. **Advance** with `loop.py next` — if "continue", re-review focusing on:
   - Disputed findings (re-evaluate with the user's rationale)
   - Fixed code (verify the fix, check for regressions)
   - New issues introduced by fixes
10. **Summarize** when converged or at max rounds

## Dependencies

Python 3.6+ (standard library only)
