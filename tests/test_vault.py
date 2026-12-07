"""vault status/lock: "changed" is judged by CONTENT, not by file time.

The old check (working file newer than its .sops) was wrong both ways: a `vault rekey` rewrites
every .sops, so an unlocked edit that was never locked read "up to date" and plain `lock` skipped
it; and a touched-but-identical file read "stale". These tests run the real `vault` script against
a stub `docker` that executes the nyckel command locally (mount paths rewritten) and a stub `sops`
with a fake, transparent "encryption", so no age key, image or daemon is needed.

    uv run --no-project --with pytest pytest -q tests/test_vault.py
"""

import os
import shutil
import subprocess
import textwrap
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SUB = "code-monkeys/personal"
MAGIC = "FAKESOPS\n"  # a stored file this "host" can decrypt
OTHER = "FAKESOPS-OTHER-RECIPIENT\n"  # one it cannot

DOCKER_STUB = r'''#!/usr/bin/env python3
"""docker stub: `info` succeeds; `run ... nyckel:latest CMD...` runs CMD here with the -v mount
destinations rewritten to their sources, -e vars set and -w as the cwd."""
import os, subprocess, sys
a = sys.argv[1:]
if os.environ.get("STUB_DOCKER_FAIL") and a[:1] == ["run"]:
    sys.exit(125)
if a[:1] == ["info"]:
    sys.exit(0)
assert a[:1] == ["run"], a
a = a[1:]
mounts, env, wd = {}, dict(os.environ), None
while a and not a[0].startswith("nyckel"):
    o = a.pop(0)
    if o == "-v":
        spec = a.pop(0).split(":")
        mounts[spec[1]] = spec[0]
    elif o == "-e":
        k, v = a.pop(0).split("=", 1)
        env[k] = v
    elif o == "-w":
        wd = a.pop(0)
    elif o == "--user":
        a.pop(0)
cmd = a[1:]
def fix(s):
    for dst in sorted(mounts, key=len, reverse=True):
        s = s.replace(dst + "/", mounts[dst] + "/")
        if s == dst:
            s = mounts[dst]
    return s
for k in list(env):
    env[k] = fix(env[k])
cmd = [fix(c) for c in cmd]
sys.exit(subprocess.call(cmd, cwd=fix(wd) if wd else None, env=env))
'''

SOPS_STUB = r'''#!/usr/bin/env python3
"""sops stub. "Encrypted" = MAGIC + plaintext. -d needs SOPS_AGE_KEY_FILE to exist and the file to
start with MAGIC (anything else, e.g. the OTHER marker, fails like a non-recipient)."""
import os, sys
MAGIC = b"FAKESOPS\n"
a = sys.argv[1:]
if a and a[0] == "updatekeys":
    p = a[-1]; d = open(p, "rb").read(); open(p, "wb").write(d); sys.exit(0)
out = None
if "--output" in a:
    out = a[a.index("--output") + 1]
src = a[-1]
data = sys.stdin.buffer.read() if src == "/dev/stdin" else open(src, "rb").read()
if "-d" in a:
    kf = os.environ.get("SOPS_AGE_KEY_FILE", "")
    if not kf or not os.path.isfile(kf) or not data.startswith(MAGIC):
        sys.stderr.write("sops: could not decrypt\n"); sys.exit(128)
    res = data[len(MAGIC):]
elif "-e" in a:
    res = MAGIC + data
else:
    sys.exit(2)
if out:
    open(out, "wb").write(res)
else:
    sys.stdout.buffer.write(res)
'''

# Prints to STDOUT on purpose: vault must keep a pull's chatter out of the verdict lines it parses.
PRIMATE_PULL_STUB = "#!/bin/sh\necho \"$1: pulled (stub chatter on stdout)\"\n"


class Vault:
    def __init__(self, root: Path, key: bool = True):
        self.root = root
        self.repo = root / "repo"
        self.hl = root / "hl"
        self.home = root / "home"
        self.stubs = root / "stubs"
        for d in (self.repo, self.hl / SUB, self.home, self.stubs):
            d.mkdir(parents=True)
        shutil.copy(REPO / "vault", self.repo / "vault")
        (self.hl / ".sops.yaml").write_text("creation_rules: []\n")
        subprocess.run(["git", "init", "-q", str(self.hl)], check=True)
        for name, body in (("docker", DOCKER_STUB), ("sops", SOPS_STUB), ("primate-pull", PRIMATE_PULL_STUB)):
            p = self.stubs / name
            p.write_text(body)
            p.chmod(0o755)
        if key:
            agedir = self.home / ".config/sops/age"
            agedir.mkdir(parents=True)
            (agedir / "keys.txt").write_text("AGE-SECRET-KEY-STUB\n")

    def env(self, **extra):
        e = {
            "HOME": str(self.home),
            "PATH": f"{self.stubs}:/usr/local/bin:/usr/bin:/bin",
            "VAULT_HEMLIGHET": str(self.hl),
            "GIT_CONFIG_GLOBAL": "/dev/null",
        }
        e.update(extra)
        return e

    def working(self, rel, text, age=0):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        self._age(p, age)
        return p

    def stored(self, rel, text, age=0, header=MAGIC):
        p = self.hl / SUB / f"{rel}.sops"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(header + text)
        self._age(p, age)
        return p

    @staticmethod
    def _age(p, age):
        t = time.time() - age
        os.utime(p, (t, t))

    def run(self, *args, **extra):
        return subprocess.run(["bash", str(self.repo / "vault"), *args], cwd=self.repo,
                              env=self.env(**extra), capture_output=True, text=True, timeout=60)

    def line(self, out, item):
        for ln in out.splitlines():
            if ln.strip().startswith(item + " "):
                return ln
        raise AssertionError(f"no status line for {item}:\n{out}")


@pytest.fixture
def v(tmp_path):
    return Vault(tmp_path)


# ------------------------------------------------------------------ status ---

def test_rekey_hidden_edit_reads_differs(v):
    """The bug: the working file was edited, then a rekey rewrote the .sops (newer mtime)."""
    v.working("env", "TOKEN=new\n", age=3600)
    v.stored("env", "TOKEN=old\n", age=0)
    r = v.run("status", "--local", "env")
    assert r.returncode == 0, r.stderr
    ln = v.line(r.stdout, "env")
    assert "DIFFERS" in ln and "env(hemlighet newer)" in ln, r.stdout
    assert "by content" in r.stdout and "Plain lock refuses" in r.stdout


def test_touched_but_identical_reads_up_to_date(v):
    v.working("env", "TOKEN=same\n", age=0)
    v.stored("env", "TOKEN=same\n", age=3600)
    r = v.run("status", "--local", "env")
    assert r.returncode == 0, r.stderr
    assert "up to date" in v.line(r.stdout, "env"), r.stdout


def test_names_the_differing_and_new_files(v):
    v.working("ssh/config", "Host a\n")
    v.stored("ssh/config", "Host a\n")
    v.working("ssh/id_x", "key-new\n")
    v.stored("ssh/id_x", "key-old\n")
    v.working("ssh/fresh", "never locked\n")
    ln = v.line(v.run("status", "--local", "ssh").stdout, "ssh")
    assert "DIFFERS — 2 of 3" in ln, ln
    assert "id_x" in ln and "fresh(new)" in ln and "config" not in ln, ln


def test_cannot_decrypt_is_unknown_not_differs(v):
    """"Failed" and "found a change" are different answers."""
    v.working("face", "x\n")
    v.stored("face", "x\n", header=OTHER)
    ln = v.line(v.run("status", "--local", "face").stdout, "face")
    assert "UNKNOWN" in ln and "DIFFERS" not in ln and "up to date" not in ln, ln


def test_no_age_key_falls_back_to_time_and_says_so(tmp_path):
    v = Vault(tmp_path, key=False)
    v.working("env", "TOKEN=new\n", age=0)
    v.stored("env", "TOKEN=old\n", age=3600)
    r = v.run("status", "--local", "env")
    assert r.returncode == 0, r.stderr
    assert "DIFFERS" in v.line(r.stdout, "env")
    assert "BY FILE TIME ONLY" in r.stdout


def test_comparison_failure_is_an_error_not_a_clean_status(v):
    v.working("env", "a\n")
    v.stored("env", "a\n")
    r = v.run("status", "--local", "env", STUB_DOCKER_FAIL="1")
    assert r.returncode != 0
    assert "could not compare" in r.stderr
    assert "up to date" not in r.stdout


def test_locked_and_no_vault_verdicts_unchanged(v):
    v.stored("gitconfig", "[user]\n")
    r = v.run("status", "--local", "gitconfig", "aws")
    assert "LOCKED (1 file(s) in hemlighet)" in v.line(r.stdout, "gitconfig")
    assert "NO VAULT" in v.line(r.stdout, "aws")


# -------------------------------------------------------------------- lock ---

def test_lock_encrypts_a_local_edit_and_skips_a_touched_file(v):
    v.working("env", "TOKEN=new\n", age=0)
    env_sops = v.stored("env", "TOKEN=old\n", age=3600)
    v.working("face", "same\n", age=0)
    face_sops = v.stored("face", "same\n", age=3600)
    face_before = (face_sops.read_bytes(), face_sops.stat().st_mtime)

    r = v.run("lock", "--keep", "env", "face")
    assert r.returncode == 0, r.stdout + r.stderr
    assert env_sops.read_text() == MAGIC + "TOKEN=new\n"
    assert (face_sops.read_bytes(), face_sops.stat().st_mtime) == face_before, "an identical file was re-encrypted"
    assert "unchanged: 1 file(s)" in r.stdout


def test_lock_refuses_to_overwrite_a_newer_stored_copy(v):
    """Another machine locked a change and this one pulled it: the local plaintext is the OLD one.
    Content differs and the .sops is newer -- plain lock must not publish the old copy over it,
    must lock nothing else either, and must not remove any plaintext (no --keep here)."""
    env_work = v.working("env", "TOKEN=mine-old\n", age=3600)
    env_sops = v.stored("env", "TOKEN=theirs-new\n", age=0)
    v.working("face", "changed here\n", age=0)
    face_sops = v.stored("face", "before\n", age=3600)
    before = (env_sops.read_bytes(), face_sops.read_bytes())

    r = v.run("lock", "env", "face")
    assert r.returncode != 0
    assert "NEWER, different copy" in r.stderr and "env" in r.stderr
    assert (env_sops.read_bytes(), face_sops.read_bytes()) == before, "lock wrote something"
    assert env_work.exists() and (v.repo / "face").exists(), "plaintext was removed"


def test_lock_force_keeps_mine_after_a_rekey(v):
    """The rekey case: edited here, then the .sops was rewritten. --force is the way to keep it."""
    v.working("env", "TOKEN=edited-here\n", age=3600)
    env_sops = v.stored("env", "TOKEN=old\n", age=0)
    r = v.run("lock", "--keep", "--force", "env")
    assert r.returncode == 0, r.stdout + r.stderr
    assert env_sops.read_text() == MAGIC + "TOKEN=edited-here\n"


def test_lock_reencrypts_an_undecryptable_file_that_is_newer_here(v):
    v.working("face", "mine-new\n", age=0)
    face_sops = v.stored("face", "theirs\n", age=3600, header=OTHER)
    r = v.run("lock", "--keep", "face")
    assert r.returncode == 0, r.stdout + r.stderr
    assert face_sops.read_text() == MAGIC + "mine-new\n"


def test_a_file_name_with_spaces_survives_the_verdict_round_trip(v):
    v.working("ssh/odd name ", "new\n", age=0)
    sops = v.stored("ssh/odd name ", "old\n", age=3600)
    assert "odd" in v.line(v.run("status", "--local", "ssh").stdout, "ssh")
    r = v.run("lock", "--keep", "ssh")
    assert r.returncode == 0, r.stdout + r.stderr
    assert sops.read_text() == MAGIC + "new\n"


def test_lock_does_not_overwrite_what_it_cannot_decrypt_unless_newer(v):
    v.working("face", "maybe-old\n", age=3600)
    face_sops = v.stored("face", "theirs\n", age=0, header=OTHER)
    before = face_sops.read_bytes()
    r = v.run("lock", "--keep", "face")
    assert r.returncode == 0, r.stdout + r.stderr
    assert face_sops.read_bytes() == before
    assert "judged by file time" in r.stdout


def test_lock_force_still_reencrypts_everything(v):
    v.working("face", "same\n")
    face_sops = v.stored("face", "same\n")
    face_sops.write_text(MAGIC + "same\n")
    t0 = face_sops.stat().st_mtime
    time.sleep(0.01)
    r = v.run("lock", "--keep", "--force", "face")
    assert r.returncode == 0, r.stdout + r.stderr
    assert face_sops.stat().st_mtime > t0
