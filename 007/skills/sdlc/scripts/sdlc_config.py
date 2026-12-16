#!/usr/bin/env python3
"""Shared defaults and project-override parsing for the sdlc skill.

Imported by lifecycle.py and preflight.py so there is exactly one definition of the lifecycle and one
parser for the override block. Two copies would eventually disagree, and the disagreement would be
invisible.
"""
from __future__ import annotations

import os
from pathlib import Path

PHASES = [
    "intake",
    "plan",
    "isolate",
    "implement",
    "verify",
    "review",
    "land",
    "deploy",
    "observe",
    "release",
]

# Tier -> the phases it requires, in order.
#
# Two independent questions pick the tier, not one ladder of "how big":
#   does it change behaviour?   no  -> trivial
#   does it ship to a runtime?  no  -> undeployed
#                               yes -> standard, or campaign if many units / hard to reverse
#
# `undeployed` exists because without it, substantive work that ships nothing — test-only changes,
# dev tooling, a spec — had to claim `standard` and then walk through `deploy` and `observe` that do
# not apply, or claim `trivial` and skip `verify`, which it does need. Both are wrong, and an agent
# forced to pick a wrong answer picks the cheap one.
DEFAULT_TIERS = {
    "trivial": ["isolate", "implement", "land", "release"],
    "undeployed": [p for p in PHASES if p not in ("deploy", "observe")],
    "standard": list(PHASES),
    "campaign": list(PHASES),
}

# `campaign` additionally must establish what the change actually does before doing it. Skipping this
# is how a "just add a label" rebuild turns out to also move the software underneath it.
CAMPAIGN_REQUIRES_SURVEY = True

# The dial. A tier says WHICH PHASES apply; the class says HOW MUCH testing and review the change
# gets inside them. They are separate questions: a one-line demo fix and an interface change can
# both be `standard`, and giving them the same ceremony is how a two-line change comes to cost an
# hour. Text here is advice printed by `init`/`status`; the only thing the class ENFORCES is whether
# `verify` needs a negative-test claim (NEGATIVE_CLASSES).
CLASSES = {
    "content": {
        "what": "docs, comments, demo/sample programs, data — nothing that decides behaviour",
        "testing": "rebuild what carries it; run the one suite that directly exercises it, or none",
        "review": "none — read your own diff",
        "guards": "no new guard tests, no negative test, no mutants",
    },
    "behaviour": {
        "what": "code that decides what the system does",
        "testing": "the suites mapped to what changed, per unit; ONE gate at the end of the branch",
        "review": "one adversarial round after the gate; a second only for real findings in a fix",
        "guards": "a new guard must be shown to fail — unless that is obvious from reading it",
    },
    "interface": {
        "what": "anything another program, repo or person builds against",
        "testing": "as behaviour, plus every known consumer checked (grep them; build them if you can)",
        "review": "review the PLAN first, then one round on the change, against the code",
        "guards": "as behaviour; a breaking change goes to the owner before any code",
    },
    "release": {
        "what": "moving already-merged work to a runtime",
        "testing": "the tier the changed code needs — never re-run what already passed on the same code today",
        "review": "none of the code; the decisions file is the thing to check",
        "guards": "no new guards; a fix mid-release re-runs only the steps it touches",
    },
}

# Classes whose `verify` evidence must claim a negative test (or say no guard was added).
NEGATIVE_CLASSES = {"behaviour", "interface"}

# When `init` is not told the class — and for state files written before the class existed: a
# lifecycle with a verify phase is behaviour (what every such lifecycle was before), one without is
# content. Keyed on the PHASES, not the tier's name: a project may override `trivial` to include
# verify, and that lifecycle must keep its gate.
def default_class(phases) -> str:
    return "behaviour" if "verify" in phases else "content"


SENTINEL_BEGIN = "<!-- sdlc:begin -->"
SENTINEL_END = "<!-- sdlc:end -->"

KNOWN_KEYS = {
    "release.merge_by": {"host", "agent"},
    # Accepted alias. `land` stopped meaning "merge" when release became its own phase; renaming the
    # key outright would have silently un-configured every project still using it, so the old name
    # keeps working and resolve() prefers the new one.
    "land.merge_by": {"host", "agent"},
    "verify.require_negative": {"true", "false"},
    # branch: each change is deployed from its own branch and observed before it merges (default).
    # train:  changes merge on the owner's word after verify + review, and a later RELEASE lifecycle
    #         (class `release`) carries a batch of them through deploy and observe. See
    #         references/release.md.
    "release.model": {"branch", "train"},
    # The coordination pattern (references/coordination.md) switches on with `tracker`: every piece
    # of work is an issue there, branches name it and pull requests close it.
    "tracker": {"gitea", "github", "gitlab", "none"},
    # pull-request: the agent opens a pull request and the owner merges it (main is protected).
    # direct:       the agent merges on the owner's word (the Git section's recipe).
    # Unset, it follows `tracker`: pull-request with one, direct without — so a project that sets
    # neither behaves as before.
    "merge.via": {"pull-request", "direct"},
    # required: a lifecycle that ships to users (one that deploys) is used and accepted by the owner
    # before it is released. Unset, it follows `tracker` too: required with one, none without.
    "release.acceptance": {"required", "none"},
}

# Keys whose value is free text (an account name), checked only for being non-empty.
FREE_KEYS = {"roles.coordinator", "roles.builder"}


def _has_block(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return SENTINEL_BEGIN in text and SENTINEL_END in text


def find_claude_md(start: Path | None = None) -> Path | None:
    """Search upward for the project's instructions file. Upward, so a worktree finds its repo's file.

    In each directory, a CLAUDE.md, then an AGENTS.md, that holds an sdlc block is taken. Failing
    that, a CLAUDE.md without one still ends the search, as it always has: it marks the project's
    root. An AGENTS.md without a block is passed over, so a project that keeps its instructions in
    AGENTS.md gets the block it writes there, and no other project's results change.
    """
    cur = (start or Path.cwd()).resolve()
    for d in [cur, *cur.parents]:
        claude, agents = d / "CLAUDE.md", d / "AGENTS.md"
        for candidate in (claude, agents):
            if candidate.is_file() and _has_block(candidate):
                return candidate
        if claude.is_file():
            return claude
    return None


def find_repo_root(start: Path | None = None) -> Path | None:
    """Search upward for the working-tree root (the directory holding `.git`).

    `.exists()`, not `.is_dir()`: in a git WORKTREE `.git` is a FILE pointing at the real git dir,
    and a worktree is exactly where this matters most.
    """
    cur = (start or Path.cwd()).resolve()
    for d in [cur, *cur.parents]:
        if (d / ".git").exists():
            return d
    return None


def default_state_path(start: Path | None = None) -> Path:
    """Where `.sdlc-state.json` lives: the repo root, not the current directory.

    Resolving it against cwd meant a lifecycle started at the repo root vanished the moment you
    stepped into a subdirectory — `advance` then reported "no state, run init first" while the state
    sat one level up. One task has one state file, so it belongs at a fixed point in the repo.

    Outside a repo there is no fixed point, so cwd remains the fallback.
    """
    root = find_repo_root(start)
    return (root or (start or Path.cwd())) / ".sdlc-state.json"


def parse_overrides(path: Path | None) -> tuple[dict[str, str], list[str]]:
    """Return (overrides, problems) from the sentinel block in `path`.

    Problems are RETURNED, not swallowed. An override that is silently ignored because of a typo is
    the same class of bug as a check that examines nothing and reports success.
    """
    if path is None or not path.is_file():
        return {}, []
    text = path.read_text(encoding="utf-8", errors="replace")
    if SENTINEL_BEGIN not in text or SENTINEL_END not in text:
        return {}, []
    block = text.split(SENTINEL_BEGIN, 1)[1].split(SENTINEL_END, 1)[0]

    out: dict[str, str] = {}
    problems: list[str] = []
    for raw in block.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            problems.append(f"not a key: value pair: {line!r}")
            continue
        key, value = line.split(":", 1)
        key, value = key.strip(), value.strip()
        if not key:
            problems.append(f"empty key in {line!r}")
            continue
        if key in KNOWN_KEYS and value not in KNOWN_KEYS[key]:
            problems.append(
                f"{key}={value!r} is not one of {sorted(KNOWN_KEYS[key])}"
            )
            continue
        if key in FREE_KEYS and not value:
            problems.append(f"{key} needs a value (an account name)")
            continue
        if not (
            key in KNOWN_KEYS
            or key in FREE_KEYS
            or key.startswith("tiers.")
            or key.startswith("phases.")
        ):
            problems.append(f"unknown key {key!r}")
            continue
        out[key] = value
    return out, problems


def resolve_tiers(overrides: dict[str, str]) -> dict[str, list[str]]:
    """Apply overrides to the default tier -> phases mapping."""
    tiers = {k: list(v) for k, v in DEFAULT_TIERS.items()}

    for key, value in overrides.items():
        if key.startswith("tiers.") and key.endswith(".phases"):
            tier = key[len("tiers.") : -len(".phases")]
            tiers[tier] = [p.strip() for p in value.split(",") if p.strip()]

    # phases.<name> applies to every tier, and is applied AFTER the per-tier lists so a project can
    # say "deploy is required here" once instead of restating every tier.
    for key, value in overrides.items():
        if not key.startswith("phases."):
            continue
        phase = key[len("phases.") :]
        for tier, plist in tiers.items():
            if value == "required" and phase not in plist:
                plist.append(phase)
            elif value == "skip" and phase in plist:
                plist.remove(phase)
    for tier, plist in tiers.items():
        tiers[tier] = [p for p in PHASES if p in plist]
    return tiers


def load(start: Path | None = None) -> dict:
    """Everything a caller needs: tiers, overrides, where they came from, and any problems."""
    claude = find_claude_md(start)
    overrides, problems = parse_overrides(claude)
    coord = coordination(overrides)
    merge_by = overrides.get("release.merge_by", overrides.get("land.merge_by", "host"))
    # An agent cannot merge a pull request into a protected main that only the owner merges. The
    # pull request is the more specific statement (and the one the forge enforces), so it wins —
    # and the contradiction is reported rather than settled silently.
    if merge_by == "agent" and coord["merge_via"] == "pull-request":
        problems.append(
            "release.merge_by: agent contradicts merge.via: pull-request (set or implied by "
            "tracker) — the owner merges pull requests; remove one of the two"
        )
        merge_by = "host"
    return {
        "claude_md": str(claude) if claude else None,
        "overrides": overrides,
        "override_problems": problems,
        "tiers": resolve_tiers(overrides),
        "merge_by": merge_by,
        "require_negative": overrides.get("verify.require_negative", "true") == "true",
        "release_model": overrides.get("release.model", "branch"),
        **coord,
    }


def coordination(overrides: dict[str, str]) -> dict:
    """The coordination settings: explicit keys first, else what `tracker` implies.

    Without a tracker every default is the pre-1.4 behaviour, so a project that sets none of these
    keys is unchanged.
    """
    tracker = overrides.get("tracker", "none")
    on = tracker != "none"
    return {
        "tracker": tracker,
        "merge_via": overrides.get("merge.via", "pull-request" if on else "direct"),
        "acceptance": overrides.get("release.acceptance", "required" if on else "none"),
        "roles": {
            "coordinator": overrides.get("roles.coordinator", ""),
            "builder": overrides.get("roles.builder", ""),
        },
    }


if __name__ == "__main__":  # pragma: no cover - convenience only
    import argparse
    import json

    # Real argparse rather than printing regardless of argv: without it `--help` "passed" the
    # library's smoke test by ignoring the flag and dumping JSON, which is a check succeeding for
    # the wrong reason — the thing this skill is about.
    ap = argparse.ArgumentParser(
        description="Show the resolved sdlc config (defaults + any CLAUDE.md overrides)."
    )
    ap.add_argument("--path", default=os.getcwd(), help="where to search upward from")
    a = ap.parse_args()
    print(json.dumps(load(Path(a.path)), indent=2))
