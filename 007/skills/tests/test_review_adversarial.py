"""Tests for review-adversarial skill."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LOOP = str(ROOT / "review-adversarial" / "scripts" / "loop.py")
REVIEW = str(ROOT / "review-adversarial" / "scripts" / "review.py")
RESPOND = str(ROOT / "review-adversarial" / "scripts" / "respond.py")

SAMPLE_FINDINGS = json.dumps([
    {
        "id": "F1",
        "severity": "major",
        "category": "security",
        "location": "auth.py:42",
        "description": "SQL injection",
        "suggestion": "Use parameterized queries"
    },
    {
        "id": "F2",
        "severity": "minor",
        "category": "clarity",
        "location": "utils.py:10",
        "description": "Unclear variable name",
        "suggestion": "Rename x to user_count"
    }
])


def run(script, args, input_data=None):
    return subprocess.run(
        [sys.executable, script] + args,
        capture_output=True, text=True, input=input_data
    )


@pytest.fixture
def state_file(tmp_path):
    return str(tmp_path / "state.json")


# --- loop.py tests ---

def test_loop_help():
    r = run(LOOP, ["--help"])
    assert r.returncode == 0


def test_loop_init(state_file):
    r = run(LOOP, ["init", "--state", state_file, "--max-rounds", "3"])
    assert r.returncode == 0
    data = json.loads(r.stdout)
    assert data["max_rounds"] == 3
    with open(state_file) as f:
        state = json.load(f)
    assert state["current_round"] == 1
    assert state["status"] == "active"


def test_loop_status(state_file):
    run(LOOP, ["init", "--state", state_file])
    r = run(LOOP, ["status", "--state", state_file])
    assert r.returncode == 0
    data = json.loads(r.stdout)
    assert data["status"] == "active"
    assert data["unresolved"] == 0


def test_loop_converges_when_no_findings(state_file):
    run(LOOP, ["init", "--state", state_file])
    r = run(LOOP, ["next", "--state", state_file])
    assert r.returncode == 0
    data = json.loads(r.stdout)
    assert data["result"] == "converged"


def test_loop_continues_with_unresolved(state_file):
    run(LOOP, ["init", "--state", state_file, "--max-rounds", "3"])
    # Add findings
    run(REVIEW, ["--state", state_file], input_data=SAMPLE_FINDINGS)
    r = run(LOOP, ["next", "--state", state_file])
    data = json.loads(r.stdout)
    assert data["result"] == "continue"
    assert data["round"] == 2


def test_loop_max_rounds(state_file):
    run(LOOP, ["init", "--state", state_file, "--max-rounds", "1"])
    run(REVIEW, ["--state", state_file], input_data=SAMPLE_FINDINGS)
    r = run(LOOP, ["next", "--state", state_file])
    data = json.loads(r.stdout)
    assert data["result"] == "max_rounds"


def test_loop_summary(state_file):
    run(LOOP, ["init", "--state", state_file])
    run(REVIEW, ["--state", state_file], input_data=SAMPLE_FINDINGS)
    r = run(LOOP, ["summary", "--state", state_file])
    assert r.returncode == 0
    data = json.loads(r.stdout)
    assert data["total_findings"] == 2
    assert data["by_disposition"]["unresolved"] == 2


# --- review.py tests ---

def test_review_help():
    r = run(REVIEW, ["--help"])
    assert r.returncode == 0


def test_review_records_findings(state_file):
    run(LOOP, ["init", "--state", state_file])
    r = run(REVIEW, ["--state", state_file], input_data=SAMPLE_FINDINGS)
    assert r.returncode == 0
    data = json.loads(r.stdout)
    assert data["recorded"] == 2
    assert data["round"] == 1


def test_review_validates_findings(state_file):
    run(LOOP, ["init", "--state", state_file])
    bad = json.dumps([{"id": "F1", "severity": "bogus", "category": "security",
                       "location": "x", "description": "x", "suggestion": "x"}])
    r = run(REVIEW, ["--state", state_file], input_data=bad)
    assert r.returncode != 0
    assert "invalid severity" in r.stderr


def test_review_rejects_missing_fields(state_file):
    run(LOOP, ["init", "--state", state_file])
    bad = json.dumps([{"id": "F1"}])
    r = run(REVIEW, ["--state", state_file], input_data=bad)
    assert r.returncode != 0
    assert "missing fields" in r.stderr


# --- respond.py tests ---

def test_respond_help():
    r = run(RESPOND, ["--help"])
    assert r.returncode == 0


def test_respond_marks_fixed(state_file):
    run(LOOP, ["init", "--state", state_file])
    run(REVIEW, ["--state", state_file], input_data=SAMPLE_FINDINGS)
    r = run(RESPOND, ["--state", state_file, "--resolve", "F1=fixed"])
    assert r.returncode == 0
    data = json.loads(r.stdout)
    assert "F1" in data["ids"]


def test_respond_disputed_with_rationale(state_file):
    run(LOOP, ["init", "--state", state_file])
    run(REVIEW, ["--state", state_file], input_data=SAMPLE_FINDINGS)
    r = run(RESPOND, ["--state", state_file, "--resolve", "F2=disputed",
                      "--rationale", "F2:Not a real issue"])
    assert r.returncode == 0
    with open(state_file) as f:
        state = json.load(f)
    resp = state["rounds"]["round_1"]["responses"]["F2"]
    assert resp["disposition"] == "disputed"
    assert resp["rationale"] == "Not a real issue"


def test_respond_invalid_disposition(state_file):
    run(LOOP, ["init", "--state", state_file])
    run(REVIEW, ["--state", state_file], input_data=SAMPLE_FINDINGS)
    r = run(RESPOND, ["--state", state_file, "--resolve", "F1=bogus"])
    assert r.returncode != 0
    assert "invalid disposition" in r.stderr


def test_respond_unknown_id(state_file):
    run(LOOP, ["init", "--state", state_file])
    run(REVIEW, ["--state", state_file], input_data=SAMPLE_FINDINGS)
    r = run(RESPOND, ["--state", state_file, "--resolve", "F99=fixed"])
    assert r.returncode != 0
    assert "unknown finding ID" in r.stderr


# --- Full loop lifecycle ---

def test_full_loop_lifecycle(state_file):
    """Test a complete review loop: init → review → respond → converge."""
    run(LOOP, ["init", "--state", state_file, "--max-rounds", "3"])
    run(REVIEW, ["--state", state_file], input_data=SAMPLE_FINDINGS)

    # Resolve all findings
    run(RESPOND, ["--state", state_file, "--resolve", "F1=fixed", "F2=accepted"])

    # Should converge
    r = run(LOOP, ["next", "--state", state_file])
    data = json.loads(r.stdout)
    assert data["result"] == "converged"

    # Summary should reflect dispositions
    r = run(LOOP, ["summary", "--state", state_file])
    summary = json.loads(r.stdout)
    assert summary["by_disposition"]["fixed"] == 1
    assert summary["by_disposition"]["accepted"] == 1
    assert summary["by_disposition"]["unresolved"] == 0


# --- v1.2.0: proportion, normalize, optional fields, lineage ---

def finding(fid="F1", **over):
    f = {
        "id": fid,
        "severity": "major",
        "category": "correctness",
        "location": "a.py:1",
        "description": "d",
        "suggestion": "s",
    }
    f.update(over)
    return f


def test_default_max_rounds_is_two(state_file):
    r = run(LOOP, ["init", "--state", state_file])
    assert json.loads(r.stdout)["max_rounds"] == 2


def test_reviewer_vocabulary_is_refused_without_normalize(state_file):
    run(LOOP, ["init", "--state", state_file])
    r = run(REVIEW, ["--state", state_file], json.dumps([finding(severity="high")]))
    assert r.returncode == 1
    assert "invalid severity" in r.stderr
    assert "--normalize" in r.stderr  # the error says what would have helped


def test_normalize_maps_and_reports_every_change(state_file):
    run(LOOP, ["init", "--state", state_file])
    findings = [
        finding("F1", severity="High", category="bug"),
        finding("F2", severity="info", category="style"),
        finding("F3"),  # already valid: must not be listed as changed
    ]
    r = run(REVIEW, ["--state", state_file, "--normalize"], json.dumps(findings))
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["recorded"] == 3
    assert any("F1 severity: High -> major" == c for c in out["normalized"])
    assert any("F1 category: bug -> correctness" == c for c in out["normalized"])
    assert any("F2 severity: info -> nit" == c for c in out["normalized"])
    assert not any(c.startswith("F3") for c in out["normalized"])
    stored = json.loads(Path(state_file).read_text())["rounds"]["round_1"]["findings"]
    assert [f["severity"] for f in stored] == ["major", "nit", "major"]


def test_normalize_still_refuses_what_it_does_not_know(state_file):
    run(LOOP, ["init", "--state", state_file])
    r = run(REVIEW, ["--state", state_file, "--normalize"], json.dumps([finding(severity="spicy")]))
    assert r.returncode == 1
    assert "invalid severity 'spicy'" in r.stderr


@pytest.mark.parametrize("field,value", [
    ("realism", "plausible"),
    ("lineage", "old"),
    ("lineage", "revision-of:"),
])
def test_optional_fields_are_validated_when_present(state_file, field, value):
    run(LOOP, ["init", "--state", state_file])
    r = run(REVIEW, ["--state", state_file], json.dumps([finding(**{field: value})]))
    assert r.returncode == 1
    assert f"invalid {field}" in r.stderr


def test_optional_fields_accepted(state_file):
    run(LOOP, ["init", "--state", state_file])
    f = finding(realism="guard", lineage="revision-of:F7", verdict="document")
    r = run(REVIEW, ["--state", state_file], json.dumps([f]))
    assert r.returncode == 0, r.stderr


def test_duplicate_ids_in_a_round_are_refused(state_file):
    run(LOOP, ["init", "--state", state_file])
    r = run(REVIEW, ["--state", state_file], json.dumps([finding("F1"), finding("F1")]))
    assert r.returncode == 1
    assert "duplicate finding ids" in r.stderr


def test_non_object_finding_is_a_clean_error(state_file):
    run(LOOP, ["init", "--state", state_file])
    r = run(REVIEW, ["--state", state_file], json.dumps(["F1"]))
    assert r.returncode == 1
    assert "not a JSON object" in r.stderr


def test_rerecording_a_round_replaces_and_keeps_the_total_honest(state_file):
    run(LOOP, ["init", "--state", state_file])
    run(REVIEW, ["--state", state_file], json.dumps([finding("F1"), finding("F2")]))
    r = run(REVIEW, ["--state", state_file], json.dumps([finding("F3")]))
    out = json.loads(r.stdout)
    assert out["replaced"] == 2
    status = json.loads(run(LOOP, ["status", "--state", state_file]).stdout)
    assert status["total_findings"] == 1


def test_summary_counts_realism_and_lineage_and_warns_when_circling(state_file):
    run(LOOP, ["init", "--state", state_file, "--max-rounds", "3"])
    run(REVIEW, ["--state", state_file], json.dumps([
        finding("F1", realism="real", lineage="new"),
        finding("F2", realism="contrived", lineage="new"),
    ]))
    run(RESPOND, ["--state", state_file, "--resolve", "F1=fixed"])
    run(LOOP, ["next", "--state", state_file])  # F2 unresolved -> round 2
    run(REVIEW, ["--state", state_file], json.dumps([
        finding("F3", realism="real", lineage="revision-of:F1"),
    ]))
    s = json.loads(run(LOOP, ["summary", "--state", state_file]).stdout)
    assert s["by_realism"] == {"real": 2, "contrived": 1}
    assert s["by_lineage"] == {"new": 2, "revision": 1, "untagged": 0}
    assert s["lineage_by_round"]["round_2"] == {"new": 0, "revision": 1, "untagged": 0}
    assert "circling" in s["warning"]


def test_summary_does_not_warn_on_a_plain_first_round(state_file):
    run(LOOP, ["init", "--state", state_file])
    run(REVIEW, ["--state", state_file], SAMPLE_FINDINGS)
    s = json.loads(run(LOOP, ["summary", "--state", state_file]).stdout)
    assert "warning" not in s
    assert s["by_lineage"]["untagged"] == 2


def test_reviewer_brief_template_ships_and_says_the_load_bearing_things():
    brief = (ROOT / "review-adversarial" / "assets" / "templates" / "reviewer-brief.md").read_text()
    for phrase in ("read-only", "not the design docs", "Confirm or refute", "contrived"):
        assert phrase in brief
