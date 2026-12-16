"""Tests for the primate-refresh skill's script.

The seam is PRIMATE_REFRESH_SSH: a stub `ssh` that drops the options and the target and runs the remote script
LOCALLY under bash, against a fixture HOME (a code-monkeys checkout cloned from a fixture origin, a registry.conf)
with fake `docker`, `curl`, `uname` and `nvidia-smi` on PATH, and a fake primates/build-push.sh / manifest-push.sh
that record what they were given. So the real remote scripts run; nothing touches a network, a registry or docker,
and every gate is seen to refuse.
"""

import os
import stat
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = str(ROOT / "primate-refresh" / "scripts" / "primate-refresh")
SECRET = "s3cret-robot-token-never-in-argv"


def sh(path: Path, body: str) -> None:
    path.write_text("#!/usr/bin/env bash\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def git(cwd, *a):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t"})


@pytest.fixture
def F(tmp_path: Path):
    home = tmp_path / "home"; home.mkdir()
    log = tmp_path / "log"; log.mkdir()
    bin_ = tmp_path / "bin"; bin_.mkdir()
    gpu = tmp_path / "gpubin"; gpu.mkdir()
    # origin + checkout with fake publish scripts
    src = tmp_path / "src"; src.mkdir()
    git(src, "init", "-q", "-b", "master")
    (src / "primates").mkdir()
    sh(src / "primates" / "build-push.sh",
       f'printf "%s|%s|%s|%s\\n" "$BUILD_ARGS" "$*" "$(cat "$GD_REGISTRY_PASSWORD_FILE" 2>/dev/null)" '
       f'"${{LLAMA_CPP_VERSION:-}},${{VLLM_VERSION:-}}" >> {log}/build-push\n'
       'exit ${FAKE_BUILD_RC:-0}\n')
    sh(src / "primates" / "manifest-push.sh", f'printf "%s|%s\\n" "$*" "$(cat)" >> {log}/manifest-push\n')
    (src / "primates" / "registry-lib.sh").write_text(
        'cm_registry() { sed -n "s/^CODEMONKEYS_REGISTRY=//p" "$HOME/.config/code-monkeys/registry.conf"; }\n'
        'cm_docker_config() { printf "%s\\n" "$HOME/.config/code-monkeys/docker"; }\n')
    # the real publish scripts are mode 644 in git: the fakes are too, so a run as ./x.sh fails here as it did on the hosts
    for f in ("build-push.sh", "manifest-push.sh"):
        (src / "primates" / f).chmod(0o644)
    git(src, "add", "-A"); git(src, "commit", "-q", "-m", "init")
    origin = tmp_path / "origin.git"
    git(tmp_path, "clone", "-q", "--bare", str(src), str(origin))
    git(tmp_path, "clone", "-q", str(origin), str(home / "cm"))
    (home / ".config" / "code-monkeys").mkdir(parents=True)
    (home / ".config" / "code-monkeys" / "registry.conf").write_text("CODEMONKEYS_REGISTRY=reg.example:8443\n")
    # fakes
    sh(bin_ / "ssh", f'while [ "$1" = -o ]; do shift 2; done\necho "$1" >> {log}/hosts; shift\n'
                     f'printf "%s\\n" "$*" >> {log}/argv\nexec bash -c "$*"\n')
    sh(bin_ / "uname", '[ "$1" = -m ] && { echo "${FAKE_UNAME:-aarch64}"; exit 0; }; exec /usr/bin/uname "$@"\n')
    sh(bin_ / "curl", 'printf "%s" "${FAKE_TLS:-401}"\n')
    sh(bin_ / "docker",
       'case "$1" in version) echo 29.0.0 ;;\n'
       '  buildx) img=${4##*/codemonkeys/}; img=${img%:latest}; f="$FAKE_IT/$img.json"; [ -f "$f" ] && cat "$f" || { echo "not found" >&2; exit 1; } ;;\n'
       'esac\n')
    sh(gpu / "nvidia-smi", "echo GPU\n")
    secret = tmp_path / "secret"; secret.write_text(SECRET + "\n"); secret.chmod(0o600)
    it = tmp_path / "it"; it.mkdir()
    env = {
        "HOME": str(home), "PATH": f"{bin_}:{os.environ['PATH']}", "PRIMATE_REFRESH_SSH": str(bin_ / "ssh"),
        "PRIMATE_REFRESH_CONF": str(tmp_path / "none.conf"), "CM_DIR": "~/cm", "CM_REF": "origin/master",
        "LOG_DIR": "runs", "CPU_ARM64_HOST": "armbox", "FAKE_IT": str(it),
        # the script's remote preamble puts /usr/local/bin FIRST; where that holds a real docker (inside a primate,
        # a Mac with Docker Desktop) it would be found before the fake above and verify would ask a real registry.
        # (Not "": run() drops empty values, which would silently restore the default.)
        "PRIMATE_REFRESH_PATH_PREFIX": str(bin_),
    }
    for k in ("CPU_AMD64_HOST", "GPU_AMD64_HOST", "GPU_ARM64_HOST", "GD_REGISTRY_PASSWORD_FILE", "PUSH_SECRET_FILE",
              "BUSY_CHECK_CMD", "MANIFEST_HOST"):
        env[k] = ""
    return {"tmp": tmp_path, "home": home, "log": log, "env": env, "gpu": gpu, "secret": secret, "it": it}


def run(F, *args, **extra):
    e = {**os.environ, **F["env"], **{k: str(v) for k, v in extra.items()}}
    for k in [k for k, v in e.items() if v == ""]:
        del e[k]
    return subprocess.run(["bash", SCRIPT, *args], capture_output=True, text=True, env=e, timeout=60)


def logged(F, name):
    p = F["log"] / name
    return p.read_text() if p.exists() else ""


# --- usage and config ---------------------------------------------------------------------------------------------

def test_help():
    r = subprocess.run(["bash", SCRIPT, "--help"], capture_output=True, text=True)
    assert r.returncode == 0 and "Usage: primate-refresh" in r.stdout


def test_no_command_and_unknown_command_are_usage_errors(F):
    assert run(F).returncode == 2
    assert run(F, "bogus").returncode == 2


def test_no_checkout_or_no_host_is_a_config_error_before_any_ssh(F):
    r = run(F, "plan", CM_DIR="")
    assert r.returncode == 2 and "CM_DIR" in r.stderr
    r = run(F, "preflight", CPU_ARM64_HOST="")
    assert r.returncode == 2 and "no leg has a host" in r.stderr
    assert logged(F, "hosts") == ""


def test_the_config_file_is_read_and_env_wins(F):
    conf = F["tmp"] / "pr.conf"
    conf.write_text("CPU_AMD64_HOST=from-file\nCPU_ARM64_HOST=file-arm\n")
    r = run(F, "plan", PRIMATE_REFRESH_CONF=conf)
    assert r.returncode == 0, r.stderr
    assert "from-file" in r.stdout and "armbox" in r.stdout and "file-arm" not in r.stdout   # env CPU_ARM64_HOST wins


def test_plan_defaults_spark_bench_to_amd64_only_and_samba_is_retired(F):
    r = run(F, "plan", CPU_AMD64_HOST="x86box")
    lines = r.stdout.splitlines()
    amd = next(l for l in lines if l.strip().startswith("cpu-amd64"))
    arm = next(l for l in lines if l.strip().startswith("cpu-arm64"))
    assert "spark-bench" in amd and "samba" not in amd           # samba retired 2026-11-20
    assert "spark-bench" not in arm and "samba" not in arm and "nyckel" in arm and "rust" in arm


# --- preflight: each gate seen to refuse --------------------------------------------------------------------------

def test_preflight_passes_on_a_clean_matching_host(F):
    r = run(F, "preflight")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ok      cpu-arm64 on armbox" in r.stdout


@pytest.mark.parametrize("extra,why", [
    ({"FAKE_UNAME": "x86_64"}, "arch is amd64, the leg needs arm64"),
    ({"CM_REF": "origin/nope"}, "does not resolve"),
    ({"FAKE_TLS": "000"}, "does not answer over TLS"),
    ({"BUSY_CHECK_CMD": "echo pods on {host}; exit 1"}, "busy (BUSY_CHECK_CMD): pods on armbox"),
])
def test_preflight_refuses(F, extra, why):
    r = run(F, "preflight", **extra)
    assert r.returncode == 1 and why in r.stdout, r.stdout + r.stderr


def test_preflight_refuses_a_dirty_checkout_and_an_ecr_registry(F):
    (F["home"] / "cm" / "primates" / "build-push.sh").write_text("#!/bin/sh\n# local edit\n")
    (F["home"] / ".config" / "code-monkeys" / "registry.conf").write_text(
        "CODEMONKEYS_REGISTRY=123.dkr.ecr.us-east-1.amazonaws.com\n")
    r = run(F, "preflight")
    assert r.returncode == 1
    assert "modified tracked file" in r.stdout and "names ECR" in r.stdout


def test_preflight_refuses_a_checkout_that_cannot_fast_forward(F):
    co = F["home"] / "cm"
    (co / "local.txt").write_text("x\n"); git(co, "add", "local.txt"); git(co, "commit", "-q", "-m", "local only")
    r = run(F, "preflight")
    assert r.returncode == 1 and "cannot fast-forward" in r.stdout


def test_allow_busy_turns_the_busy_refusal_into_a_warning(F):
    r = run(F, "preflight", "--allow-busy", BUSY_CHECK_CMD="exit 1")
    assert r.returncode == 0 and "busy, allowed" in r.stdout, r.stdout + r.stderr


def test_a_gpu_leg_needs_nvidia_and_the_memory(F):
    base = {"CPU_ARM64_HOST": "", "GPU_ARM64_HOST": "gpubox"}
    r = run(F, "preflight", **base)
    assert r.returncode == 1 and "no nvidia-smi" in r.stdout
    gp = f'{F["gpu"]}:{F["env"]["PATH"]}'
    r = run(F, "preflight", PATH=gp, GPU_ARM64_MIN_MEM_GIB=10**7, **base)
    assert r.returncode == 1 and "MemAvailable" in r.stdout
    r = run(F, "preflight", PATH=gp, GPU_ARM64_MIN_MEM_GIB=0, **base)
    assert r.returncode == 0, r.stdout + r.stderr


def test_an_unreachable_host_is_refused_never_ok(F):
    sh(F["tmp"] / "deadssh", 'echo "ssh: connect to host: No route to host" >&2; exit 255\n')
    r = run(F, "preflight", PRIMATE_REFRESH_SSH=F["tmp"] / "deadssh")
    assert r.returncode == 1 and "could not probe" in r.stdout


# --- sync -----------------------------------------------------------------------------------------------------------

def test_sync_fast_forwards_and_refuses_dirty(F):
    src = F["tmp"] / "src"
    (src / "new.txt").write_text("n\n"); git(src, "add", "new.txt"); git(src, "commit", "-q", "-m", "second")
    git(src, "push", "-q", str(F["tmp"] / "origin.git"), "master")
    r = run(F, "sync")
    assert r.returncode == 0 and "now at" in r.stdout and "second" in r.stdout, r.stdout + r.stderr
    (F["home"] / "cm" / "new.txt").write_text("edited\n")
    r = run(F, "sync")
    assert r.returncode == 1 and "dirty checkout" in r.stdout


# --- start: the secret crosses on stdin only ----------------------------------------------------------------------

def wait_finished(F, timeout=20):
    runs = F["home"] / "runs"
    end = time.time() + timeout
    while time.time() < end:
        logs = list(runs.glob("*.log")) if runs.exists() else []
        if logs and "FINISHED" in logs[0].read_text():
            return logs[0].read_text()
        time.sleep(0.2)
    raise AssertionError("the detached run never finished")


def test_start_without_a_secret_exits_8_and_never_reaches_a_host(F):
    r = run(F, "start", "cpu-arm64")
    assert r.returncode == 8 and "no push secret" in r.stderr
    assert logged(F, "hosts") == ""


def test_start_rejects_unknown_and_hostless_legs(F):
    assert run(F, "start", "gpu-sparc", GD_REGISTRY_PASSWORD_FILE=F["secret"]).returncode == 2
    assert run(F, "start", "gpu-amd64", GD_REGISTRY_PASSWORD_FILE=F["secret"]).returncode == 2


def test_start_runs_the_leg_detached_with_the_secret_on_stdin_only_and_shreds_it(F):
    r = run(F, "start", "cpu-arm64", GD_REGISTRY_PASSWORD_FILE=F["secret"])
    assert r.returncode == 0 and "started pid=" in r.stdout, r.stdout + r.stderr
    out = wait_finished(F)
    assert "FINISHED rc=0" in out
    args, images, seen, pins = logged(F, "build-push").strip().split("|")
    assert pins == ","                          # no leg pins configured -> no version env reaches the build
    assert seen == SECRET                       # build-push.sh read it from GD_REGISTRY_PASSWORD_FILE
    assert "codemonkey" in images and "spark-bench" not in images
    assert SECRET not in logged(F, "argv")      # never on ssh's argv
    assert SECRET not in out                    # never in the run log
    assert not list(Path("/dev/shm").glob("primate-refresh.*")) or all(
        not (p / "s").exists() for p in Path("/dev/shm").glob("primate-refresh.*")), "secret dir left behind"


def test_two_legs_on_one_host_run_in_order_with_their_own_build_args(F):
    r = run(F, "start", "cpu-arm64", "gpu-arm64", GPU_ARM64_HOST="armbox", GPU_ARM64_BUILD_ARGS="--build-arg X=1",
            GD_REGISTRY_PASSWORD_FILE=F["secret"])
    assert r.returncode == 0, r.stdout + r.stderr
    wait_finished(F)
    calls = logged(F, "build-push").strip().splitlines()
    assert len(calls) == 2
    assert calls[0].split("|")[1].startswith("codemonkey") and calls[0].split("|")[0] == ""
    assert calls[1].split("|")[0] == "--build-arg X=1" and "cuda-vllm" in calls[1].split("|")[1]


def test_a_failed_leg_stops_the_rest_and_status_reports_the_rc(F):
    r = run(F, "start", "cpu-arm64", "gpu-arm64", GPU_ARM64_HOST="armbox", FAKE_BUILD_RC=3,
            GD_REGISTRY_PASSWORD_FILE=F["secret"])
    assert r.returncode == 0
    out = wait_finished(F)
    assert "leg cpu-arm64 FAILED rc=3" in out and "FINISHED rc=3" in out
    assert len(logged(F, "build-push").strip().splitlines()) == 1
    s = run(F, "status")
    assert "FINISHED rc=3" in s.stdout, s.stdout + s.stderr


# --- manifest + verify ------------------------------------------------------------------------------------------------

def test_manifest_names_every_leg_image_once_with_the_secret_on_stdin(F):
    r = run(F, "manifest", CPU_AMD64_HOST="x86box", GD_REGISTRY_PASSWORD_FILE=F["secret"])
    assert r.returncode == 0, r.stdout + r.stderr
    names, stdin = logged(F, "manifest-push").strip().split("|")
    assert stdin == SECRET and SECRET not in logged(F, "argv")
    words = names.split()
    assert len(words) == len(set(words)) and "samba" not in words and "nyckel" in words


def write_it(F, img, plats):
    import json
    (F["it"] / f"{img}.json").write_text(json.dumps(
        {f"linux/{a}": {"architecture": a, "created": c} for a, c in plats.items()}))


def test_verify_checks_arches_and_since(F):
    env = {"CPU_ARM64_IMAGES": "claude", "CPU_AMD64_HOST": "x86box", "CPU_AMD64_IMAGES": "claude spark-bench"}
    write_it(F, "claude", {"amd64": "2026-11-20T10:00:00Z", "arm64": "2026-11-20T11:00:00Z"})
    write_it(F, "spark-bench", {"amd64": "2026-11-20T10:30:00Z"})
    r = run(F, "verify", **env)
    assert r.returncode == 0, r.stdout + r.stderr
    r = run(F, "verify", "--since", "2026-11-20T10:45:00", **env)
    assert r.returncode == 1 and "STALE claude" in r.stdout and "amd64 built" in r.stdout
    write_it(F, "claude", {"amd64": "2026-11-20T10:00:00Z"})
    r = run(F, "verify", **env)
    assert r.returncode == 1 and "missing/old: arm64" in r.stdout
    (F["it"] / "spark-bench.json").unlink()
    r = run(F, "verify", **env)
    assert r.returncode == 1 and "MISSING spark-bench" in r.stdout


def test_preflight_refuses_while_a_build_runs_and_never_counts_its_own_probe(F):
    # the probe's own command line holds the pattern; it must not count itself (it did, once: every host read "busy")
    assert run(F, "preflight").returncode == 0
    # a real run's command line is "bash ./build-push.sh ..." (the runner, or the script's own shebang). Anything that
    # merely MENTIONS the name -- this test's parent shell, an editor -- must not count (it did: the tests flaked)
    d = F["tmp"] / "running"; d.mkdir()
    (d / "build-push.sh").write_text("sleep 30\n")
    p = subprocess.Popen(["bash", "./build-push.sh", "codemonkey"], cwd=d, start_new_session=True)
    noise = subprocess.Popen(["bash", "-c", "sleep 30; true # ./build-push.sh mentioned only"], start_new_session=True)
    try:
        r = run(F, "preflight")
        assert r.returncode == 1 and "already running" in r.stdout, r.stdout + r.stderr
        os.killpg(p.pid, 9); p.wait()
        r = run(F, "preflight")                       # only the mention is left: not a running build
        assert r.returncode == 0, r.stdout + r.stderr
    finally:
        for q in (p, noise):
            try:
                os.killpg(q.pid, 9)
            except ProcessLookupError:
                pass
            q.wait()


def test_a_missing_checkout_is_named_as_such(F):
    r = run(F, "preflight", CM_DIR="~/nope")
    assert r.returncode == 1 and "no checkout at ~/nope" in r.stdout, r.stdout


def test_an_unquoted_tilde_in_the_config_is_warned_about(F):
    conf = F["tmp"] / "pr.conf"
    conf.write_text("CM_DIR=~/cm\n")
    r = run(F, "plan", PRIMATE_REFRESH_CONF=conf, CM_DIR="")
    assert r.returncode == 0 and "under THIS machine's home" in r.stderr and "CM_DIR='~/cm'" in r.stderr, r.stderr


def test_a_busy_check_that_reads_stdin_does_not_swallow_the_other_legs(F):
    # a real BUSY_CHECK_CMD runs ssh, which reads stdin: it once ate the leg list, so later legs were never checked
    r = run(F, "preflight", GPU_ARM64_HOST="armbox", GPU_ARM64_MIN_MEM_GIB=0, PATH=f'{F["gpu"]}:{F["env"]["PATH"]}',
            BUSY_CHECK_CMD="cat > /dev/null; exit 0")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ok      cpu-arm64" in r.stdout and "ok      gpu-arm64" in r.stdout, r.stdout


def test_a_leg_after_a_refused_one_is_judged_on_its_own(F):
    # once any leg failed, every later leg -- refused or not -- also printed "ok"
    r = run(F, "preflight", CPU_AMD64_HOST="x86box", FAKE_UNAME="aarch64")      # amd64 leg refused (arch), arm64 ok
    assert r.returncode == 1
    lines = r.stdout.splitlines()
    assert any(l.startswith("  REFUSED cpu-amd64") for l in lines)
    assert not any(l.startswith("  ok      cpu-amd64") for l in lines), r.stdout
    assert any(l.startswith("  ok      cpu-arm64") for l in lines), r.stdout


def test_start_refuses_a_host_already_building_and_starts_nothing(F):
    d = F["tmp"] / "running"; d.mkdir()
    (d / "build-push.sh").write_text("sleep 30\n")
    p = subprocess.Popen(["bash", "./build-push.sh", "codemonkey"], cwd=d, start_new_session=True)
    try:
        r = run(F, "start", "cpu-arm64", GD_REGISTRY_PASSWORD_FILE=F["secret"])
        assert r.returncode == 1 and "already running" in r.stdout and "nothing was started" in r.stderr, r.stdout + r.stderr
        assert not (F["home"] / "runs").exists()          # no run was started, no log written
    finally:
        os.killpg(p.pid, 9); p.wait()
    r = run(F, "start", "cpu-arm64", GD_REGISTRY_PASSWORD_FILE=F["secret"])
    assert r.returncode == 0, r.stdout + r.stderr
    wait_finished(F)


def test_start_refuses_when_it_cannot_ask_a_host(F):
    sh(F["tmp"] / "deadssh", 'echo "ssh: connect to host: No route to host" >&2; exit 255\n')
    r = run(F, "start", "cpu-arm64", GD_REGISTRY_PASSWORD_FILE=F["secret"], PRIMATE_REFRESH_SSH=F["tmp"] / "deadssh")
    assert r.returncode == 1 and "could not check" in r.stdout, r.stdout + r.stderr


def test_verify_compares_in_utc_whatever_offset_the_builder_stamped(F):
    # real builders stamp local time + offset + nanoseconds; comparing the first 19 chars against a UTC --since read
    # every fresh image as STALE (2026-11-20: 11:15 CST = 17:15Z, compared with 16:57Z as "11:15 < 16:57")
    env = {"CPU_ARM64_IMAGES": "claude", "CPU_AMD64_HOST": "x86box", "CPU_AMD64_IMAGES": "claude"}
    write_it(F, "claude", {"amd64": "2026-11-20T11:15:41.282934128-06:00", "arm64": "2026-11-20T11:13:19.697643953-06:00"})
    r = run(F, "verify", "--since", "2026-11-20T16:57:05", **env)                 # 16:57Z < 17:13Z: fresh
    assert r.returncode == 0, r.stdout + r.stderr
    assert "amd64 2026-11-20T17:15:41Z" in r.stdout
    r = run(F, "verify", "--since", "2026-11-20T17:14:00Z", **env)                # arm64 17:13:19Z is older
    assert r.returncode == 1 and "arm64 built 2026-11-20T17:13:19Z" in r.stdout and "amd64 built" not in r.stdout
    r = run(F, "verify", "--since", "2026-11-20T11:14:00-06:00", **env)           # the same instant, written in CST
    assert r.returncode == 1 and "arm64 built 2026-11-20T17:13:19Z" in r.stdout


def test_remote_path_prefix_default_and_seam(F):
    """The default preamble still puts the Mac docker locations first; the seam replaces the list."""
    def sent(prefix):
        (F["log"] / "argv").unlink(missing_ok=True)
        e = {k: v for k, v in {**os.environ, **F["env"]}.items() if v != ""}
        e.pop("PRIMATE_REFRESH_PATH_PREFIX")
        if prefix is not None:
            e["PRIMATE_REFRESH_PATH_PREFIX"] = prefix
        r = subprocess.run(["bash", SCRIPT, "preflight"], capture_output=True, text=True, env=e, timeout=60)
        assert (F["log"] / "argv").is_file(), r.stdout + r.stderr
        return (F["log"] / "argv").read_text().replace("\\", "")

    default = sent(None)
    assert "PATH=/usr/local/bin:$HOME/.local/bin:/Applications/Docker.app/Contents/Resources/bin:$PATH" in default
    custom = sent("/opt/x")
    assert "PATH=/opt/x:$PATH" in custom and "/usr/local/bin" not in custom
    none = sent("")                                   # set but empty: prepend nothing, and no stray leading ":"
    assert "export PATH=$PATH" in none and "/usr/local/bin" not in none


# ---- per-leg upstream version pins (<LEG>_PINS) ------------------------------------------------------------------

def test_a_pin_reaches_only_its_own_legs_build(F):
    r = run(F, "start", "cpu-arm64", "gpu-arm64", GPU_ARM64_HOST="armbox",
            GPU_ARM64_PINS="LLAMA_CPP_VERSION=v1.1.1 VLLM_VERSION=v0.34.0", GD_REGISTRY_PASSWORD_FILE=F["secret"])
    assert r.returncode == 0, r.stdout + r.stderr
    wait_finished(F)
    calls = logged(F, "build-push").strip().splitlines()
    assert len(calls) == 2
    assert calls[0].split("|")[3] == ","                      # the CPU leg: no pin leaks into it
    assert calls[1].split("|")[3] == "v1.1.1,v0.34.0"         # the GPU leg: both pins in its environment


@pytest.mark.parametrize("pins", ["PATH=/tmp", "LD_PRELOAD=x.so", "LLAMA_CPP_VERSION=v1;id", "LLAMA_CPP_VERSION=$(id)",
                                  "LLAMA_CPP_VERSION=", "LLAMA_CPP_VERSION", "llama_cpp_version=v1"])
def test_a_pin_outside_the_allowlist_or_unsafe_is_refused_before_any_host(F, pins):
    r = run(F, "start", "gpu-arm64", GPU_ARM64_HOST="armbox", GPU_ARM64_PINS=pins,
            GD_REGISTRY_PASSWORD_FILE=F["secret"])
    assert r.returncode == 2, r.stdout + r.stderr
    assert "PINS" in r.stderr
    assert not logged(F, "build-push")


def test_plan_shows_a_legs_pins(F):
    r = run(F, "plan", GPU_ARM64_HOST="armbox", GPU_ARM64_PINS="LLAMA_CPP_VERSION=v1.1.1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "PINS=LLAMA_CPP_VERSION=v1.1.1" in r.stdout
