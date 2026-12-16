# Coordination: a tracker, agent accounts, pull requests and acceptance first

How the work is run when a project keeps it in a forge's tracker (Gitea, GitHub or GitLab) and more
than one agent works on it. It switches on with `tracker:` in the project's sdlc block
([`overrides.md`](overrides.md)); a project that doesn't set it works as the rest of this skill says.

The pattern came from a set of ten repositories run by one owner, one coordinating agent and
several builder agents. Before it, plans, decisions and the backlog lived in markdown files spread
across the repos, and the owner lost track of what was where. Moving them into the tracker, with
each agent working under its own account, fixed that.

## The tracker holds the work, the repo holds the code

- **Every piece of work is an issue** in the repository whose code it changes: its goal, what is in
  and out of scope, who it's assigned to, what it waits on (its dependencies) and its milestone
  (the release it belongs to). A long design is a wiki page, linked from its issue.
- **The owner's decisions are recorded on the issue**, quoted, with the date: `The owner,
  2026-12-16: "take all four recommendations"`. That is the record a later agent reads, so a
  decision is never re-asked.
- **The repository keeps what belongs with the code:** the code and its tests, the README and
  CHANGELOG, guides and references, specs and frozen interfaces, and the agents' instructions. No
  plans, no decision logs, no backlog files: those go stale the day they merge.
- **One board across the repositories**, with columns that say whose move it is:

  | column | meaning |
  |---|---|
  | Backlog | wanted, not planned for a release |
  | Next | planned, not started |
  | In progress | an agent is working on it (the assignee says which) |
  | Waiting on owner | a question, a mockup, a review or an acceptance is with the owner |
  | Ready to merge | its pull request is verified and waits for the owner's merge |
  | Done | merged (and released, if it ships) |

  Moving a card is part of the work, not an afterthought: the board is how the owner sees what is
  happening without asking.
- **Labels** say the kind (`kind/bug`, `kind/feature`, `kind/release`, ...) and the area. **Issue
  templates** in the repo (`.gitea/ISSUE_TEMPLATE/`, `.github/ISSUE_TEMPLATE/`) keep issues in one
  shape: goal, in scope, out of scope, decisions.

## Branches and pull requests

- **A branch names its issue:** `feat/123-short-name`, `fix/123-...`, `chore/123-...`, `docs/123-...`.
- **Its pull request closes it:** the body says `Closes #123` (or `Closes owner/repo#123` across
  repos), what changed, and the gate's result, quoted from its log.
- **`main` is protected; the owner merges**, as a merge commit (`merge.via: pull-request`). Agents
  push branches, never `main`. After the merge, the agent checks the branch's head is in `main`,
  removes its worktree, and moves the issue to Done.
- Branches are deleted by the owner, or by the forge on merge, never by an agent unasked.

## Agent accounts

- **Each role works as its own forge account** (`roles.coordinator`, `roles.builder`): commits,
  pushes, comments and pull requests are attributed to the agent that made them. Never the owner's
  SSH key or token: with it an agent could bypass the branch protection that makes the owner the
  merger.
- Push with the role's key for that command only (`GIT_SSH_COMMAND="ssh -i <role key> -o
  IdentitiesOnly=yes" git push ...`), not by changing a shared checkout's config: the owner pushes
  from those checkouts too.
- API tokens live in a private env file outside every repo, are loaded into the environment for the
  call, and are never printed, logged or put in a command line that is echoed.
- An account gets write access repository by repository, by the owner. Read-only access to another
  repo means read-only: ask for access rather than working around it.

## Coordinator and builders

One agent coordinates: it talks to the owner, plans, files and moves issues, briefs builders,
verifies their work and brings it to the owner. Builders build.

- **A brief stands alone.** The builder knows only what the brief says: the issue's number, the
  goal, what is already known or ruled out, the branch and worktree, the rules that apply, what not
  to touch, and what to report. Keep the standing rules in one file and append it to every brief.
- **A builder reports on its issue** as well as to the coordinator, so the record is in the tracker.
- **Verify, don't relay.** Before telling the owner something is ready, the coordinator reads the
  diff, the test logs (their result line and exit status, not a wrapper's exit code) and any
  artefact's checksums itself. For a new test, it checks the test fails on `main` without the change
  (in a scratch worktree at `main` with the test file brought over). A builder's summary is a claim
  until then.
- **Report to the owner plainly:** what changed, how it was tested, what a user would notice, one
  recommendation, and the question for approval last, in its own paragraph. Name things the way the
  owner reads them: "issue 84", "pull request 85", not a bare `#84` that could be either.
- **One gate at a time on a machine**, across all agents: a lock file names the holder.

## Acceptance first

`release.acceptance: required` (the default with a tracker): nothing that ships to users (a
lifecycle that deploys, or under a release train the release that carries the changes) is released
until the owner has used it and accepted it. Work that ships nothing is not asked.

- **Early, for anything new a user sees:** a new program, or a big change to one, goes to the owner
  at its first usable milestone, before later milestones are built on it. Mockups first for a new
  interactive interface: the owner picks from screens before anything is built.
- **The release's acceptance build:** under a release train (`release.model: train`), when
  everything for a release is on `main`, a build of `main`, as it is, goes to the owner with a short
  list of what to try. In the branch model a change reaches `main` only when it merges, so the
  build the owner uses is the branch's, once deployed. The coordinator runs it first, the way
  a user would (the real app, real input), so the owner's time goes on using it, not on finding what
  a test would.
- **What the owner finds is fixed on `main`** by ordinary branches, and a new acceptance build goes
  out. Until the owner says it is accepted, nothing is prepared: no release branch, no version, no
  release notes. The owner's words of acceptance go on the release's issue, quoted and dated.
- **Pre-release builds never carry a released version.** After a release, `main` moves to the next
  planned version marked as a pre-release (`2.7 beta build 48`), and each build handed to anyone
  gets its own build number, raised by a one-line change just before it is built. Two builds with one
  name are the same build. The release drops "beta" and takes the next number. Where a platform
  wants a numeric version (an app store), keep it numeric and put the pre-release label beside it.
- In the lifecycle: the acceptance is recorded on whichever phase the owner gives it
  (`--accepted "<the owner's words>, <date>"`): for a train's release lifecycle, before its
  preparing work lands; in the branch model, at or after `observe`. `release` is refused without
  it.

## Repositories that depend on each other

- **A pin** is a full commit hash of another repository's `main`, in a file of the repository that
  uses it; builds take the pinned source by that hash. A pin never points at a branch: the pinned
  branch merges first, then the pin moves, in its own pull request.
- A change in a shared component runs its dependants' suites at that commit before it is called
  ready (say which ones in the project's rules).

## In the lifecycle

| phase | with a tracker |
|---|---|
| intake | the issue exists (filed from the template) and is In progress, assigned; `init --issue` |
| plan | the plan, the numbered questions and the owner's answers are on the issue (or its wiki page) |
| isolate | a branch named for the issue, in its own worktree |
| land | the branch pushed and its pull request opened; the issue to Waiting on owner or Ready to merge; `advance land --pr` |
| release | the owner has accepted it (if it ships to users) and merged the pull request; the branch is in `main`; the issue is Done; `advance release --accepted ... --merge-commit ...` |

## forge.py

`scripts/forge.py` does the forge calls the coordinator makes many times a day, one way: file an
issue (labels and milestone by name, the card put in a column), comment, close, move a card, open a
pull request, and `pr show` for whether it is merged and by which commit, the `--merge-commit` that
`advance release` asks for. JSON on stdout: exit 1 when the forge refuses or the input is wrong; 2
when it is not set up, not supported or cannot be reached; 3 when an issue was filed or closed but
its card could not be placed. The JSON then still names the issue, so it is not filed twice.

- Gitea through its API, boards included; GitHub through `gh`, without boards. On GitHub the
  role's token goes to `gh` as `GH_TOKEN`; with none set, `gh` uses its own login.
- Its settings come from the environment, or from a private file with `--env`: `FORGE_URL`,
  `FORGE_OWNER`, `FORGE_PROJECT` (the board), `FORGE_INSECURE=1` for a self-signed certificate, and
  the token in `FORGE_TOKEN` or the variable `--token-var` names, so each role keeps its own. None
  of them belong in a repository: a host name is private too. The `--env` file wins over a
  variable already set, so a stale token in the shell can't stand in for the role named.
- The token is never printed: it is cut out of every error, a token holding a control character is
  refused before it is sent, and any unexpected failure is reported as JSON, not a traceback.
- A wrong label, milestone or column is refused before anything is filed, naming what exists.
  Labels are the repository's and its organisation's; milestones are the open ones.
- A card is added to the board only when the forge says the issue is not on it; any other refusal
  of the move is reported. `pr new` targets the repository's default branch unless `--base` says.

## What a project writes down

The sdlc block switches the pattern on and names the accounts. The project's own instructions file
says what is specific to it: the board's name, where tokens are kept (never the tokens), which
suites a shared component's change also runs, how an acceptance build is made and where it goes.

```markdown
<!-- sdlc:begin -->
tracker: gitea
roles.coordinator: claude-coord
roles.builder: claude-builder
<!-- sdlc:end -->
```
