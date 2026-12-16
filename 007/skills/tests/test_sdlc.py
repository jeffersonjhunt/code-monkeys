"""Tests for the sdlc skill.

Every gate is tested NEGATIVELY — that it refuses when it should — because a gate that has never been
seen to fail is an assumption, and this skill exists to stop exactly that.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIFECYCLE = str(ROOT / "sdlc" / "scripts" / "lifecycle.py")
PREFLIGHT = str(ROOT / "sdlc" / "scripts" / "preflight.py")


def run(*args, cwd=None):
    return subprocess.run(
        [sys.executable, *args], capture_output=True, text=True, cwd=cwd
    )


def init(state, tier="standard", task="t", why="because", cwd=None):
    return run(LIFECYCLE, "--state", state, "init", "--tier", tier, "--task", task,
               "--why", why, cwd=cwd)


def advance(state, phase, evidence="did the thing", cwd=None):
    return run(LIFECYCLE, "--state", state, "advance", phase, "--evidence", evidence,
               cwd=cwd)


def git(*args, cwd):
    return subprocess.run(["git", *args], capture_output=True, text=True, cwd=cwd)


def make_repo(path: Path, branch: str) -> None:
    git("init", "-q", cwd=path)
    git("config", "user.email", "t@t", cwd=path)
    git("config", "user.name", "t", cwd=path)
    (path / "f.txt").write_text("x")
    git("add", "-A", cwd=path)
    git("commit", "-qm", "init", cwd=path)
    git("branch", "-M", branch, cwd=path)


# --- help / basics --------------------------------------------------------------------


def test_help():
    for script in (LIFECYCLE, PREFLIGHT):
        r = run(script, "--help")
        assert r.returncode == 0
        assert "usage" in r.stdout.lower()


def test_init_reports_tier_and_phases():
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        r = init(state)
        assert r.returncode == 0
        out = json.loads(r.stdout)
        assert out["tier"] == "standard"
        assert out["required_phases"][0] == "intake"
        assert "deploy" in out["required_phases"]


def test_init_rejects_unknown_tier_and_empty_why():
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        assert init(state, tier="enormous").returncode == 1
        assert init(state, why="   ").returncode == 1


def test_status_without_init_exits_2():
    with tempfile.TemporaryDirectory() as d:
        r = run(LIFECYCLE, "--state", str(Path(d) / "nope.json"), "status")
        assert r.returncode == 2


# --- the ordering gate ----------------------------------------------------------------


def test_land_before_verify_is_refused_then_allowed():
    """The gate that would have caught this skill's own motivating incident."""
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        init(state)

        r = advance(state, "land", "pushed the branch")
        assert r.returncode == 1, "land must be refused before earlier phases"
        assert "verify" in r.stderr

        for p in ("intake", "plan", "isolate", "implement"):
            assert advance(state, p).returncode == 0
        assert advance(state, "verify", "negative test: gate refuses on main").returncode == 0
        assert advance(state, "review").returncode == 0

        r = advance(state, "land", "pushed the branch")
        assert r.returncode == 0, "land must be allowed once its prerequisites are met"

        # ...and the merge is NOT yet allowed: nothing has been proven on hardware.
        r = advance(state, "release", "merged")
        assert r.returncode == 1, "release must be refused before deploy/observe"
        assert "deploy" in r.stderr


def test_phase_not_in_tier_is_refused():
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        init(state, tier="trivial")
        r = advance(state, "deploy")
        assert r.returncode == 1
        assert "not required" in r.stderr


def test_double_advance_is_refused():
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        init(state, tier="trivial")
        assert advance(state, "isolate").returncode == 0
        assert advance(state, "isolate").returncode == 1


def test_empty_evidence_is_refused():
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        init(state, tier="trivial")
        assert advance(state, "isolate", evidence="  ").returncode == 1


# --- tiers ----------------------------------------------------------------------------


def test_trivial_does_not_require_verify():
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        out = json.loads(init(state, tier="trivial").stdout)
        assert out["required_phases"] == ["isolate", "implement", "land", "release"]
        assert "verify" not in out["required_phases"]


def test_undeployed_keeps_verify_but_drops_deploy_and_observe():
    """The tier exists so undeployed work is not forced to lie in either direction."""
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        out = json.loads(init(state, tier="undeployed").stdout)
        phases = out["required_phases"]
        assert "verify" in phases and "review" in phases, "undeployed is not a discount tier"
        assert "deploy" not in phases and "observe" not in phases

        # And the phases it does not have are actually refused, not merely absent from a list.
        r = advance(state, "deploy")
        assert r.returncode == 1
        assert "not required" in r.stderr


def test_campaign_requires_survey_first():
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        out = json.loads(init(state, tier="campaign").stdout)
        assert out["required_phases"][0] == "survey"
        # ...and cannot be skipped
        r = advance(state, "intake")
        assert r.returncode == 1
        assert "survey" in r.stderr


# --- the verify negative-test requirement ----------------------------------------------


def test_verify_refuses_evidence_without_a_negative_test():
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        init(state)
        for p in ("intake", "plan", "isolate", "implement"):
            advance(state, p)
        r = advance(state, "verify", "ran the tests, all green")
        assert r.returncode == 1
        assert "negative" in r.stderr.lower()

        r = advance(state, "verify", "control run with the lock removed fails; with it, passes")
        assert r.returncode == 0


# --- summary --------------------------------------------------------------------------


def test_summary_nonzero_until_complete():
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        init(state, tier="trivial")
        r = run(LIFECYCLE, "--state", state, "summary")
        assert r.returncode == 1
        assert "INCOMPLETE" in r.stdout

        # `release` now closes every tier — even docs get merged; the tier only decides what has to
        # be true first.
        for p in ("isolate", "implement", "land"):
            advance(state, p)
        assert run(LIFECYCLE, "--state", state, "summary").returncode == 1

        advance(state, "release", "merged")
        r = run(LIFECYCLE, "--state", state, "summary")
        assert r.returncode == 0
        assert "all required phases complete" in r.stdout


# --- overrides: must CHANGE behaviour, and removal must change it back -----------------


OVERRIDE_BLOCK = """
# Project
<!-- sdlc:begin -->
tiers.trivial.phases: isolate, implement, verify, land
land.merge_by: agent
<!-- sdlc:end -->
"""


def test_override_changes_behaviour_and_removal_restores_it():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        claude = root / "CLAUDE.md"
        state = str(root / "s.json")

        # Baseline: trivial has no verify.
        out = json.loads(init(state, tier="trivial", cwd=root).stdout)
        assert "verify" not in out["required_phases"]
        assert out["config"]["merge_by"] == "host"

        # With the block: verify is required and merge_by flips.
        claude.write_text(OVERRIDE_BLOCK)
        out = json.loads(init(state, tier="trivial", cwd=root).stdout)
        assert "verify" in out["required_phases"], "override was not applied"
        assert out["config"]["merge_by"] == "agent"

        # Remove it: behaviour must go back. Proves the file is READ, not that the test
        # happened to match a default.
        claude.unlink()
        out = json.loads(init(state, tier="trivial", cwd=root).stdout)
        assert "verify" not in out["required_phases"]
        assert out["config"]["merge_by"] == "host"


def test_unknown_override_key_is_reported_not_swallowed():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "CLAUDE.md").write_text(
            "<!-- sdlc:begin -->\nnonsense.key: yes\n<!-- sdlc:end -->\n"
        )
        r = init(str(root / "s.json"), cwd=root)
        assert r.returncode == 0
        assert "nonsense.key" in r.stderr
        assert "nonsense.key" in json.loads(r.stdout)["config"]["override_problems"][0]


def test_phases_skip_removes_from_every_tier():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "CLAUDE.md").write_text(
            "<!-- sdlc:begin -->\nphases.deploy: skip\nphases.observe: skip\n<!-- sdlc:end -->\n"
        )
        out = json.loads(init(str(root / "s.json"), tier="standard", cwd=root).stdout)
        assert "deploy" not in out["required_phases"]
        assert "observe" not in out["required_phases"]


# --- release comes last ----------------------------------------------------------------


def test_release_is_the_final_phase_after_deploy_and_observe():
    """Merging before deploying makes main a promise rather than a record.

    The order is land (push) -> deploy the branch -> observe -> release (merge on the evidence).
    """
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        out = json.loads(init(state, tier="standard").stdout)
        assert out["required_phases"][-1] == "release"
        assert out["required_phases"].index("deploy") < out["required_phases"].index("release")
        assert out["required_phases"].index("observe") < out["required_phases"].index("release")

        for p in ("intake", "plan", "isolate", "implement"):
            advance(state, p)
        advance(state, "verify", "negative control run")
        advance(state, "review")
        advance(state, "land", "branch pushed")

        assert advance(state, "release", "merged").returncode == 1
        advance(state, "deploy", "deployed the branch sha")
        assert advance(state, "release", "merged").returncode == 1, "observe still outstanding"
        advance(state, "observe", "healthy in situ")
        assert advance(state, "release", "merged").returncode == 0


def test_summary_names_the_next_step():
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        init(state, tier="standard")
        for p in ("intake", "plan", "isolate", "implement"):
            advance(state, p)
        advance(state, "verify", "negative control run")
        advance(state, "review")
        advance(state, "land", "pushed")
        out = run(LIFECYCLE, "--state", state, "summary").stdout
        assert "Not proven on real hardware" in out

        advance(state, "deploy", "deployed branch sha")
        advance(state, "observe", "healthy")
        out = run(LIFECYCLE, "--state", state, "summary").stdout
        assert "merge is the remaining step" in out


def test_release_merge_by_key_with_land_alias():
    """The old key keeps working; a silent un-configure would be worse than a rename."""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "CLAUDE.md").write_text(
            "<!-- sdlc:begin -->\nrelease.merge_by: agent\n<!-- sdlc:end -->\n")
        assert json.loads(init(str(root / "s.json"), cwd=root).stdout)["config"]["merge_by"] == "agent"

        (root / "CLAUDE.md").write_text(
            "<!-- sdlc:begin -->\nland.merge_by: agent\n<!-- sdlc:end -->\n")
        out = json.loads(init(str(root / "s.json"), cwd=root).stdout)
        assert out["config"]["merge_by"] == "agent", "the alias must still configure"
        assert out["config"]["override_problems"] == []


# --- state file location ---------------------------------------------------------------


def test_state_lives_at_repo_root_not_cwd():
    """Init at the root, advance from a subdirectory — the bug this fixes.

    Resolving against cwd meant `advance` reported "no state, run init first" while the state file
    sat one directory up.
    """
    with tempfile.TemporaryDirectory() as d:
        repo = Path(d) / "r"
        (repo / "sub" / "deeper").mkdir(parents=True)
        make_repo(repo, "feature")

        r = run(LIFECYCLE, "init", "--tier", "trivial", "--task", "t", "--why", "w", cwd=repo)
        assert r.returncode == 0, r.stderr
        assert (repo / ".sdlc-state.json").is_file(), "state must be written at the repo root"

        r = run(LIFECYCLE, "advance", "isolate", "--evidence", "e", cwd=repo / "sub" / "deeper")
        assert r.returncode == 0, r.stderr
        assert not (repo / "sub" / "deeper" / ".sdlc-state.json").exists()

        r = run(LIFECYCLE, "status", cwd=repo / "sub")
        assert r.returncode == 0
        assert json.loads(r.stdout)["completed"] == ["isolate"]


def test_state_file_path_is_reported():
    with tempfile.TemporaryDirectory() as d:
        repo = Path(d) / "r"
        repo.mkdir()
        make_repo(repo, "feature")
        run(LIFECYCLE, "init", "--tier", "trivial", "--task", "t", "--why", "w", cwd=repo)
        out = json.loads(run(LIFECYCLE, "status", cwd=repo).stdout)
        assert out["state_file"].endswith(".sdlc-state.json")


def test_explicit_state_flag_still_wins():
    """The escape hatch must keep working, taken exactly as given."""
    with tempfile.TemporaryDirectory() as d:
        repo = Path(d) / "r"
        repo.mkdir()
        make_repo(repo, "feature")
        custom = str(Path(d) / "elsewhere.json")
        r = run(LIFECYCLE, "--state", custom, "init", "--tier", "trivial",
                "--task", "t", "--why", "w", cwd=repo)
        assert r.returncode == 0, r.stderr
        assert Path(custom).is_file()
        assert not (repo / ".sdlc-state.json").exists()


def test_outside_a_repo_falls_back_to_cwd():
    with tempfile.TemporaryDirectory() as d:
        plain = Path(d) / "norepo"
        plain.mkdir()
        r = run(LIFECYCLE, "init", "--tier", "trivial", "--task", "t", "--why", "w", cwd=plain)
        assert r.returncode == 0, r.stderr
        assert (plain / ".sdlc-state.json").is_file()


# --- preflight ------------------------------------------------------------------------


def test_preflight_fails_on_main_and_passes_on_a_branch():
    with tempfile.TemporaryDirectory() as d:
        repo = Path(d) / "r"
        repo.mkdir()
        make_repo(repo, "main")

        r = run(PREFLIGHT, "--path", str(repo))
        assert r.returncode == 1, "preflight must refuse work on main"
        out = json.loads(r.stdout)
        assert "not_protected_branch" in out["failed"]

        git("switch", "-qc", "feature", cwd=repo)
        r = run(PREFLIGHT, "--path", str(repo))
        assert r.returncode == 0, r.stdout
        assert json.loads(r.stdout)["safe"] is True


def test_preflight_flags_dirty_tree_and_detached_head():
    with tempfile.TemporaryDirectory() as d:
        repo = Path(d) / "r"
        repo.mkdir()
        make_repo(repo, "feature")

        (repo / "f.txt").write_text("changed")
        out = json.loads(run(PREFLIGHT, "--path", str(repo)).stdout)
        assert "clean_tree" in out["failed"]

        git("checkout", "-q", "--", "f.txt", cwd=repo)
        sha = git("rev-parse", "HEAD", cwd=repo).stdout.strip()
        git("checkout", "-q", sha, cwd=repo)
        out = json.loads(run(PREFLIGHT, "--path", str(repo)).stdout)
        assert "on_branch" in out["failed"]


def test_preflight_outside_a_repo_exits_2():
    with tempfile.TemporaryDirectory() as d:
        r = run(PREFLIGHT, "--path", d)
        assert r.returncode == 2


def test_preflight_plain_format():
    with tempfile.TemporaryDirectory() as d:
        repo = Path(d) / "r"
        repo.mkdir()
        make_repo(repo, "main")
        r = run(PREFLIGHT, "--path", str(repo), "--format", "plain")
        assert "NOT SAFE" in r.stdout
        assert "git switch -c" in r.stdout


# --- v1.3.0: the class dial -----------------------------------------------------------


def init_class(state, klass, tier="standard", cwd=None, class_why="it is"):
    args = [LIFECYCLE, "--state", state, "init", "--tier", tier, "--class", klass,
            "--task", "t", "--why", "because"]
    if class_why:
        args += ["--class-why", class_why]
    return run(*args, cwd=cwd)


def walk_to_verify(state):
    for p in ("intake", "plan", "isolate", "implement"):
        assert advance(state, p).returncode == 0


def test_class_defaults_follow_the_tier():
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        assert json.loads(init(state, tier="trivial").stdout)["class"] == "content"
        assert json.loads(init(state, tier="standard").stdout)["class"] == "behaviour"
        assert json.loads(init(state, tier="undeployed").stdout)["class"] == "behaviour"


def test_init_prints_the_dial_for_the_class():
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        out = json.loads(init_class(state, "content").stdout)
        assert out["class"] == "content"
        assert "none" in out["dial"]["review"]
        st = json.loads(run(LIFECYCLE, "--state", state, "status").stdout)
        assert st["class"] == "content" and st["dial"] == out["dial"]


def test_unknown_class_is_refused():
    with tempfile.TemporaryDirectory() as d:
        r = init_class(str(Path(d) / "s.json"), "cosmetic")
        assert r.returncode == 1
        assert "unknown class" in r.stderr


def test_trivial_cannot_carry_a_class_that_needs_verification():
    """The cheap misclassification — behaviour dressed as trivial — is the one refused."""
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        for klass in ("behaviour", "interface", "release"):
            r = init_class(state, klass, tier="trivial")
            assert r.returncode == 1, klass
            assert "no verify phase" in r.stderr
            assert "undeployed, standard or campaign" in r.stderr  # names tiers that would work
        assert init_class(state, "content", tier="trivial", class_why="").returncode == 0


def test_content_class_is_not_asked_for_a_negative_test():
    """A demo fix that ships is standard-tier content: verify without proving a guard."""
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        init_class(state, "content")
        walk_to_verify(state)
        assert advance(state, "verify", "rebuilt the demo; its boot suite passes").returncode == 0


def test_release_class_is_not_asked_for_a_negative_test():
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        init_class(state, "release")
        walk_to_verify(state)
        assert advance(state, "verify", "quick tier green on the release sha").returncode == 0


def test_behaviour_and_interface_still_need_a_negative_test_or_no_new_guard():
    for klass in ("behaviour", "interface"):
        with tempfile.TemporaryDirectory() as d:
            state = str(Path(d) / "s.json")
            init_class(state, klass)
            walk_to_verify(state)
            r = advance(state, "verify", "ran the mapped suites, all green")
            assert r.returncode == 1, klass
            assert "--no-new-guard" in r.stderr  # the refusal names the honest way out

            r = run(LIFECYCLE, "--state", state, "advance", "verify", "--no-new-guard",
                    "--evidence", "ran the mapped suites, all green; no guard added")
            assert r.returncode == 0, r.stderr
            saved = json.loads(Path(state).read_text())
            assert saved["evidence"]["verify"]["no_new_guard"] is True  # attributable


def test_no_new_guard_is_refused_outside_verify():
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        init_class(state, "behaviour")
        r = run(LIFECYCLE, "--state", state, "advance", "intake", "--no-new-guard",
                "--evidence", "x")
        assert r.returncode == 1
        assert "only applies to the verify phase" in r.stderr


def test_state_written_before_the_class_existed_still_works():
    """An in-flight lifecycle from 1.2 has no class key: it behaves as it did (behaviour)."""
    with tempfile.TemporaryDirectory() as d:
        state = Path(d) / "s.json"
        init(str(state))
        old = json.loads(state.read_text())
        del old["class"], old["dial"], old["class_why"], old["config"]["release_model"]
        state.write_text(json.dumps(old))
        walk_to_verify(str(state))
        assert advance(str(state), "verify", "all green").returncode == 1
        assert json.loads(run(LIFECYCLE, "--state", str(state), "status").stdout)["class"] == "behaviour"
        assert "class: behaviour" in run(LIFECYCLE, "--state", str(state), "summary").stdout


# --- v1.3.0: release trains -----------------------------------------------------------

TRAIN_BLOCK = """# project

<!-- sdlc:begin -->
release.model: train
<!-- sdlc:end -->
"""


def test_release_train_moves_deploy_and_observe_to_the_release_lifecycle():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = str(root / "s.json")

        # Default model: an ordinary standard change deploys and observes itself.
        out = json.loads(init_class(state, "behaviour", cwd=root).stdout)
        assert {"deploy", "observe"} <= set(out["required_phases"])
        assert out["config"]["release_model"] == "branch"

        (root / "CLAUDE.md").write_text(TRAIN_BLOCK)
        out = json.loads(init_class(state, "behaviour", cwd=root).stdout)
        assert "deploy" not in out["required_phases"]
        assert "observe" not in out["required_phases"]
        assert {"verify", "review", "release"} <= set(out["required_phases"])  # still gated

        # ...and the release itself keeps both: nothing ships un-observed.
        out = json.loads(init_class(state, "release", cwd=root).stdout)
        assert {"deploy", "observe"} <= set(out["required_phases"])
        idx = out["required_phases"].index
        assert idx("deploy") < idx("observe") < idx("release")


def test_release_model_rejects_an_unknown_value():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "CLAUDE.md").write_text(TRAIN_BLOCK.replace("train", "express"))
        r = init_class(str(root / "s.json"), "behaviour", cwd=root)
        out = json.loads(r.stdout)
        assert out["config"]["release_model"] == "branch"  # bad value is not applied...
        assert any("release.model" in p for p in out["config"]["override_problems"])  # ...and is reported


# --- v1.3.0: the references ship ------------------------------------------------------


def test_references_named_in_skill_md_exist():
    skill = (ROOT / "sdlc" / "SKILL.md").read_text()
    for name in ("testing", "owner-loop", "release", "interfaces", "environment", "overrides",
                 "coordination"):
        assert f"references/{name}.md" in skill, name
        assert (ROOT / "sdlc" / "references" / f"{name}.md").is_file(), name


# --- v1.3.0 review round 1 fixes ------------------------------------------------------

VERIFYING_TRIVIAL = """<!-- sdlc:begin -->
tiers.trivial.phases: isolate, implement, verify, land, release
<!-- sdlc:end -->
"""


def test_lighter_class_on_a_verifying_tier_must_be_justified():
    """F1: declaring content/release switches the guard gate off, so it needs a reason on record."""
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        for klass in ("content", "release"):
            r = init_class(state, klass, class_why="")
            assert r.returncode == 1, klass
            assert "--class-why" in r.stderr
            assert init_class(state, klass, class_why="   ").returncode == 1  # blank is not a reason
        # behaviour/interface are not lighter: no reason asked
        assert init_class(state, "behaviour", class_why="").returncode == 0
        assert init_class(state, "interface", class_why="").returncode == 0

        out = json.loads(init_class(state, "content", class_why="one-line demo fix").stdout)
        assert out["class_why"] == "one-line demo fix"
        assert json.loads(run(LIFECYCLE, "--state", state, "status").stdout)["class_why"] == "one-line demo fix"
        assert "class: content  (one-line demo fix)" in run(LIFECYCLE, "--state", state, "summary").stdout


def test_waived_negative_test_is_visible_in_summary_and_status():
    """F2: a waived check must not read like one that ran."""
    with tempfile.TemporaryDirectory() as d:
        state = str(Path(d) / "s.json")
        init_class(state, "behaviour")
        walk_to_verify(state)
        assert json.loads(run(LIFECYCLE, "--state", state, "status").stdout)["verify_no_new_guard"] is False
        run(LIFECYCLE, "--state", state, "advance", "verify", "--no-new-guard", "--evidence", "suites green")
        assert "negative test waived" in run(LIFECYCLE, "--state", state, "summary").stdout
        assert json.loads(run(LIFECYCLE, "--state", state, "status").stdout)["verify_no_new_guard"] is True

    with tempfile.TemporaryDirectory() as d:  # control: a verify that passed the gate carries no mark
        state = str(Path(d) / "s.json")
        init_class(state, "behaviour")
        walk_to_verify(state)
        advance(state, "verify", "negative test: fails without the fix")
        assert "waived" not in run(LIFECYCLE, "--state", state, "summary").stdout


def test_release_class_must_be_able_to_deploy_and_observe():
    """F3: the release observes on behalf of what it carries; one that cannot is refused."""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = str(root / "s.json")
        r = init_class(state, "release", tier="undeployed", cwd=root)
        assert r.returncode == 1
        assert "needs deploy and observe" in r.stderr

        (root / "CLAUDE.md").write_text(
            "<!-- sdlc:begin -->\nrelease.model: train\n"
            "tiers.standard.phases: intake, implement, verify, release\n<!-- sdlc:end -->\n")
        assert init_class(state, "release", cwd=root).returncode == 1

        (root / "CLAUDE.md").write_text(TRAIN_BLOCK)
        assert init_class(state, "release", cwd=root).returncode == 0
        out = json.loads(init_class(state, "release", tier="campaign", cwd=root).stdout)
        assert out["required_phases"][0] == "survey"
        assert {"deploy", "observe"} <= set(out["required_phases"])


def test_train_with_campaign_keeps_survey_and_drops_deploy_for_ordinary_work():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "CLAUDE.md").write_text(TRAIN_BLOCK)
        out = json.loads(init_class(str(root / "s.json"), "behaviour", tier="campaign", cwd=root).stdout)
        assert out["required_phases"][0] == "survey"
        assert "deploy" not in out["required_phases"] and "observe" not in out["required_phases"]


def test_summary_does_not_claim_a_deploy_that_never_happened():
    """F4: under train (and for undeployed) `release` is reached without deploying."""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = str(root / "s.json")
        (root / "CLAUDE.md").write_text(TRAIN_BLOCK)
        init_class(state, "behaviour", cwd=root)
        for p in ("intake", "plan", "isolate", "implement"):
            advance(state, p, cwd=root)
        advance(state, "verify", "negative test fails without the fix", cwd=root)
        advance(state, "review", cwd=root)
        advance(state, "land", cwd=root)
        out = run(LIFECYCLE, "--state", state, "summary", cwd=root).stdout
        assert "Deployed and observed" not in out
        assert "Not deployed by this lifecycle" in out


def test_class_default_and_gate_follow_the_phases_not_the_tier_name():
    """F5: a project that makes `trivial` verify keeps the gate, for new and pre-1.3 state alike."""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = root / "s.json"
        (root / "CLAUDE.md").write_text(VERIFYING_TRIVIAL)
        out = json.loads(init(str(state), tier="trivial", cwd=root).stdout)
        assert out["class"] == "behaviour"
        assert init_class(str(state), "behaviour", tier="trivial", cwd=root, class_why="").returncode == 0

        # pre-1.3 state of the same shape: no class keys at all
        init(str(state), tier="trivial", cwd=root)
        old = json.loads(state.read_text())
        del old["class"], old["dial"], old["class_why"], old["config"]["release_model"]
        state.write_text(json.dumps(old))
        for p in ("isolate", "implement"):
            advance(str(state), p, cwd=root)
        assert advance(str(state), "verify", "all green", cwd=root).returncode == 1


def test_explicit_required_phase_wins_over_train_and_the_conflict_is_reported():
    """F6"""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "CLAUDE.md").write_text(
            "<!-- sdlc:begin -->\nrelease.model: train\nphases.deploy: required\n<!-- sdlc:end -->\n")
        r = init_class(str(root / "s.json"), "behaviour", cwd=root)
        out = json.loads(r.stdout)
        assert "deploy" in out["required_phases"]        # the explicit key wins
        assert "observe" not in out["required_phases"]   # train still applies where unopposed
        assert any("phases.deploy" in p for p in out["config"]["override_problems"])
        assert "phases.deploy" in r.stderr


# --- v1.3.0 review round 2 fixes ------------------------------------------------------


def run_to_release(state, cwd):
    """Advance every required phase except the last (release); return summary stdout."""
    required = json.loads(Path(state).read_text())["required_phases"]
    for p in required[:-1]:
        ev = "negative test fails without the fix" if p == "verify" else "did the thing"
        assert advance(state, p, ev, cwd=cwd).returncode == 0, p
    return run(LIFECYCLE, "--state", state, "summary", cwd=cwd).stdout


def test_summary_names_exactly_what_was_deployed_and_observed():
    """G1: one of deploy/observe can be required without the other."""
    cases = {
        "": "Deployed and observed.",
        "release.model: train\nphases.deploy: required\n": "Deployed, but this lifecycle does not observe it.",
        "phases.deploy: skip\n": "Observed, but this lifecycle did not deploy it.",
        "release.model: train\n": "Not deployed by this lifecycle",
    }
    for block, expected in cases.items():
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "CLAUDE.md").write_text(f"<!-- sdlc:begin -->\n{block}<!-- sdlc:end -->\n")
            state = str(root / "s.json")
            assert init_class(state, "behaviour", cwd=root).returncode == 0
            out = run_to_release(state, root)
            assert expected in out, (block, out)
            others = [v for v in cases.values() if v != expected]
            assert not any(o in out for o in others), (block, out)


def test_project_that_skips_verify_can_still_init_ordinary_work():
    """G2: the no-verify refusal is for tiers without verify by design, not by project override."""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "CLAUDE.md").write_text("<!-- sdlc:begin -->\nphases.verify: skip\n<!-- sdlc:end -->\n")
        state = str(root / "s.json")
        out = json.loads(init_class(state, "behaviour", cwd=root, class_why="").stdout)
        assert "verify" not in out["required_phases"]
        assert init_class(state, "release", cwd=root).returncode == 0  # still has deploy + observe
        # trivial is without verify by design: still refused
        assert init_class(state, "behaviour", tier="trivial", cwd=root).returncode == 1


# --- v1.4.0: the coordination pattern -------------------------------------------------

TRACKER_BLOCK = """<!-- sdlc:begin -->
tracker: gitea
roles.coordinator: claude-coord
roles.builder: claude-builder
<!-- sdlc:end -->
"""


def init_issue(state, cwd, issue="42", tier="standard"):
    args = [LIFECYCLE, "--state", state, "init", "--tier", tier, "--task", "t", "--why", "w"]
    if issue is not None:
        args += ["--issue", issue]
    return run(*args, cwd=cwd)


def adv(state, phase, *extra, cwd, evidence="did the thing"):
    if phase == "verify":
        evidence = "negative test fails without the fix"
    return run(LIFECYCLE, "--state", state, "advance", phase, "--evidence", evidence, *extra,
               cwd=cwd)


def test_without_a_tracker_nothing_changes():
    """A project with none of the new keys behaves as 1.3 did: no issue, no pull request, a merge
    recorded by evidence alone, no acceptance."""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = str(root / "s.json")
        out = json.loads(init(state, cwd=root).stdout)
        assert out["config"]["tracker"] == "none"
        assert out["config"]["merge_via"] == "direct"
        assert out["needs_acceptance"] is False
        for p in out["required_phases"]:
            assert adv(state, p, cwd=root).returncode == 0, p


def test_a_tracker_needs_an_issue_and_removing_it_restores_the_old_rule():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = str(root / "s.json")
        (root / "CLAUDE.md").write_text(TRACKER_BLOCK)
        r = init_issue(state, root, issue=None)
        assert r.returncode == 1 and "--issue" in r.stderr
        out = json.loads(init_issue(state, root).stdout)
        assert out["issue"] == "42"
        assert out["config"]["merge_via"] == "pull-request"
        assert out["config"]["acceptance"] == "required"
        assert out["config"]["roles"] == {"coordinator": "claude-coord", "builder": "claude-builder"}
        (root / "CLAUDE.md").unlink()
        assert init_issue(state, root, issue=None).returncode == 0


def test_pull_request_land_and_release_need_the_pr_and_the_merge_commit():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = str(root / "s.json")
        (root / "CLAUDE.md").write_text(
            "<!-- sdlc:begin -->\ntracker: gitea\nrelease.acceptance: none\n<!-- sdlc:end -->\n")
        out = json.loads(init_issue(state, root, tier="undeployed").stdout)
        for p in out["required_phases"][: out["required_phases"].index("land")]:
            assert adv(state, p, cwd=root).returncode == 0, p
        r = adv(state, "land", cwd=root)
        assert r.returncode == 1 and "--pr" in r.stderr
        assert adv(state, "land", "--pr", "7", cwd=root).returncode == 0
        summary = run(LIFECYCLE, "--state", state, "summary", cwd=root).stdout
        assert "owner merges the pull request" in summary
        r = adv(state, "release", cwd=root)
        assert r.returncode == 1 and "--merge-commit" in r.stderr
        assert adv(state, "release", "--merge-commit", "abc1234", cwd=root).returncode == 0
        st = json.loads(run(LIFECYCLE, "--state", state, "status", cwd=root).stdout)
        assert (st["issue"], st["pr"], st["merge_commit"]) == ("42", "7", "abc1234")


def test_acceptance_is_due_for_what_deploys_and_only_that():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = str(root / "s.json")
        (root / "CLAUDE.md").write_text(TRACKER_BLOCK)
        # Ships nothing: no acceptance asked.
        assert json.loads(init_issue(state, root, tier="undeployed").stdout)["needs_acceptance"] is False
        # Deploys: the owner accepts it before release, as well as merging the pull request.
        out = json.loads(init_issue(state, root).stdout)
        assert out["needs_acceptance"] is True
        for p in out["required_phases"][:-1]:
            extra = ("--pr", "7") if p == "land" else ()
            assert adv(state, p, *extra, cwd=root).returncode == 0, p
        assert "acceptance comes first" in run(LIFECYCLE, "--state", state, "summary", cwd=root).stdout
        r = adv(state, "release", "--merge-commit", "abc1234", cwd=root)
        assert r.returncode == 1 and "--accepted" in r.stderr
        r = adv(state, "release", "--merge-commit", "abc1234", "--accepted",
                "\"looks good\", 2026-12-16", cwd=root)
        assert r.returncode == 0
        st = json.loads(run(LIFECYCLE, "--state", state, "status", cwd=root).stdout)
        assert st["accepted"]["words"].startswith('"looks good"')


def test_acceptance_none_and_merge_direct_turn_the_pattern_down():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = str(root / "s.json")
        (root / "CLAUDE.md").write_text(
            "<!-- sdlc:begin -->\ntracker: github\nmerge.via: direct\nrelease.acceptance: none\n"
            "<!-- sdlc:end -->\n")
        out = json.loads(init_issue(state, root).stdout)
        assert out["needs_acceptance"] is False and out["config"]["merge_via"] == "direct"
        for p in out["required_phases"]:
            assert adv(state, p, cwd=root).returncode == 0, p


def test_coordination_flags_are_refused_outside_their_phase():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = str(root / "s.json")
        assert init(state, cwd=root).returncode == 0
        r = adv(state, "intake", "--pr", "7", cwd=root)
        assert r.returncode == 1 and "land" in r.stderr
        r = adv(state, "intake", "--merge-commit", "abc", cwd=root)
        assert r.returncode == 1 and "release" in r.stderr
        # --accepted is the exception (review F1): recorded on whatever phase the owner gives it.
        assert adv(state, "intake", "--accepted", "yes", cwd=root).returncode == 0


def test_bad_coordination_values_are_reported_not_applied():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "CLAUDE.md").write_text(
            "<!-- sdlc:begin -->\ntracker: jira\nmerge.via: email\nroles.builder:\n<!-- sdlc:end -->\n")
        out = json.loads(init(str(root / "s.json"), cwd=root).stdout)
        problems = " ".join(out["config"]["override_problems"])
        for key in ("tracker", "merge.via", "roles.builder"):
            assert key in problems, key
        assert out["config"]["tracker"] == "none" and out["config"]["merge_via"] == "direct"


def test_release_train_acceptance_falls_on_the_release_not_each_change():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = str(root / "s.json")
        (root / "CLAUDE.md").write_text(
            "<!-- sdlc:begin -->\ntracker: gitea\nrelease.model: train\n<!-- sdlc:end -->\n")
        assert json.loads(init_issue(state, root).stdout)["needs_acceptance"] is False
        r = run(LIFECYCLE, "--state", state, "init", "--tier", "standard", "--class", "release",
                "--class-why", "the batch", "--task", "t", "--why", "w", "--issue", "9", cwd=root)
        assert json.loads(r.stdout)["needs_acceptance"] is True


# --- v1.4.0 review round 1 fixes ------------------------------------------------------


def test_acceptance_is_recorded_on_any_phase_and_release_only_checks_it():
    """F1: the owner accepts when they have used the build, not at the merge."""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = str(root / "s.json")
        (root / "CLAUDE.md").write_text(TRACKER_BLOCK)
        out = json.loads(init_issue(state, root).stdout)
        for p in out["required_phases"][:-1]:
            extra = ["--pr", "7"] if p == "land" else []
            if p == "observe":
                extra += ["--accepted", '"good", 2026-12-16']
            assert adv(state, p, *extra, cwd=root).returncode == 0, p
        assert "acceptance comes first" not in run(LIFECYCLE, "--state", state, "summary",
                                                   cwd=root).stdout
        assert adv(state, "release", "--merge-commit", "abc1234", cwd=root).returncode == 0
        st = json.loads(run(LIFECYCLE, "--state", state, "status", cwd=root).stdout)
        assert st["accepted"]["words"] == '"good", 2026-12-16'


def test_agent_merging_contradicts_pull_requests_and_is_reported():
    """F2."""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "CLAUDE.md").write_text(
            "<!-- sdlc:begin -->\ntracker: gitea\nrelease.merge_by: agent\n<!-- sdlc:end -->\n")
        out = json.loads(init_issue(str(root / "s.json"), root).stdout)
        assert out["config"]["merge_by"] == "host"
        assert any("merge_by" in p and "pull-request" in p for p in out["config"]["override_problems"])
        # Without the pull request, agent merging stands and nothing is reported.
        (root / "CLAUDE.md").write_text(
            "<!-- sdlc:begin -->\nrelease.merge_by: agent\n<!-- sdlc:end -->\n")
        out = json.loads(init(str(root / "s.json"), cwd=root).stdout)
        assert out["config"]["merge_by"] == "agent" and not out["config"]["override_problems"]


def test_skipping_the_phase_that_records_it_is_reported():
    """F3."""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "CLAUDE.md").write_text(
            "<!-- sdlc:begin -->\ntracker: gitea\nphases.release: skip\n<!-- sdlc:end -->\n")
        r = init_issue(str(root / "s.json"), root)
        problems = json.loads(r.stdout)["config"]["override_problems"]
        assert any("merge commit" in p for p in problems)
        assert any("acceptance" in p for p in problems)
        assert "skips" in r.stderr


def test_summary_shows_the_pull_request_without_a_tracker():
    """F4."""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = str(root / "s.json")
        (root / "CLAUDE.md").write_text(
            "<!-- sdlc:begin -->\nmerge.via: pull-request\n<!-- sdlc:end -->\n")
        out = json.loads(init(state, tier="undeployed", cwd=root).stdout)
        for p in out["required_phases"][: out["required_phases"].index("land")]:
            assert adv(state, p, cwd=root).returncode == 0, p
        assert adv(state, "land", "--pr", "7", cwd=root).returncode == 0
        assert "pull request: 7" in run(LIFECYCLE, "--state", state, "summary", cwd=root).stdout


def test_a_state_file_written_by_1_3_advances_to_release():
    """F6: no issue, no acceptance, no coordination settings in its config."""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = root / "s.json"
        out = json.loads(init(str(state), cwd=root).stdout)
        old = json.loads(state.read_text())
        for key in ("issue", "needs_acceptance"):
            old.pop(key)
        for key in ("tracker", "merge_via", "acceptance", "roles"):
            old["config"].pop(key)
        state.write_text(json.dumps(old))
        for p in out["required_phases"]:
            assert adv(str(state), p, cwd=root).returncode == 0, p
        assert run(LIFECYCLE, "--state", str(state), "summary", cwd=root).returncode == 0
        assert run(LIFECYCLE, "--state", str(state), "status", cwd=root).returncode == 0


# --- v1.4.1: the block is read from AGENTS.md too ---------------------------------------------


def test_a_block_in_agents_md_is_read():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = str(root / "s.json")
        (root / "AGENTS.md").write_text("# Rules\n\n" + TRACKER_BLOCK)
        r = init_issue(state, root, issue=None)
        assert r.returncode == 1 and "--issue" in r.stderr
        out = json.loads(init_issue(state, root).stdout)
        assert out["config"]["claude_md"].endswith("AGENTS.md")
        assert out["config"]["merge_via"] == "pull-request"


def test_claude_md_with_a_block_wins_over_agents_md():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = str(root / "s.json")
        (root / "AGENTS.md").write_text(TRACKER_BLOCK)
        (root / "CLAUDE.md").write_text(OVERRIDE_BLOCK)
        out = json.loads(init(state, tier="trivial", cwd=root).stdout)
        assert out["config"]["claude_md"].endswith("CLAUDE.md")
        assert "verify" in out["required_phases"]


def test_a_blockless_claude_md_does_not_hide_agents_md_beside_it():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        state = str(root / "s.json")
        (root / "CLAUDE.md").write_text("# Notes, no block\n")
        (root / "AGENTS.md").write_text(TRACKER_BLOCK)
        r = init_issue(state, root, issue=None)
        assert r.returncode == 1 and "--issue" in r.stderr


def test_a_blockless_agents_md_does_not_stop_the_search():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        sub = root / "pkg"
        sub.mkdir()
        state = str(root / "s.json")
        (root / "CLAUDE.md").write_text(OVERRIDE_BLOCK)
        (sub / "AGENTS.md").write_text("# Package notes, no block\n")
        out = json.loads(init(state, tier="trivial", cwd=sub).stdout)
        assert "verify" in out["required_phases"]
