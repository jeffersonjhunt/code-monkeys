# Release: staging, observe, rollback drill, production

For a lifecycle of class `release` — whether it ships one branch or, under `release.model: train`,
a batch of merged ones. This sequence held up through about fifteen releases of one project; the
names of the steps matter more than the tools.

## The sequence

0. **Acceptance first** (`release.acceptance: required`, the default with a tracker): before any of
   the steps below, the owner uses a build of what the release carries — from `main`, with a
   pre-release version and its own build number, and a short list of what to try — and says it is
   accepted. What they find is fixed on `main` and a new build goes out. Nothing below starts until
   then. (That is the train's order. In the branch model the change is not on `main` until it
   merges, so the owner uses the branch's build at step 7, and accepts it before step 9.) See [`coordination.md`](coordination.md#acceptance-first).
1. **Decisions file first.** One page: the source sha, which test tier and why, what assets change,
   the rollback target, what happens at production. The owner approves this, not a conversation.
2. **The tier.** Quick, unless core code changed since the last slow tier (see `testing.md`).
3. **Build the release assets as drafts**, each checked by something that exercises what it is for.
   Keep a local copy of whatever a draft replaces.
4. **Put the build on a release branch**; commit; push the branch; do not merge it.
5. **Scan the built output** for anything that must not ship. Known harmless hits are listed;
   anything new stops the release.
6. **Staging**: deploy the pinned build, invalidate caches, check the served version marker.
7. **Observe** against staging — a smoke run for a small release, the full run when the code moved.
8. **Rollback drill**: deploy the previous build and run **its own** smoke suite (from a worktree at
   the old sha — the new suite fails on the old build), then go forward again. Once proven against a
   given old build, do not repeat it the same day.
9. **Production only on the owner's explicit word**, run from the main session. Smoke on production;
   publish drafts; retire what was replaced (copy kept); merge the release branch (by a pull request
   the owner merges, with `merge.via: pull-request`); tag the release commit (annotated) if it is a
   milestone.
10. **Record it**: shas, asset hashes and sizes, what was published and removed.

## Stopping cleanly, and resuming

When a bug turns up mid-release: stop at the next safe point, leave staging on a known build (the
drill's old build is fine), release the gate lock, keep worktrees and drafts, and report exactly
what has been built, uploaded, synced and pushed.

Then **resume with only the steps the fix touches**. Do not re-run the tier, the drill or the full
end-to-end run. Restarting a whole release for a two-line content fix is the most expensive mistake
in this file.

## Traps (worked examples — check whether your tools share them)

- **Sync tools that skip same-size or older files.** Rolling back by syncing an older build left
  new assets deleted and old pages unchanged: a broken site. Force every file to transfer
  (`touch` them first) — especially for rollbacks.
- **CDN path rewriting** can treat an extensionless file as a directory. Give the version marker an
  extension.
- **Look up exact object names before deleting.** A wrong metadata name made a "remove" silently do
  nothing while the object it described was deleted, leaving an orphan entry.
- **A draft that replaces an item in place** can hide the published one until it is published. Tell
  the owner before it happens.
- **A release shares the host with builds.** Hold the gate lock through the tier and the staging run.
- **The scratch folder for a release does not survive a restart.** The decisions file and the record
  go somewhere durable.
