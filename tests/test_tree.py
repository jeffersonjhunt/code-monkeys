"""bin/tree: the pure-zsh tree(1) the Macs use, and its deferral to a real tree binary where one is installed.

    uv run --no-project --with pytest pytest -q tests/test_tree.py
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

TREE = Path(__file__).resolve().parents[1] / "bin" / "tree"
pytestmark = pytest.mark.skipif(shutil.which("zsh") is None, reason="needs zsh")


@pytest.fixture
def d(tmp_path):
    r = tmp_path / "root"
    (r / "b" / "deep").mkdir(parents=True)
    (r / "b" / "deep" / "leaf.txt").write_text("")
    (r / "a.txt").write_text("")
    (r / ".hidden").write_text("")
    (r / "skip.log").write_text("")
    (r / "link").symlink_to("a.txt")
    return r


def run(args, native="", cwd=None):
    e = dict(os.environ, TREE_NATIVE=native)
    r = subprocess.run(["zsh", str(TREE), *args], capture_output=True, text=True, env=e, cwd=cwd, timeout=30)
    return r.returncode, r.stdout, r.stderr


def test_lists_a_directory_with_counts(d):
    rc, out, err = run([str(d)])
    assert rc == 0, err
    lines = out.splitlines()
    assert lines[0] == str(d)
    assert "├── a.txt" in out and "│   └── deep" in out and "│       └── leaf.txt" in out
    assert "link -> a.txt" in out
    assert ".hidden" not in out
    assert lines[-1] == "2 directories, 4 files"          # a.txt, link, skip.log, leaf.txt


def test_options(d):
    assert ".hidden" in run(["-a", str(d)])[1]
    out = run(["-d", str(d)])[1]
    assert "a.txt" not in out and out.splitlines()[-1] == "2 directories"
    out = run(["-L", "1", str(d)])[1]
    assert "deep" not in out and "── b" in out
    out = run(["-I", "*.log|deep", str(d)])[1]
    assert "skip.log" not in out and "deep" not in out and "a.txt" in out
    out = run(["--dirsfirst", str(d)])[1]
    assert out.index("── b") < out.index("── a.txt")
    assert f"── {d}/a.txt" in run(["-f", str(d)])[1]
    assert "\x1b[" not in run([str(d)])[1] and "\x1b[1;34m" in run(["-C", str(d)])[1]


def test_defaults_to_the_current_directory_and_rejects_unknown_options(d):
    rc, out, err = run([], cwd=d)
    assert rc == 0 and out.splitlines()[0] == "." and "a.txt" in out
    rc, out, err = run(["-Z"])
    assert rc == 1 and "unknown option" in err


def test_defers_to_a_real_tree_binary_when_one_is_installed(d, tmp_path):
    fake = tmp_path / "realtree"
    fake.write_text('#!/bin/sh\necho "REAL $*"\n'); fake.chmod(0o755)
    rc, out, err = run(["-J", str(d)], native=str(fake))   # -J: an option only the real one has
    assert rc == 0 and out.strip() == f"REAL -J {d}"
    rc, out, err = run([str(d)], native=str(tmp_path / "absent"))   # named but not there: the zsh version runs
    assert rc == 0 and "a.txt" in out
