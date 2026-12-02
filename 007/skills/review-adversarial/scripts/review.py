#!/usr/bin/env python3
"""review.py — Record adversarial review findings into loop state.

Reads findings JSON from stdin or a file and appends them to the current
review round in the state file.

Usage:
    echo '[{"id":"F1",...}]' | python review.py --state .review-state.json
    python review.py --state .review-state.json --file findings.json

Finding schema:
    {
        "id": "F1",
        "severity": "critical|major|minor|nit",
        "category": "security|correctness|performance|clarity|maintainability|edge-case",
        "location": "file.py:42",
        "description": "What is wrong",
        "suggestion": "How to fix it"
    }

Optional fields (validated when present):
    "realism": "real|guard|contrived"     would this bite in real use?
    "lineage": "new" or "revision-of:<id>"  is this a fresh finding or the child of an earlier fix?
    "verdict": free text                  e.g. "fix before release, ~10 lines" / "document"

--normalize maps the vocabulary reviewers commonly write instead of ours
(severity high/medium/low/info, category bug/style/docs/...) onto the schema,
and reports every value it changed. Anything it does not recognise still fails.
"""

import argparse
import json
import sys

VALID_SEVERITIES = {"critical", "major", "minor", "nit"}
VALID_CATEGORIES = {"security", "correctness", "performance", "clarity", "maintainability", "edge-case"}
REQUIRED_FIELDS = {"id", "severity", "category", "location", "description", "suggestion"}
VALID_REALISM = {"real", "guard", "contrived"}
LINEAGE_PREFIX = "revision-of:"

# What reviewers (subagents especially) write when they have not read the schema. Only applied
# with --normalize, and every change is reported: a silent rewrite of a severity would be a
# finding changing meaning with nobody having decided it.
SEVERITY_ALIASES = {
    "blocker": "critical",
    "high": "major",
    "medium": "minor",
    "moderate": "minor",
    "low": "nit",
    "info": "nit",
    "informational": "nit",
    "trivial": "nit",
}
CATEGORY_ALIASES = {
    "bug": "correctness",
    "logic": "correctness",
    "functional": "correctness",
    "robustness": "edge-case",
    "edge case": "edge-case",
    "edge_case": "edge-case",
    "edgecase": "edge-case",
    "style": "clarity",
    "readability": "clarity",
    "naming": "clarity",
    "docs": "clarity",
    "documentation": "clarity",
    "design": "maintainability",
    "architecture": "maintainability",
    "testing": "maintainability",
    "tests": "maintainability",
    "perf": "performance",
}


def normalize_finding(f):
    """Map aliased severity/category/realism values onto the schema, in place.

    Returns a list of "field: old -> new" strings, empty if nothing changed.
    """
    changes = []
    if not isinstance(f, dict):
        return changes
    for field, aliases, valid in (
        ("severity", SEVERITY_ALIASES, VALID_SEVERITIES),
        ("category", CATEGORY_ALIASES, VALID_CATEGORIES),
        ("realism", {}, VALID_REALISM),
    ):
        value = f.get(field)
        if not isinstance(value, str):
            continue
        folded = value.strip().lower()
        new = folded if folded in valid else aliases.get(folded)
        if new is not None and new != value:
            f[field] = new
            changes.append(f"{field}: {value} -> {new}")
    return changes


def validate_finding(f):
    if not isinstance(f, dict):
        return "not a JSON object"
    missing = REQUIRED_FIELDS - set(f.keys())
    if missing:
        return f"missing fields: {', '.join(sorted(missing))}"
    if f["severity"] not in VALID_SEVERITIES:
        return f"invalid severity '{f['severity']}'"
    if f["category"] not in VALID_CATEGORIES:
        return f"invalid category '{f['category']}'"
    if "realism" in f and f["realism"] not in VALID_REALISM:
        return f"invalid realism '{f['realism']}' (real, guard, contrived)"
    if "lineage" in f:
        lineage = f["lineage"]
        ok = lineage == "new" or (
            isinstance(lineage, str)
            and lineage.startswith(LINEAGE_PREFIX)
            and lineage[len(LINEAGE_PREFIX):].strip()
        )
        if not ok:
            return f"invalid lineage '{lineage}' (new, or revision-of:<finding id>)"
    return None


def main():
    parser = argparse.ArgumentParser(description="Record review findings into state.")
    parser.add_argument("--state", default=".review-state.json", help="Path to state file")
    parser.add_argument("--file", help="Read findings from file instead of stdin")
    parser.add_argument(
        "--normalize",
        action="store_true",
        help="Map common reviewer vocabulary (severity high/medium/low/info, category "
             "bug/style/docs/...) onto the schema and report each change",
    )
    args = parser.parse_args()

    try:
        with open(args.state) as fh:
            state = json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError) as e:
        print(f"Error: cannot read state file '{args.state}': {e}", file=sys.stderr)
        sys.exit(1)

    if state.get("status") == "converged":
        print("Error: review has already converged.", file=sys.stderr)
        sys.exit(1)

    source = open(args.file) if args.file else sys.stdin
    try:
        findings = json.load(source)
    except json.JSONDecodeError as e:
        print(f"Error: invalid JSON input: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        if args.file:
            source.close()

    if not isinstance(findings, list):
        print("Error: findings must be a JSON array.", file=sys.stderr)
        sys.exit(1)

    normalized = []
    for i, f in enumerate(findings):
        if args.normalize:
            for change in normalize_finding(f):
                label = f.get("id", f"finding[{i}]")
                normalized.append(f"{label} {change}")
        err = validate_finding(f)
        if err:
            hint = ""
            if not args.normalize and isinstance(f, dict) and normalize_finding(dict(f)):
                hint = " (--normalize would map this)"
            print(f"Error: finding[{i}]: {err}{hint}", file=sys.stderr)
            sys.exit(1)

    ids = [f["id"] for f in findings]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        print(f"Error: duplicate finding ids in this round: {', '.join(dupes)}", file=sys.stderr)
        sys.exit(1)

    current_round = state["current_round"]
    round_key = f"round_{current_round}"
    if round_key not in state["rounds"]:
        state["rounds"][round_key] = {"findings": [], "responses": {}}

    # Recording replaces the round's findings (one findings file per round). Keep the total honest
    # when a round is recorded twice rather than counting the first attempt as well.
    replaced = len(state["rounds"][round_key]["findings"])
    state["rounds"][round_key]["findings"] = findings
    state["total_findings"] += len(findings) - replaced

    with open(args.state, "w") as fh:
        json.dump(state, fh, indent=2)

    result = {"recorded": len(findings), "round": current_round}
    if replaced:
        result["replaced"] = replaced
    if args.normalize:
        result["normalized"] = normalized
    print(json.dumps(result))


if __name__ == "__main__":
    main()
