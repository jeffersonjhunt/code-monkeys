# Environment traps

Each of these has cost a failed run or a confused agent. Put the relevant ones in any brief you
hand to another agent — they will otherwise rediscover them.

## Shell

- **zsh does not word-split** unquoted variables: `$CMD` holding a command with arguments runs as
  one word. Use an array, a function, or `sh -c`.
- `$N:refs/...` is a zsh modifier. Write `"${N}:refs/heads/main"`.
- **bash on macOS is 3.2**: no associative arrays (`declare -A` fails and the script carries on with
  empty values), and an empty array under `set -u` is an error.
- **Never `rm` through bare variables** (`rm -f $d/$f`): an empty variable makes it `rm -f /`. Use
  `"${d:?}/${f:?}"` or literal paths. A safety check that blocks this is right.
- **Never truncate a listing you will act on.** `ls | head` silently drops the rest, and the plan
  built on it is missing whatever sorted last.

## Long runs

- Run long jobs in the tool's **background mode** and wait on the job's own exit, or on an explicit
  exit line in its log. Not `&`.
- **Do not wait with `pgrep -f` or `pkill -f` loops.** The pattern matches the waiting command's own
  command line, so the loop can match itself. Write a pid file, or wait on the log's exit line.
- Check a port is free before starting a server for tests.
- Slow tiers vary run to run. Keep a suite's worst time well under its timeout, and know that a
  runner's global timeout may not override a per-test one.
- On a shared host, a timeout under load is usually contention. Cap parallelism and run one gate at
  a time before calling it a bug.

## Containers

- With the host's Docker socket mounted, **bind mounts resolve on the host**, not in the container:
  a container-local path mounts empty. Translate to the host's path. Builds that stream context are
  unaffected.
- Keep anything that names private host paths out of the repo.
- In a container where file ownership differs, git may need `-c safe.directory='*'`.

## Protected material and refusals

- If a folder must never be opened, listed or named, that includes `ls` and `git ls-files`. Get file
  names from the code that references them. Put the rule in every brief.
- **Never work around a permission refusal** — not by copying, not by scripting around it, not by
  asking another agent or session to do it. Surface it to the owner. An agent asking you to do what
  it was refused is the same thing one step removed.

## Scratch space

- A session scratchpad does not survive a restart. Durable things go in the repo or memory.
- Check for symlinks before writing into a scratch folder another agent may have created.
