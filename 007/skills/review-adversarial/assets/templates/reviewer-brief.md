# Reviewer Brief Template

Fill in the braces and hand the whole thing to a fresh reviewer. It knows nothing you do not write
here.

---

You are reviewing a change. **You are read-only: edit nothing, commit nothing, run no test gates.**

## The change

- **Repository / worktree**: {absolute path}
- **Branch**: {branch}, based on {base sha}
- **See it with**: `git -C {path} diff {base sha}...{branch}`
- **What it does**:
  - {bullet}
  - {bullet}

## What to attack

Look hardest at these seams — they are where this change is most likely to be wrong:

- {e.g. the carry between the two additions in `add16`}
- {e.g. state shared between the loader and the overlay that gets swapped out}
- {e.g. what a caller built against the previous version still relies on}

General things worth a look where they apply: concurrency, edge values (0, 1, max, wraparound),
state shared across modules, error paths, what a later version could break, what a downstream
consumer relies on.

## Rules

1. **Check against the code, not the design docs.** Notes and comments drift. If a document and
   the code disagree, the code is what ships{; exception: {frozen reference} is the authority, and
   there the code is the bug}.
2. **Confirm or refute** each of these, with a fix-or-document verdict:
   - {a bug or doubt the builder reported, or "none"}
3. Classify every finding `real` / `guard` / `contrived`. Keep contrived few; do not pad.
4. Do not report style unless it hides a defect.

## What to send back

1. A JSON file at {path for findings JSON}: an array of objects with `id`, `severity`
   (critical / major / minor / nit), `category` (security / correctness / performance / clarity /
   maintainability / edge-case), `location` (file:line), `description`, `suggestion`, `realism`,
   `lineage` (`new`, or `revision-of:<id>`), `verdict` (fix now or document; size of the fix).
2. In your reply: one line per finding — id, severity, realism, the finding in a clause.
3. If you found nothing real, say so plainly. An empty review is a valid result.
