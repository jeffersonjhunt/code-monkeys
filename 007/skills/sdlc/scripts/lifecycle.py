#!/usr/bin/env python3
"""Lifecycle state and transitions for the sdlc skill.

You do the work; this holds the state and refuses invalid transitions, so a skipped phase is a
visible decision rather than a silent omission.

Two choices at `init`: the TIER says which phases apply, the CLASS (content / behaviour / interface /
release) says how much testing and review happens inside them.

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

    klass = args.klass or cfg.default_class(args.tier)
    if klass not in cfg.CLASSES:
        print(
            f"lifecycle: unknown class {klass!r}; known: {', '.join(cfg.CLASSES)}",
            file=sys.stderr,
        )
        return 1
    # The cheap misclassification is the one to refuse: calling behaviour "content" skips its
    # testing and review. The other direction only costs time, and the owner can see it.
    if args.tier == "trivial" and klass != "content":
        print(
            f"lifecycle: tier 'trivial' has no verify or review, so it cannot carry class "
            f"{klass!r}. Use --tier undeployed or standard.",
            file=sys.stderr,
        )
        return 1

    required = list(tiers[args.tier])
    # Release train: an ordinary change does not deploy on its own — it merges after verify and
    # review, and a later `release`-class lifecycle carries the batch through deploy and observe.
    # The rule that nothing merges un-observed still holds; it is the release that observes.
    release_model = conf["release_model"]
    if release_model == "train" and klass != "release":
        required = [p for p in required if p not in ("deploy", "observe")]
    if args.tier == "campaign" and cfg.CAMPAIGN_REQUIRES_SURVEY:
        required = ["survey"] + required

    state = {
        "task": args.task,
        "tier": args.tier,
        "class": klass,
        "dial": cfg.CLASSES[klass],
        "why": args.why,
        "required_phases": required,
        "completed": [],
        "evidence": {},
        "started": now(),
        "config": {
            "claude_md": conf["claude_md"],
            "overrides": conf["overrides"],
            "override_problems": conf["override_problems"],
            "merge_by": conf["merge_by"],
            "require_negative": conf["require_negative"],
            "release_model": release_model,
        },
    }
    save_state(Path(args.state), state)
    print(json.dumps({"initialized": True, **state}, indent=2))
    for p in conf["override_problems"]:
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

    # The verify phase is the one that fails silently, so its evidence must at least CLAIM a negative
    # test. This checks that the claim was made and attributed, not that it is true — but an absent
    # claim is caught, and a false one is attributable.
    #
    # Scoped by class: only behaviour and interface work can add a guard worth proving, and only when
    # it actually added one. Demanding a negative test for a doc fix or a demo program is how a
    # five-minute change grows a worthless test and a mutant run; `--no-new-guard` is the honest
    # answer when the change is covered by tests that already exist.
    klass = state.get("class") or cfg.default_class(state["tier"])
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
        "class": state.get("class") or cfg.default_class(state["tier"]),
        "dial": state.get("dial") or cfg.CLASSES[cfg.default_class(state["tier"])],
        "why": state["why"],
        "release_model": state["config"].get("release_model", "branch"),
        "completed": state["completed"],
        "remaining": remaining,
        "done": not remaining,
        "merge_by": state["config"].get("merge_by", "host"),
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
    klass = state.get("class") or cfg.default_class(state["tier"])
    dial = state.get("dial") or cfg.CLASSES[klass]
    print(f"class: {klass}")
    print(f"  testing: {dial['testing']}")
    print(f"  review:  {dial['review']}")
    for p in required:
        done = p in state["completed"]
        mark = "x" if done else " "
        ev = state["evidence"].get(p, {}).get("text", "")
        print(f"  [{mark}] {p}{': ' + ev if ev else ''}")
    host_merges = state["config"].get("merge_by", "host") == "host"
    if remaining:
        print(f"INCOMPLETE — remaining: {', '.join(remaining)}")
        # Name the NEXT thing, not just the set. "release" outstanding after a clean observe is a
        # decision waiting on a person; "deploy" outstanding means nothing has been proven yet.
        nxt = remaining[0]
        if nxt == "release":
            print("Deployed and observed. The merge is the remaining step"
                  + (" — the host makes that call." if host_merges else "."))
        elif nxt in ("deploy", "observe"):
            print("Not proven on real hardware yet. Deploy the BRANCH sha and observe before merging.")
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
             "gets (default: content for trivial, behaviour otherwise)",
    )
    p.add_argument("--task", required=True, help="what you are doing")
    p.add_argument("--why", required=True, help="why that tier is the right one")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("advance", help="record a completed phase")
    p.add_argument("phase")
    p.add_argument("--evidence", required=True, help="what you actually did")
    p.add_argument(
        "--no-new-guard",
        action="store_true",
        help="verify only: this change added no guard test, so there is no check to prove can fail",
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
