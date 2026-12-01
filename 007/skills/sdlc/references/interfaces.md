# Interfaces and versioning

For work of class `interface`: anything another program, repo or person builds against.

## Free before 1.0, grow-only after

- **Before 1.0**, interfaces change freely. Producer and consumers ship together, so no version
  gates, no compatibility shims, no support for superseded builds. Name each change in its commit
  and raise the interface version; versions are reported, never checked.
- **From 1.0**, interfaces only grow. An addition comes with a version raise and a reference entry.
  Existing calls keep their numbers, arguments, results, layouts and meaning. Anything that would
  break a caller goes to the owner before any code. Callers may test `>=` a version to use an
  addition, never refuse a newer one. Reserved bits: write 0, ignore what comes back. A longer
  answer is a new operation, not a longer block.

## Audit before the freeze

A dedicated audit — a table of every interface item: what the code does, what the reference says,
what was intended — is worth its cost. One found about forty issues: undocumented numbers, stale
claims, values masked instead of refused, internal state exposed in public headers. Fix them in a
few reviewed branches (code, then stateful libraries, then the reference). Review the audit's plan
before running it.

## After the freeze, the reference is the authority

- Before: trust the code; a wrong document is a bug in the document.
- After, for the frozen interfaces: the reference is right and the code gets fixed. Write both
  halves into the project's agent instructions, with the same named exceptions (internals, private
  headers, timing).
- So the reference must be complete and checked **before** the freeze. Guards that make that
  checkable: every exported call has an entry; every public name appears in the reference; the
  reference states the current interface version and a check compares it to the source.
- Writing the reference finds real bugs. Decide fix-or-freeze for each before 1.0: making a call do
  what its entry says is a fix, not a change.

## Downstream consumers

A consumer that builds against your headers with no pin will break on a change no gate of yours
runs. Real case: adding one name to a shared header collided with a downstream app's private
definition and broke its build; nothing in the producer's gate built the app.

- **Before adding a name to anything shared, search the known consumers for it.**
- **Before moving or hiding an "internal" name, search every consumer.** If someone else's repo uses
  it, document it as interface rather than break them.
- Pin consumers by sha. Consider building key consumers in the producer's gate.
- **Do not tell the owner "nothing else uses this" until you have looked.** That sentence becomes
  the basis of their decision.
- A change another repo must follow: hand its owner an exact file:line list, and confirm from their
  commits, read-only, that it landed.
