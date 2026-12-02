# Changelog — review-adversarial

## [1.2.0] - 2026-12-01

Folded in the review lessons from a weeks-long multi-agent campaign.

- **Proportion.** New "How much review" section: none for content-only changes, one round for
  behaviour code, a second only when a fix drew real findings, and plan review for large or
  permanent work. `loop.py init --max-rounds` now defaults to **2** (was 3).
- **Optional finding fields** `realism` (real / guard / contrived), `lineage` (`new` or
  `revision-of:<id>`) and `verdict`, validated when present.
- **`review.py --normalize`** maps the vocabulary reviewers actually write (severity
  high/medium/low/info, category bug/style/docs/…) onto the schema and reports each change;
  unknown values still fail. Without the flag, the error says when `--normalize` would have helped.
- **`loop.py summary`** reports `by_realism`, `by_lineage` and `lineage_by_round`, and warns when
  later rounds are mostly descendants of earlier fixes (a circling review).
- `review.py` refuses duplicate ids within a round, and re-recording a round no longer double
  counts `total_findings`.
- New `assets/templates/reviewer-brief.md` for delegating a review: read-only, the seams to
  attack, check against the code rather than the design docs, confirm-or-refute, JSON out.
- Perspectives are a menu, not a cycle; the pedantic pass is opt-in.

## [1.1.0] - 2026-09-07

- **Triage gate at steps 4-6.** A finding is a proposal, not a work order: nothing is
  implemented before the user dispositions it as fix / dispute / accept. The steps existed but
  read as advice and were easy to skip; the gate now states the rule, the three dispositions, and
  the real cost of skipping it. Applies to findings from a subagent and to your own.
- Agent Instructions step 7 strengthened to STOP-and-wait, and to forbid marking everything
  `fixed` at the end as bookkeeping.
