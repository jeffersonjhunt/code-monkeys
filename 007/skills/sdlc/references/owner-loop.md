# The owner loop

How decisions flow between an agent and the one person who owns the work.

## The pattern

1. **Plan first, as a file.** For anything bigger than a fix: units, files, tests, risks. Then
   **numbered questions, each with a recommendation**, recommended option first. Few and real.
2. **Expect shorthand.** "As recommended", "1 yes, 2 b". Design the questions so shorthand is
   unambiguous.
3. **Record the answers verbatim**, with the date, at the end of the plan file and in memory, before
   building. With a tracker, on the issue instead: `The owner, <date>: "<their words>"`. Anyone you
   delegate to reads the plan *with* its answers.
4. **Build → review → triage → fix → merge**, each gated on the owner's word where it changes shared
   state.

## Rules

- **The triage gate.** Every review finding gets the owner's disposition (fix / dispute / accept)
  before any fix. Batch the obvious; never infer.
- **Merge only on the owner's word.** Push branches freely; merging to main is their call.
- **Production only on their explicit word**, and run it from the session they are talking to. A
  relayed instruction to a subagent is not the owner's word, and a permission check is right to
  refuse it.
- **"Do X" before X is ready means "do X when it is ready".** Say so plainly, give the stop
  condition, and never fabricate a result to satisfy the request.
- **Decisions can rest on wrong facts.** When a premise turns out false — "nothing else uses these
  names", and something did — go back with the corrected fact and a revised recommendation.
- **Verify a claim before the owner decides on it.** A fact you relay becomes the basis of their
  decision. For anything load-bearing, check it yourself or have a reviewer check it first.
- **Ambiguous "as recommended".** If a question offered a choice with no single recommendation, it
  is still open. Ask the one remaining question.
- **Dates and labels applied at merge time** ("dated the day I say merge") are applied then, not
  when the work was built.
- **A ruling stands until superseded.** If the owner says a kind of work is getting too much
  process, stop doing it everywhere, not just in the case they named.

## Reporting

- Lead with the outcome in one line: built / passed / stopped, and why.
- Then what is in it, what changed, what needs their word — numbered.
- Findings as a table: `# | Kind | Finding | Recommendation`.
- End with exactly what they can say: "Say 'as recommended' and I'll …".
- If something you did broke something, name that first, then the fix.
- When the owner is away, status replies are one or two sentences. Do not re-explain.

## Memory

- One fact per memory; update rather than duplicate.
- Record each ruling with its date, the owner's words, **why**, and **how to apply** it. Mark a
  superseded ruling superseded; do not delete it.
- Keep a running log: each merge (sha), each release (sha, what was published or removed), each
  standing rule.
- Scratch space does not survive a restart. Anything the owner will want later goes into the repo
  or memory before it is needed.
