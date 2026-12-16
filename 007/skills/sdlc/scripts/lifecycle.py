#!/usr/bin/env python3
"""Lifecycle state and transitions for the sdlc skill.

You do the work; this holds the state and refuses invalid transitions, so a skipped phase is a
visible decision rather than a silent omission.

Two choices at `init`: the TIER says which phases apply, the CLASS (content / behaviour / interface /
release) says how much testing and review happens inside them.

With a tracker (`tracker:` in the sdlc block, references/coordination.md) the lifecycle also carries
its issue, its pull request, the merge commit and the owner's acceptance, and refuses to go on
without them where they are due.

Exit 0 = ok, 1 = refused or user error, 2 = missing state.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sdlc_config as cfg  # noqa: E402

# Resolved lazily against the REPO ROOT, not cwd — see sdlc_config.default_state_path. An explicit
# --state is still taken exactly as given, so it stays the escape hatch for tests and odd layouts.
DEFAULT_STATE = None


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_state(path: Path) -> dict:
    if not path.is_file():
        print(
            f"lifecycle: no state at {path}. Run `lifecycle.py init` first.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return json.loads(path.read_text())


def save_state(path: Path, state: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n")
    tmp.replace(path)  # atomic; a half-written state file would be worse than none


def cmd_init(args: argparse.Namespace) -> int:
    conf = cfg.load()
    tiers = conf["tiers"]
    if args.tier not in tiers:
        print(
            f"lifecycle: unknown tier {args.tier!r}; known: {', '.join(sorted(tiers))}",
            file=sys.stderr,
        )
        return 1
    # A tier is a claim about risk. An unjustified claim is what this skill exists to prevent, so the
    # reason is required rather than encouraged.
    if not args.why.strip():
        print("lifecycle: --why must not be empty", file=sys.stderr)
        return 1

    base = list(tiers[args.tier])
    klass = args.klass or cfg.default_class(base)
    if klass not in cfg.CLASSES:
        print(
            f"lifecycle: unknown class {klass!r}; known: {', '.join(cfg.CLASSES)}",
            file=sys.stderr,
        )
        return 1
    # A tier that has no verify phase BY DESIGN (trivial) cannot carry work that needs verifying.
    # A project that removed verify from a tier that normally has it (`phases.verify: skip`) made
    # that call on purpose; refusing its ordinary `--tier standard --class behaviour` would only
    # push it to mislabel the work.
    by_design = "verify" not in cfg.DEFAULT_TIERS.get(args.tier, base)
    if "verify" not in base and by_design and klass != "content":
        print(
            f"lifecycle: tier {args.tier!r} has no verify phase, so it cannot carry class "
            f"{klass!r}. Use a tier that verifies (undeployed, standard or campaign).",
            file=sys.stderr,
        )
        return 1
    # The cheap misclassification is calling behaviour "content" (or "release"): it switches off
    # the guard gate and the review round. It cannot be refused — a demo fix that ships really is
    # standard-tier content — so it must be JUSTIFIED, the same way the tier is, and the reason is
    # shown wherever the class is.
    class_why = (args.class_why or "").strip()
    lighter = "verify" in base and klass not in cfg.NEGATIVE_CLASSES
    if lighter and not class_why:
        print(
            f"lifecycle: class {klass!r} on tier {args.tier!r} skips the guard gate that this "
            f"tier's work normally gets.\n"
            f"  Say why it is {klass} and not behaviour: --class-why \"...\"",
            file=sys.stderr,
        )
        return 1

    required = list(base)
    problems = list(conf["override_problems"])
    # Release train: an ordinary change does not deploy on its own — it merges after verify and
    # review, and a later `release`-class lifecycle carries the batch through deploy and observe.
    # The rule that nothing merges un-observed still holds; it is the release that observes.
    release_model = conf["release_model"]
    if release_model == "train" and klass != "release":
        for phase in ("deploy", "observe"):
            if phase not in required:
                continue
            # An explicit `phases.<phase>: required` is the more specific statement, so it wins —
            # and the disagreement is reported rather than settled silently.
            if conf["overrides"].get(f"phases.{phase}") == "required":
                problems.append(
                    f"release.model=train would drop {phase!r}, but phases.{phase}: required "
                    f"keeps it — remove one of the two"
                )
                continue
            required.remove(phase)
    # A release is the lifecycle that observes on behalf of everything it carries. One that cannot
    # deploy or observe is not a release, whatever the tier or the overrides say.
    if klass == "release":
        missing = [p for p in ("deploy", "observe") if p not in required]
        if missing:
            print(
                f"lifecycle: class 'release' needs deploy and observe, but tier {args.tier!r} "
                f"does not require: {', '.join(missing)}. Use --tier standard or campaign.",
                file=sys.stderr,
            )
            return 1
    if args.tier == "campaign" and cfg.CAMPAIGN_REQUIRES_SURVEY:
        required = ["survey"] + required

    # The coordination pattern: with a tracker, every piece of work is an issue first. A lifecycle
    # with no issue is work nobody can see on the board, which is what the tracker is for.
    issue = (args.issue or "").strip()
    if conf["tracker"] != "none" and not issue:
        print(
            f"lifecycle: this project tracks work in {conf['tracker']} (tracker: in the sdlc "
            f"block), so a lifecycle names its issue: --issue <number or repo#number>.\n"
            f"  File the issue first if there is none.",
            file=sys.stderr,
        )
        return 1
    # Acceptance applies to what ships to users: a lifecycle that deploys. Under a release train an
    # ordinary change does not deploy, and the release that carries it is the one accepted.
    needs_acceptance = conf["acceptance"] == "required" and "deploy" in required
    # The pull request is recorded at land and the merge at release; a lifecycle without one of them
    # would finish without ever recording what the project requires. Reported, not refused: the
    # project chose the phases, and the conflict is in its settings.
    if conf["merge_via"] == "pull-request":
        for phase, what in (("land", "the pull request (--pr)"),
                            ("release", "the merge commit (--merge-commit)")):
            if phase not in required:
                problems.append(f"merge.via: pull-request records {what} at {phase!r}, which "
                                f"this lifecycle skips — it will finish without it")
    if needs_acceptance and "release" not in required:
        problems.append("release.acceptance: required is checked at 'release', which this "
                        "lifecycle skips — it will finish without the owner's acceptance")

    state = {
        "task": args.task,
        "tier": args.tier,
        "class": klass,
        "class_why": class_why,
        "dial": cfg.CLASSES[klass],
        "why": args.why,
        "issue": issue,
        "needs_acceptance": needs_acceptance,
        "required_phases": required,
        "completed": [],
        "evidence": {},
        "started": now(),
        "config": {
            "claude_md": conf["claude_md"],
            "overrides": conf["overrides"],
            "override_problems": problems,
            "merge_by": conf["merge_by"],
            "require_negative": conf["require_negative"],
            "release_model": release_model,
            "tracker": conf["tracker"],
            "merge_via": conf["merge_via"],
            "acceptance": conf["acceptance"],
            "roles": conf["roles"],
        },
    }
    save_state(Path(args.state), state)
    print(json.dumps({"initialized": True, **state}, indent=2))
    for p in problems:
        print(f"lifecycle: override problem: {p}", file=sys.stderr)
    return 0


def cmd_advance(args: argparse.Namespace) -> int:
    path = Path(args.state)
    state = load_state(path)
    phase = args.phase
    required = state["required_phases"]

    if phase not in required:
        print(
            f"lifecycle: {phase!r} is not required for tier {state['tier']!r} "
            f"(required: {', '.join(required)})",
            file=sys.stderr,
        )
        return 1
    if phase in state["completed"]:
        print(f"lifecycle: {phase!r} already completed", file=sys.stderr)
        return 1

    # Ordering: everything required BEFORE this phase must be done. This is what refuses `land`
    # before `verify` — not a special case, just the ordering rule applied.
    idx = required.index(phase)
    missing = [p for p in required[:idx] if p not in state["completed"]]
    if missing:
        print(
            f"lifecycle: refusing {phase!r} — not done yet: {', '.join(missing)}",
            file=sys.stderr,
        )
        return 1

    if not args.evidence.strip():
        print("lifecycle: --evidence must not be empty", file=sys.stderr)
        return 1

    # The coordination flags each belong to one phase; given anywhere else they would be recorded
    # against the wrong step, so they are refused rather than quietly kept.
    pr = (args.pr or "").strip()
    merge_commit = (args.merge_commit or "").strip()
    accepted = (args.accepted or "").strip()
    # --accepted is the exception: the owner accepts whenever they have used the build (a build of
    # main before a train's release is prepared, or the branch's running build), so it is recorded
    # at whatever phase that happens; `release` only checks that it has been.
    for flag, value, home in (("--pr", pr, "land"), ("--merge-commit", merge_commit, "release")):
        if value and phase != home:
            print(f"lifecycle: {flag} only applies to the {home} phase", file=sys.stderr)
            return 1
    # State written before 1.4 has none of these settings: it behaves as it did.
    via_pr = state["config"].get("merge_via", "direct") == "pull-request"
    if phase == "land" and via_pr and not pr:
        print(
            "lifecycle: refusing land — this project merges by pull request (merge.via).\n"
            "  Push the branch, open the pull request (it closes the issue), and record it: --pr <number>.",
            file=sys.stderr,
        )
        return 1
    if phase == "release":
        if state.get("needs_acceptance") and not (accepted or state.get("accepted")):
            print(
                "lifecycle: refusing release — the owner has not accepted it (release.acceptance).\n"
                "  Put the build in front of the owner, then record their words and the date, on\n"
                "  any phase: --accepted \"<the owner's words>, <date>\".",
                file=sys.stderr,
            )
            return 1
        if via_pr and not merge_commit:
            print(
                "lifecycle: refusing release — the owner merges the pull request (merge.via).\n"
                "  Once it is merged, check the branch is in main and record it: --merge-commit <sha>.",
                file=sys.stderr,
            )
            return 1

    # The verify phase is the one that fails silently, so its evidence must at least CLAIM a negative
    # test. This checks that the claim was made and attributed, not that it is true — but an absent
    # claim is caught, and a false one is attributable.
    #
    # Scoped by class: only behaviour and interface work can add a guard worth proving, and only when
    # it actually added one. Demanding a negative test for a doc fix or a demo program is how a
    # five-minute change grows a worthless test and a mutant run; `--no-new-guard` is the honest
    # answer when the change is covered by tests that already exist.
    klass = state.get("class") or cfg.default_class(required)
    needs_negative = (
        phase == "verify"
        and state["config"].get("require_negative", True)
        and klass in cfg.NEGATIVE_CLASSES
    )
    if getattr(args, "no_new_guard", False) and phase != "verify":
        print("lifecycle: --no-new-guard only applies to the verify phase", file=sys.stderr)
        return 1
    if needs_negative and not args.no_new_guard:
        words = args.evidence.lower()
        if not any(w in words for w in ("negative", "fails", "failed", "refuse", "control")):
            print(
                "lifecycle: refusing verify — evidence does not mention a negative test.\n"
                "  If this change ADDED a guard: prove it can fail (break the thing deliberately),\n"
                "  then record that here.\n"
                "  If it added none (existing tests cover it): pass --no-new-guard.\n"
                "  Override with verify.require_negative: false in CLAUDE.md if truly N/A.",
                file=sys.stderr,
            )
            return 1

    state["completed"].append(phase)
    state["evidence"][phase] = {"text": args.evidence, "at": now()}
    if phase == "verify" and getattr(args, "no_new_guard", False):
        state["evidence"][phase]["no_new_guard"] = True
    if pr:
        state["pr"] = pr
    if merge_commit:
        state["merge_commit"] = merge_commit
    if accepted:
        state["accepted"] = {"words": accepted, "at": now()}
    save_state(path, state)
    remaining = [p for p in required if p not in state["completed"]]
    print(
        json.dumps(
            {"advanced": phase, "completed": state["completed"], "remaining": remaining},
            indent=2,
        )
    )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    state = load_state(Path(args.state))
    required = state["required_phases"]
    remaining = [p for p in required if p not in state["completed"]]
    out = {
        "task": state["task"],
        "tier": state["tier"],
        "class": state.get("class") or cfg.default_class(required),
        "class_why": state.get("class_why", ""),
        "dial": state.get("dial") or cfg.CLASSES[cfg.default_class(required)],
        "why": state["why"],
        # True when verify was advanced with --no-new-guard: the negative test was waived, not run.
        "verify_no_new_guard": bool(state["evidence"].get("verify", {}).get("no_new_guard")),
        "release_model": state["config"].get("release_model", "branch"),
        "completed": state["completed"],
        "remaining": remaining,
        "done": not remaining,
        "merge_by": state["config"].get("merge_by", "host"),
        "tracker": state["config"].get("tracker", "none"),
        "merge_via": state["config"].get("merge_via", "direct"),
        "issue": state.get("issue", ""),
        "pr": state.get("pr", ""),
        "merge_commit": state.get("merge_commit", ""),
        "needs_acceptance": bool(state.get("needs_acceptance")),
        "accepted": state.get("accepted"),
        "overrides_from": state["config"].get("claude_md"),
        "overrides": state["config"].get("overrides", {}),
        "override_problems": state["config"].get("override_problems", []),
        "state_file": str(Path(args.state).resolve()),
    }
    print(json.dumps(out, indent=2))
    return 0


def cmd_summary(args: argparse.Namespace) -> int:
    state = load_state(Path(args.state))
    required = state["required_phases"]
    remaining = [p for p in required if p not in state["completed"]]
    print(f"task:  {state['task']}")
    print(f"tier:  {state['tier']}  ({state['why']})")
    klass = state.get("class") or cfg.default_class(required)
    dial = state.get("dial") or cfg.CLASSES[klass]
    class_why = state.get("class_why", "")
    print(f"class: {klass}" + (f"  ({class_why})" if class_why else ""))
    print(f"  testing: {dial['testing']}")
    print(f"  review:  {dial['review']}")
    parts = [f"{label}: {state[key]}" for key, label in
             (("issue", "issue"), ("pr", "pull request"), ("merge_commit", "merged"))
             if state.get(key)]
    if parts:
        print("  ".join(parts))
    if state.get("needs_acceptance"):
        acc = state.get("accepted")
        print("acceptance: " + (f"{acc['words']}" if acc else "due before release — the owner uses it first"))
    for p in required:
        done = p in state["completed"]
        mark = "x" if done else " "
        ev = state["evidence"].get(p, {}).get("text", "")
        # A waived negative test must not read like one that was run.
        if state["evidence"].get(p, {}).get("no_new_guard"):
            ev += "  [no new guard — negative test waived]"
        print(f"  [{mark}] {p}{': ' + ev if ev else ''}")
    host_merges = state["config"].get("merge_by", "host") == "host"
    via_pr = state["config"].get("merge_via", "direct") == "pull-request"
    if remaining:
        print(f"INCOMPLETE — remaining: {', '.join(remaining)}")
        # Name the NEXT thing, not just the set. "release" outstanding after a clean observe is a
        # decision waiting on a person; "deploy" outstanding means nothing has been proven yet.
        nxt = remaining[0]
        if nxt == "release":
            # Only claim what this lifecycle actually did: `undeployed` work and a change riding a
            # release train reach `release` without ever being deployed, and overrides can require
            # one of deploy/observe without the other.
            deployed, observed = "deploy" in required, "observe" in required
            if deployed and observed:
                done_so_far = "Deployed and observed."
            elif deployed:
                done_so_far = "Deployed, but this lifecycle does not observe it."
            elif observed:
                done_so_far = "Observed, but this lifecycle did not deploy it."
            else:
                done_so_far = ("Not deployed by this lifecycle (nothing to deploy, or a later "
                               "release carries it).")
            if state.get("needs_acceptance") and not state.get("accepted"):
                done_so_far += " The owner's acceptance comes first."
            if via_pr:
                print(done_so_far + " The owner merges the pull request; then record the merge "
                      "commit.")
            else:
                print(done_so_far + " The merge is the remaining step"
                      + (" — the host makes that call." if host_merges else "."))
        elif nxt in ("deploy", "observe"):
            print("Not proven on real hardware yet. Deploy the BRANCH sha and observe before merging.")
        elif via_pr:
            print("Do not merge. Push the branch, open the pull request and report.")
        elif host_merges:
            print("Do not merge. Push the branch and report.")
        return 1
    print("all required phases complete")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--state",
        default=None,
        help="state file (default: .sdlc-state.json at the repo root)",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="start a lifecycle")
    p.add_argument("--tier", required=True, help="trivial | undeployed | standard | campaign")
    p.add_argument(
        "--class",
        dest="klass",
        default=None,
        help="content | behaviour | interface | release — how much testing and review the change "
             "gets (default: behaviour if the tier has a verify phase, else content)",
    )
    p.add_argument(
        "--class-why",
        default="",
        help="required when the class is lighter than the tier's default (content or release on "
             "a tier that verifies): why this is not behaviour",
    )
    p.add_argument("--task", required=True, help="what you are doing")
    p.add_argument("--why", required=True, help="why that tier is the right one")
    p.add_argument(
        "--issue",
        default="",
        help="the tracker's issue for this work (required when the sdlc block sets tracker)",
    )
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("advance", help="record a completed phase")
    p.add_argument("phase")
    p.add_argument("--evidence", required=True, help="what you actually did")
    p.add_argument(
        "--no-new-guard",
        action="store_true",
        help="verify only: this change added no guard test, so there is no check to prove can fail",
    )
    p.add_argument("--pr", default="", help="land only: the pull request opened for the branch")
    p.add_argument(
        "--merge-commit",
        default="",
        help="release only: the merge commit on main, once the owner has merged the pull request",
    )
    p.add_argument(
        "--accepted",
        default="",
        help="any phase: the owner's acceptance, in their words, with the date (release needs it "
             "when release.acceptance is required and the lifecycle deploys)",
    )
    p.set_defaults(func=cmd_advance)

    p = sub.add_parser("status", help="machine-readable state")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("summary", help="human-readable checklist; non-zero if incomplete")
    p.set_defaults(func=cmd_summary)

    args = ap.parse_args()
    if args.state is None:
        args.state = str(cfg.default_state_path())
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
