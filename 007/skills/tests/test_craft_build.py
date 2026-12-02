"""Tests for the craft-build skill's craft-all.sh.

Pure logic only — manifest parse -> clone plan, app discovery, the --list dry run, and arg
handling — driven against a FIXTURE workspace tree in tmp_path. No network, no cargo, no real
packaging, so every test runs everywhere with nothing conditional.
"""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = str(ROOT / "craft-build" / "scripts" / "craft-all.sh")


def run(*args, env=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    return subprocess.run(["bash", SCRIPT, *args], capture_output=True, text=True, env=e)


def make_app(root: Path, name: str, version: str) -> None:
    """A dir that discovery must find: has packaging/macos/package.sh + a workspace version."""
    d = root / name
    (d / "packaging" / "macos").mkdir(parents=True)
    (d / "packaging" / "macos" / "package.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
    (d / "Cargo.toml").write_text(f'[workspace.package]\nversion = "{version}"\n')
    (d / ".git").mkdir()  # make it look cloned, so the manifest won't re-plan it


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "Craft"
    root.mkdir()
    make_app(root, "appone", "1.2.3")
    make_app(root, "apptwo", "0.9.0")
    # a sibling that is NOT an app (no packaging/macos/package.sh) must be ignored
    (root / "notanapp").mkdir()
    (root / "notanapp" / "README.md").write_text("not a buildable app\n")
    # manifest: appone present, appthree missing -> only appthree should be in the clone plan
    (root / "craft.manifest").write_text(
        "# name = remote\n"
        "appone    = git@example.com:org/appone.git\n"
        "appthree  = git@example.com:other/appthree.git\n"
        "\n"
        "# a comment line and a blank above are ignored\n"
    )
    return root


# --- arg handling ----------------------------------------------------------------------


def test_help():
    r = run("--help")
    assert r.returncode == 0
    assert "Usage:" in r.stdout
    for flag in ("--root", "--manifest", "--arch", "--list"):
        assert flag in r.stdout


def test_unknown_arg_errors():
    r = run("--bogus")
    assert r.returncode == 2
    assert "unknown argument" in r.stderr


def test_missing_root_is_a_clear_error(tmp_path):
    r = run("--root", str(tmp_path / "absent"), "--list")
    assert r.returncode == 1
    assert "root not found" in r.stderr


# --- discovery + clone planning (the --list dry run) -----------------------------------


def test_list_discovers_apps_and_ignores_non_apps(tree):
    r = run("--root", str(tree), "--list")
    assert r.returncode == 0, r.stderr
    build = r.stdout.split("would build")[1]
    assert "appone" in build
    assert "apptwo" in build
    assert "notanapp" not in build


def test_list_clone_plan_only_names_missing_repos(tree):
    r = run("--root", str(tree), "--list")
    assert r.returncode == 0, r.stderr
    clone = r.stdout.split("would clone")[1].split("would build")[0]
    # appthree is in the manifest but not on disk -> planned; appone is present -> not planned
    assert "appthree <- git@example.com:other/appthree.git" in clone
    assert "appone <-" not in clone


def test_list_only_filters_the_app_set(tree):
    r = run("--root", str(tree), "--only", "appone", "--list")
    assert r.returncode == 0, r.stderr
    build = r.stdout.split("would build")[1]
    assert "appone" in build
    assert "apptwo" not in build


def test_list_reports_resolved_root_manifest_and_arch(tree):
    r = run("--root", str(tree), "--arch", "universal", "--list")
    assert r.returncode == 0, r.stderr
    assert f"root:     {tree}" in r.stdout
    assert "craft.manifest" in r.stdout
    assert "arch:     universal" in r.stdout


def test_list_does_no_build_and_writes_no_report(tree):
    r = run("--root", str(tree), "--list")
    assert r.returncode == 0, r.stderr
    assert not (tree / "craft-all.report.txt").exists()


# --- deploy planning ---------------------------------------------------------------------


def test_list_deploy_off_by_default(tree):
    r = run("--root", str(tree), "--list")
    assert r.returncode == 0, r.stderr
    assert "deploy:   <off>" in r.stdout


def test_list_shows_deploy_dest_from_env(tree):
    r = run("--root", str(tree), "--list",
            env={"CRAFT_DEPLOY_DEST": "me@fs.example:/data/Software/Craft"})
    assert r.returncode == 0, r.stderr
    assert "deploy:   me@fs.example:/data/Software/Craft" in r.stdout


def test_list_shows_deploy_dest_from_flag(tree):
    r = run("--root", str(tree), "--deploy-dest", "me@fs.example:/pub", "--list")
    assert r.returncode == 0, r.stderr
    assert "deploy:   me@fs.example:/pub" in r.stdout


def test_deploy_flag_requires_a_destination(tree):
    """--deploy with no destination configured must fail loudly, not silently build-only."""
    r = run("--root", str(tree), "--deploy", "--list")
    assert r.returncode == 2
    assert "needs a destination" in r.stderr


def test_no_deploy_overrides_a_configured_dest(tree):
    r = run("--root", str(tree), "--no-deploy", "--list",
            env={"CRAFT_DEPLOY_DEST": "me@fs.example:/pub"})
    assert r.returncode == 0, r.stderr
    assert "deploy:   <off>" in r.stdout


# --- craft-fonts ref resolution (via the --list dry run) -------------------------------

SHA = "b076417b5880bd4154bd22f00695b1d28c6bea83"
SHA2 = "cc9269cd8d8258785dac603fba3122e5d2556795"


def add_fonts_pin_shsh(root: Path, app: str, sha: str) -> None:
    """Give an app a packaging/fonts.sh pin (the authoritative source, like lightcraft)."""
    (root / app / "packaging" / "fonts.sh").write_text(
        f"prepare_fonts() {{\n  local revision={sha}\n}}\n"
    )


def add_fonts_ci_ref(root: Path, app: str, sha: str, required: bool = False) -> None:
    """Pin craft-fonts only in the app's CI workflow (like designcraft/photocraft)."""
    wf = root / app / ".github" / "workflows"
    wf.mkdir(parents=True)
    body = f"jobs:\n  build:\n    with:\n      craft-fonts-ref: {sha}\n"
    if required:
        body += "      require-craft-fonts: true\n"
    (wf / "release.yml").write_text(body)


def test_list_resolves_fonts_pin_from_packaging_fonts_sh(tree):
    add_fonts_pin_shsh(tree, "appone", SHA)
    r = run("--root", str(tree), "--list")
    assert r.returncode == 0, r.stderr
    build = r.stdout.split("would build")[1]
    assert f"appone  (craft-fonts {SHA[:12]}" in build


def test_list_resolves_fonts_ref_from_ci_workflow(tree):
    add_fonts_ci_ref(tree, "apptwo", SHA2)
    r = run("--root", str(tree), "--list")
    assert r.returncode == 0, r.stderr
    build = r.stdout.split("would build")[1]
    assert f"apptwo  (craft-fonts {SHA2[:12]}" in build


def test_list_marks_required_fonts(tree):
    add_fonts_ci_ref(tree, "apptwo", SHA, required=True)
    r = run("--root", str(tree), "--list")
    assert r.returncode == 0, r.stderr
    build = r.stdout.split("would build")[1]
    assert "[required]" in build


def test_list_fonts_sh_pin_wins_over_ci_ref(tree):
    """packaging/fonts.sh is authoritative when both are present."""
    add_fonts_pin_shsh(tree, "appone", SHA)
    add_fonts_ci_ref(tree, "appone", SHA2)
    r = run("--root", str(tree), "--list")
    assert r.returncode == 0, r.stderr
    build = r.stdout.split("would build")[1]
    assert SHA[:12] in build
    assert SHA2[:12] not in build


def test_list_app_without_fonts_says_so(tree):
    r = run("--root", str(tree), "--list")
    assert r.returncode == 0, r.stderr
    build = r.stdout.split("would build")[1]
    assert "appone  (no craft-fonts)" in build


def test_list_unpinned_craft_fonts_consumer_uses_default_tip(tree):
    """An app whose CI checks out craft-fonts + exports CRAFT_FONTS_DIR but pins no sha
    (like solidcraft's empty env.CRAFT_FONTS_REF) resolves to the default-branch tip."""
    wf = tree / "apptwo" / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text(
        "jobs:\n  build:\n    steps:\n"
        "      - uses: actions/checkout@v4\n"
        "        with:\n"
        "          repository: storytold/craft-fonts\n"
        "          ref: ${{ env.CRAFT_FONTS_REF }}\n"
        "      - run: export CRAFT_FONTS_DIR=\"$PWD/craft-fonts\"\n"
    )
    r = run("--root", str(tree), "--list")
    assert r.returncode == 0, r.stderr
    build = r.stdout.split("would build")[1]
    assert "apptwo  (craft-fonts: default-branch tip)" in build


# --- waiting on a run: pid file + exit line (v1.2.1) -------------------------------------


def make_runnable_app(root: Path, name: str, rc: int) -> None:
    """An app whose package.sh records the pid file it saw while running, then exits rc."""
    make_app(root, name, "1.0.0")
    (root / name / "packaging" / "macos" / "package.sh").write_text(
        "#!/usr/bin/env bash\n"
        'cat "$(dirname "$0")/../../../craft-all.pid" > "$(dirname "$0")/../../saw-pid" 2>/dev/null\n'
        f"exit {rc}\n"
    )


def real_run(root: Path):
    return run("--root", str(root), "--no-pull", "--no-deploy")


def test_run_writes_pid_file_while_running_and_removes_it_after(tmp_path):
    root = tmp_path / "Craft"; root.mkdir()
    make_runnable_app(root, "appone", 0)
    r = real_run(root)
    assert r.returncode == 0, r.stderr
    saw = (root / "appone" / "saw-pid").read_text().strip()
    assert saw.isdigit() and int(saw) > 1          # the pid file existed, with a pid, mid-run
    assert not (root / "craft-all.pid").exists()   # and is gone once the run ends


def test_report_ends_with_an_exit_line_counting_failed_apps(tmp_path):
    root = tmp_path / "Craft"; root.mkdir()
    make_runnable_app(root, "appone", 0)
    make_runnable_app(root, "apptwo", 7)
    r = real_run(root)
    last = (root / "craft-all.report.txt").read_text().strip().splitlines()[-1]
    assert last.startswith("craft-all exit rc=0 failed=1"), last
    assert "apptwo" in r.stdout and "rc=7" in r.stdout


def test_exit_line_reports_zero_failed_when_everything_built(tmp_path):
    root = tmp_path / "Craft"; root.mkdir()
    make_runnable_app(root, "appone", 0)
    real_run(root)
    last = (root / "craft-all.report.txt").read_text().strip().splitlines()[-1]
    assert last.startswith("craft-all exit rc=0 failed=0"), last


def test_list_writes_no_pid_file(tree):
    run("--root", str(tree), "--list")
    assert not (tree / "craft-all.pid").exists()


def test_skill_does_not_tell_agents_to_wait_with_pgrep():
    """The instruction this release removed must not creep back as the way to wait."""
    skill = (ROOT / "craft-build" / "SKILL.md").read_text()
    assert "kill -0" in skill and "craft-all exit rc=" in skill
    assert "poll `pgrep" not in skill
