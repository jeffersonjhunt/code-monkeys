"""primates/cuda-vllm.dockerfile: build-time and runtime packages that newer vLLM releases need.

vLLM >= 0.34 builds the deepgemm extension, whose third-party deep_jit includes elfutils/libdwfl.h; the first v0.34.0
build (2026-11-21) failed at deepgemm_C without it. deep_jit also compiles at runtime (the runtime stage ships gcc/g++
for the JIT paths), so both stages carry libdw-dev.
"""
import re
from pathlib import Path

DF = (Path(__file__).resolve().parents[1] / "primates" / "cuda-vllm.dockerfile").read_text()


def stage(name: str) -> str:
    parts = re.split(r"(?m)^FROM\s+\S+\s+AS\s+(\w+)\s*$", DF)
    stages = dict(zip(parts[1::2], parts[2::2]))
    assert name in stages, sorted(stages)
    return stages[name]


def test_the_build_stage_installs_libdw_dev():
    assert re.search(r"(?m)^\s+libdw-dev\s*\\?$", stage("build")), "deepgemm_C needs elfutils/libdwfl.h to build"


def test_the_runtime_stage_installs_libdw_dev():
    assert re.search(r"(?m)^\s+libdw-dev\s*\\?$", stage("runtime")), "deep_jit compiles at runtime too"
