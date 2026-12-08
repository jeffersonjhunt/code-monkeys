"""primate-pull and the primate push scripts after g.deceiver forge F4: no registry named in this public repo (exit 2
without one), ECR refused (exit 2), FILE-based pull auth (`primate-pull --login`: 0600, no credsStore, the secret on
stdin only), and pushes through a throwaway DOCKER_CONFIG (no credential = exit 8, nothing built). A stub docker on
PATH records every call and the DOCKER_CONFIG it ran with.

    uv run --no-project --with pytest pytest -q tests/test_registry.py
"""
from __future__ import annotations

import base64
import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
PP = REPO / "bin" / "primate-pull"
ECR = "000000000000.dkr.ecr.us-east-1.amazonaws.com"     # a fake account: the refusal matches by pattern
REG = "registry.example:8443"
DOCKER = r'''#!/bin/sh
printf '%s cfg=%s\n' "$*" "${DOCKER_CONFIG:-none}" >> "$STUB/calls"
case "$1" in
  version) exit 0 ;;
  image) [ -e "$STUB/have-$(echo "$3" | tr '/:' '__')" ] && exit 0; exit 1 ;;
  pull) [ -s "$DOCKER_CONFIG/config.json" ] || { echo "unauthorized" >&2; exit 1; }; exit 0 ;;
  login) cat > "$STUB/stdin"; exit 0 ;;
esac
exit 0
'''


@pytest.fixture
def env(tmp_path):
    b = tmp_path / "bin"; b.mkdir(); (b / "docker").write_text(DOCKER); (b / "docker").chmod(0o755)
    home = tmp_path / "home"; home.mkdir()
    e = {k: v for k, v in os.environ.items() if not k.startswith(("CODEMONKEYS_", "GD_REGISTRY", "CM_"))}
    (tmp_path / "shm").mkdir()
    e.update(PATH=f"{b}:{os.environ['PATH']}", STUB=str(tmp_path), HOME=str(home), CM_SHM=str(tmp_path / "shm"))
    return tmp_path, home, e


def have(t, ref):
    (t / ("have-" + ref.replace("/", "_").replace(":", "_"))).write_text("")


def conf(home, reg=REG):
    d = home / ".config" / "code-monkeys"; d.mkdir(parents=True, exist_ok=True)
    (d / "registry.conf").write_text(f"CODEMONKEYS_REGISTRY={reg}\n")


def run(cmd, e, stdin=None):
    r = subprocess.run(cmd, capture_output=True, text=True, env=e, input=stdin, timeout=60)
    return r.returncode, r.stdout + r.stderr


def test_all_local_needs_no_registry_so_the_shims_keep_working(env):
    t, home, e = env
    have(t, "nyckel:latest")
    rc, out = run([str(PP), "nyckel"], e)
    assert rc == 0, out
    assert "pull" not in (t / "calls").read_text()


def path_without(tmp_path, *names):
    """A PATH dir linking every command on the real PATH except `names` (docker, sudo): sudo must go
    too, or `sudo -n docker` finds the container's own docker through secure_path."""
    d = tmp_path / "nodocker"; d.mkdir(exist_ok=True)
    for p in os.environ["PATH"].split(":"):
        if not os.path.isdir(p):
            continue
        for n in os.listdir(p):
            if n not in names and not (d / n).exists():
                (d / n).symlink_to(os.path.join(p, n))
    return str(d)


@pytest.mark.parametrize("mode", [[], ["--check"], ["--force"]])
def test_no_docker_cli_says_so_instead_of_exiting_silently(env, mode):
    t, home, e = env
    conf(home)
    e["PATH"] = path_without(t, "docker", "sudo")
    rc, out = run([str(PP), *mode, "nyckel"], e)
    assert rc == 1
    assert "docker not found on PATH" in out, out


def test_an_unreachable_daemon_says_so_instead_of_exiting_silently(env):
    t, home, e = env
    b = t / "bin"
    (b / "docker").write_text("#!/bin/sh\nexit 1\n")             # the CLI is there; the daemon is not
    e["PATH"] = f"{b}:{path_without(t, 'docker', 'sudo')}"
    rc, out = run([str(PP), "nyckel"], e)
    assert rc == 1
    assert "cannot reach a docker daemon" in out, out


def test_no_registry_configured_is_exit_2_and_ecr_is_refused(env):
    t, home, e = env
    rc, out = run([str(PP), "minion"], e)
    assert rc == 2 and "no registry configured" in out, out
    conf(home, ECR)
    rc, out = run([str(PP), "minion"], e)
    assert rc == 2 and "REFUSED" in out and "pull" not in (t / "calls").read_text()
    rc, out = run([str(PP), "--registry"], dict(e, CODEMONKEYS_REGISTRY=REG))
    assert rc == 0 and out.strip() == REG, "the env wins over the file"


def test_login_writes_a_0600_file_credential_without_a_keychain(env):
    t, home, e = env
    conf(home)
    rc, out = run([str(PP), "--login"], e, stdin="robotSECRET\n")
    assert rc == 0 and "robotSECRET" not in out, out
    d = home / ".config/code-monkeys/docker"
    cfg = json.loads((d / "config.json").read_text())
    assert set(cfg) == {"auths"}, "no credsStore / credHelpers: docker must read the file"
    assert base64.b64decode(cfg["auths"][REG]["auth"]).decode() == "robot$primate-pull:robotSECRET"
    assert stat.S_IMODE((d / "config.json").stat().st_mode) == 0o600 and stat.S_IMODE(d.stat().st_mode) == 0o700
    rc, out = run([str(PP), "--login"], e, stdin="")
    assert rc == 1 and "no secret" in out


def test_a_pull_uses_the_file_credential_and_tags_it(env):
    t, home, e = env
    conf(home)
    rc, out = run([str(PP), "minion"], e)
    assert rc == 1 and "--login" in out, "no credential: say how to store it"
    run([str(PP), "--login"], e, stdin="robotSECRET\n")
    rc, out = run([str(PP), "minion"], e)
    assert rc == 0, out
    calls = (t / "calls").read_text()
    assert f"pull -q {REG}/codemonkeys/minion:latest cfg={home}/.config/code-monkeys/docker" in calls, calls
    assert f"tag {REG}/codemonkeys/minion:latest minion:latest" in calls


def test_force_repulls_even_when_the_image_is_already_local(env):
    """The gap plain pull cannot close: refresh a stale :latest that is already present."""
    t, home, e = env
    conf(home)
    run([str(PP), "--login"], e, stdin="robotSECRET\n")
    have(t, "minion:latest")                       # already local — plain `primate-pull minion` would skip it
    rc, out = run([str(PP), "--force", "minion"], e)
    assert rc == 0, out
    calls = (t / "calls").read_text()
    assert f"pull -q {REG}/codemonkeys/minion:latest" in calls   # forced the pull despite being present
    assert f"tag {REG}/codemonkeys/minion:latest minion:latest" in calls
    assert "minion: pulled" in out


def test_force_without_a_credential_says_how_to_store_one(env):
    t, home, e = env
    conf(home)
    rc, out = run([str(PP), "--force", "minion"], e)
    assert rc == 1 and "--login" in out


def test_check_and_force_need_at_least_one_image(env):
    t, home, e = env
    conf(home)
    assert run([str(PP), "--check"], e)[0] == 2
    assert run([str(PP), "--force"], e)[0] == 2


def test_check_reports_a_missing_image_without_touching_the_registry(env):
    t, home, e = env
    conf(home)
    rc, out = run([str(PP), "--check", "ghost"], e)   # ghost:latest is not local
    assert "ghost: missing" in out


def test_check_degrades_to_unknown_when_the_registry_is_unreachable(env):
    """registry.example does not resolve (reserved TLD), so the remote digest fails: unknown, not a crash."""
    t, home, e = env
    conf(home)
    have(t, "minion:latest")
    rc, out = run([str(PP), "--check", "minion"], e)
    assert "minion: unknown" in out and rc == 1


def test_a_symlinked_shim_finds_its_lib(env):
    t, home, e = env
    link = home / ".local/bin"; link.mkdir(parents=True)
    (link / "primate-pull").symlink_to(PP)
    have(t, "nyckel:latest")
    assert run([str(link / "primate-pull"), "nyckel"], e)[0] == 0


@pytest.mark.parametrize("script", ["build-push.sh", "manifest-push.sh"])
def test_push_scripts_refuse_without_a_registry_an_ecr_host_or_a_credential(env, script):
    t, home, e = env
    s = str(REPO / "primates" / script)
    assert run(["bash", s, "minion"], e)[0] == 2
    rc, out = run(["bash", s, "minion"], dict(e, CODEMONKEYS_REGISTRY=REG, ECR_REGISTRY=ECR))
    assert rc == 2 and "REFUSED" in out
    rc, out = run(["bash", s, "minion"], dict(e, CODEMONKEYS_REGISTRY=REG))
    assert rc == 8 and "no push credential" in out, out
    calls = (t / "calls").read_text() if (t / "calls").exists() else ""
    assert "push" not in calls and "imagetools create" not in calls


def test_push_logs_in_to_a_throwaway_config_with_the_secret_on_stdin(env):
    t, home, e = env
    (t / "robot").write_text("pushSECRET\n")
    s = str(REPO / "primates" / "manifest-push.sh")
    rc, out = run(["bash", s, "minion"], dict(e, CODEMONKEYS_REGISTRY=REG, GD_REGISTRY_PASSWORD_FILE=str(t / "robot")))
    assert rc == 0, out
    calls = (t / "calls").read_text()
    login = [c for c in calls.splitlines() if c.startswith("login")][0]
    assert f"--password-stdin {REG}" in login and "cfg=none" not in login and str(home / ".docker") not in login
    assert "pushSECRET" not in calls + out and (t / "stdin").read_text() == "pushSECRET\n"
    tmpcfg = login.split("cfg=")[1]
    assert not Path(tmpcfg).exists(), "the throwaway DOCKER_CONFIG is removed on exit"


def test_this_public_repo_names_no_real_aws_account():
    """Review minor 6: the refusal is by pattern, so nothing here needs the fleet's account id."""
    acct = "5211" + "47433280"
    r = subprocess.run(["git", "-C", str(REPO), "grep", "-n", acct], capture_output=True, text=True)
    assert r.returncode == 1 and r.stdout == "", r.stdout


def test_the_push_login_lives_in_shm_and_is_shredded(env):
    """Review nit A: cm_push_login's DOCKER_CONFIG is a 0700 dir under /dev/shm (CM_SHM here), gone on exit."""
    t, home, e = env
    (t / "robot").write_text("pushSECRET\n")
    rc, out = run(["bash", str(REPO / "primates" / "manifest-push.sh"), "minion"],
                  dict(e, CODEMONKEYS_REGISTRY=REG, GD_REGISTRY_PASSWORD_FILE=str(t / "robot")))
    assert rc == 0, out
    login = [c for c in (t / "calls").read_text().splitlines() if c.startswith("login")][0]
    assert login.split("cfg=")[1].startswith(str(t / "shm") + "/cm-push."), login
    assert list((t / "shm").iterdir()) == []


def test_the_retired_ecr_entries_go_credhelpers_and_auths_and_nothing_else_is_rewritten(tmp_path):
    """Review nit B: setup and upgrade-home.sh drop ECR credHelpers AND auths entries (any account, fips too), keep the
    rest, and leave the file untouched (same inode, same mtime) when there is nothing to drop."""
    f = tmp_path / "config.json"
    f.write_text(json.dumps({"credHelpers": {ECR: "ecr-login", "x.io": "y"}, "auths": {ECR: {"auth": "eA=="},
                 "123456789012.dkr.ecr-fips.us-west-2.amazonaws.com": {}, "ghcr.io": {}}, "credsStore": "desktop"}))
    lib = REPO / "primates" / "registry-lib.sh"
    r = subprocess.run(["bash", "-c", f'. {lib} && cm_drop_ecr_entries "$1"', "_", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads(f.read_text()) == {"credHelpers": {"x.io": "y"}, "auths": {"ghcr.io": {}}, "credsStore": "desktop"}
    st = f.stat()
    r = subprocess.run(["bash", "-c", f'. {lib} && cm_drop_ecr_entries "$1"', "_", str(f)], capture_output=True, text=True)
    assert r.returncode == 0 and "nothing to remove" in r.stdout
    assert (f.stat().st_ino, f.stat().st_mtime_ns) == (st.st_ino, st.st_mtime_ns), "no rewrite when nothing changes"
    for script in ("setup", "primates/upgrade-home.sh"):
        assert "cm_drop_ecr_entries" in (REPO / script).read_text(), script


# --- embedded: vasm comes from the last image that built it (upstream's download went away 2026-11-20) -------------

VASM_DIGEST = "sha256:07e6c75999dc6323141bc5b8f5bacf9c80b0abcc241c2ea439be521c4a498d89"


def make_embedded(e):
    return run(["make", "-s", "-C", str(REPO / "primates"), "embedded.build"], e)


def test_embedded_without_a_registry_exits_2_before_docker(env):
    t, home, e = env
    rc, out = make_embedded(e)
    assert rc != 0 and "no registry configured" in out, out
    assert not (t / "calls").exists(), (t / "calls").read_text()


def test_embedded_pulls_the_pinned_vasm_image_with_the_pull_login_then_builds_with_it(env):
    t, home, e = env
    conf(home)
    d = home / ".config" / "code-monkeys" / "docker"; d.mkdir(parents=True)
    (d / "config.json").write_text('{"auths": {"x": {"auth": "eA=="}}}')
    rc, out = make_embedded(e)
    assert rc == 0, out
    calls = (t / "calls").read_text().splitlines()
    src = f"{REG}/codemonkeys/embedded@{VASM_DIGEST}"
    assert calls[0] == f"pull -q {src} cfg={d}", calls          # the pull uses the primate-pull login
    assert calls[1].startswith("buildx build") and f"VASM_FROM={src}" in calls[1] and "-t embedded:latest" in calls[1]
    assert "cfg=none" in calls[1]                                # the build keeps the caller's own docker config


def test_embedded_stops_when_the_vasm_image_cannot_be_pulled(env):
    t, home, e = env
    conf(home)                                                  # a registry, but no primate-pull login
    rc, out = make_embedded(e)
    assert rc != 0 and "primate-pull --login" in out, out
    assert not any(c.startswith("buildx") for c in (t / "calls").read_text().splitlines())


def test_embedded_dockerfile_downloads_nothing_and_names_no_host():
    s = (REPO / "primates" / "embedded.dockerfile").read_text()
    assert "curl" not in s and "hasenbraten" not in s.split("went away")[1]     # only the history comment names it
    assert "ARG VASM_FROM" in s and "COPY --from=vasm /usr/local/bin/vasm6502_oldstyle" in s
    assert "tworivers" not in s
    assert VASM_DIGEST in (REPO / "primates" / "Makefile").read_text()
