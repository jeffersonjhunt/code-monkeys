ARG UBUNTU_VERSION=24.04
ARG CUDA_VERSION=13.2.1

ARG BASE_CUDA_DEV_CONTAINER=nvidia/cuda:${CUDA_VERSION}-devel-ubuntu${UBUNTU_VERSION}
# Runtime extends cuda-base:devel (the devel flavor, NOT :runtime) because
# Triton JIT needs a host C compiler and FlashInfer's py3-none-any wheel JITs
# CUDA kernels via nvcc at first use. The runtime flavor lacks both. Image
# size cost is ~4-5 GB.
ARG CUDA_BASE=cuda-base:devel

FROM ${BASE_CUDA_DEV_CONTAINER} AS build

# Cross-GPU: sm_89 (RTX 4090 / Ada) + sm_120 (RTX 5090) + sm_121 (DGX Spark
# GB10) native, with sm_121 PTX fallback. The native sm_121 build of vLLM's
# cutlass extensions is the whole reason this image exists — upstream
# vllm-openai stops at sm_120 native and crashes on FP8 dense / NVFP4 MoE on
# DGX Spark. Including 8.9 keeps the image runnable on the 4090 boxes too
# (~1.5 GB larger than a Spark-only build). Override to "12.0 12.1+PTX" for a
# slimmer Spark-only build.
ARG TORCH_CUDA_ARCH_LIST="8.9 12.0 12.1+PTX"
# Upstream versions are RESOLVED at build time, not pinned here: `make cuda-vllm.build` runs
# primates/resolve-versions.py, which takes vLLM's latest stable GitHub release and the exact
# torch/torchvision/torchaudio pins of that tag's requirements/cuda.txt (any other torch conflicts with
# vLLM's resolver in the pip step), after checking the cu130 index publishes each for BOTH x86_64 and
# aarch64. Empty defaults + the guard below: a bare `docker build` without the resolver fails at once.
# The index stays cu130 (see primates/CLAUDE.md "CUDA version standard").
ARG VLLM_VERSION=
ARG TORCH_VERSION=
ARG TORCHVISION_VERSION=
ARG TORCHAUDIO_VERSION=
ARG TORCH_INDEX=https://download.pytorch.org/whl/cu130

ENV DEBIAN_FRONTEND=noninteractive
ENV CUDA_HOME=/usr/local/cuda
ENV PATH=/opt/venv/bin:${CUDA_HOME}/bin:${PATH}

RUN for kv in "VLLM_VERSION=${VLLM_VERSION}" "TORCH_VERSION=${TORCH_VERSION}" \
              "TORCHVISION_VERSION=${TORCHVISION_VERSION}" "TORCHAUDIO_VERSION=${TORCHAUDIO_VERSION}"; do \
        [ -n "${kv#*=}" ] || { echo "cuda-vllm: ${kv%%=*} is empty -- build with 'make cuda-vllm.build' (primates/resolve-versions.py resolves it)" >&2; exit 1; }; \
    done

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        cmake \
        ninja-build \
        git \
        python3 \
        python3-dev \
        python3-venv \
        python3-pip \
        ca-certificates \
        curl \
        libdw-dev \
    && rm -rf /var/lib/apt/lists/*
# libdw-dev: vLLM >= 0.34's deepgemm extension (third-party deep_jit) includes elfutils/libdwfl.h;
# without it the wheel build fails at deepgemm_C (seen 2026-11-21 on the first v0.34.0 build).

# Relocatable venv at /opt/venv (same path in runtime stage so shebangs work).
RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip wheel setuptools

# PyTorch must be present before building vLLM extensions. torchvision and
# torchaudio come from the same index in the same step, so all three are the
# CUDA builds vLLM's cuda.txt pins (not whatever a later resolver picks). We
# pin the cu130 (CUDA 13.0) wheel index deliberately: it publishes the torch
# vLLM pins (the resolver checks both arches), and cu130 matches the cluster's CUDA 13.0 driver
# (R580). The cu130 wheel runs fine on the CUDA 13.2.1 devel runtime base via
# same-major minor-version compatibility (same pattern as
# primates/cuda-comfy.dockerfile). PEP 440 makes torch==X+cu130 satisfy any
# subsequent torch==X requirement.
RUN pip install torch==${TORCH_VERSION} torchvision==${TORCHVISION_VERSION} torchaudio==${TORCHAUDIO_VERSION} \
        --index-url ${TORCH_INDEX}

WORKDIR /opt/build
RUN git clone --depth 1 --branch ${VLLM_VERSION} https://github.com/vllm-project/vllm.git

# Pre-install vLLM's runtime deps with default per-package build isolation —
# transitive sdists like fastsafetensors need pybind11 etc. at metadata-prep
# time, which --no-build-isolation would block. --extra-index-url ensures
# any torch reinstall resolves to the cu130 wheel.
RUN pip install --extra-index-url ${TORCH_INDEX} -r vllm/requirements/cuda.txt

# vLLM's build requirements, from the tag's own requirements/build/cuda.txt
# (mirrored from [build-system].requires) -- they must be present for the
# no-build-isolation install of vllm itself. Read from the checkout rather
# than copied here, because the version is resolved per build and a
# hand-kept copy drifts (v0.34 raised setuptools to >=78.1.1). It pins the
# same torch== installed above, which the +cu130 wheel satisfies (no
# reinstall). setuptools-rust is in it: setup.py imports it unconditionally,
# but the Rust frontend (vllm-rs) stays optional unless
# VLLM_REQUIRE_RUST_FRONTEND is set (still so at v0.34.0), so with no cargo
# in this stage it is skipped with a warning, not a failure. Deliberate: we
# serve the Python frontend.
RUN pip install --extra-index-url ${TORCH_INDEX} -r vllm/requirements/build/cuda.txt

# Compile-tunables placed AFTER the multi-minute cached install steps so
# future tweaks don't invalidate apt/torch/cuda.txt layers.
#
# vLLM's setup.py:191 computes ninja -j as (MAX_JOBS // NVCC_THREADS).
# Heavy cutlass templates (NVFP4, MLA, machete, qutlass) want 10–15 GB each.
# Defaults (MAX_JOBS=24 / NVCC_THREADS=4 → 6 parallel ninja jobs, ~70–90 GB
# peak) are sized for a 121 GB DGX Spark: the 0.21 build at 16/4 left 21 % CPU /
# 17 % RAM headroom on hutch (CHANGELOG 2026-05-23). On a low-RAM x86 host (the 4090 boxes
# have ~30 GB) override BOTH to a small equal value to force a single parallel
# job, e.g. --build-arg MAX_JOBS=6 --build-arg NVCC_THREADS=6 → 1 ninja job,
# ~15 GB peak. Slower (cutlass templates compile mostly serially) but fits.
ARG MAX_JOBS=24
ARG NVCC_THREADS=4
ENV TORCH_CUDA_ARCH_LIST=${TORCH_CUDA_ARCH_LIST}
ENV NVCC_THREADS=${NVCC_THREADS}
ENV MAX_JOBS=${MAX_JOBS}

# Build vLLM with the explicit arch list so cutlass blobs come out as sm_121.
RUN cd vllm && pip install . --no-build-isolation

# ...and prove the venv holds what the labels will say it holds: a later pip
# step that silently swapped torch/torchvision/torchaudio fails the build here.
RUN python3 -c 'import vllm; print("vllm", vllm.__version__)' \
 && python3 -c 'import torch; print("torch", torch.__version__, "cuda:", torch.version.cuda)' \
 && python3 -c 'import sys; from importlib.metadata import version as v; \
want = {"torch": "'"${TORCH_VERSION}"'", "torchvision": "'"${TORCHVISION_VERSION}"'", "torchaudio": "'"${TORCHAUDIO_VERSION}"'"}; \
got = {k: v(k).split("+")[0] for k in want}; print("installed", got); sys.exit(0 if got == want else "label/install mismatch")'


FROM ${CUDA_BASE} AS runtime

# Match the build stage's arch list so FlashInfer/Triton runtime JIT emit the
# right cubins at first forward pass (sm_89 on the 4090s, sm_120/sm_121 on
# Blackwell). cuda-base already sets this, but pin it explicitly here so the
# image is self-describing regardless of base drift.
ENV TORCH_CUDA_ARCH_LIST="8.9 12.0 12.1+PTX"

# codemonkey user, nvtop, sudo/zsh/ca-certificates come from cuda-base. This
# adds vLLM's runtime extras (python3 + the gcc/g++/libgomp1 the JIT paths
# shell out to).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        python3 \
        python3-dev \
        python3-venv \
        libgomp1 \
        gcc \
        g++ \
        libdw-dev \
    && apt autoremove -y \
    && apt clean -y \
    && rm -rf /tmp/* /var/tmp/* \
    && find /var/cache/apt/archives /var/lib/apt/lists -not -name lock -type f -delete \
    && find /var/cache -type f -delete

COPY --from=build /opt/venv /opt/venv

# Slim the runtime image. The CUDA 13.2.1 devel base (cuda-base:devel) ships
# nvcc + headers (kept for Triton/FlashInfer JIT) plus link-time-only static
# archives and CUDA samples we'll never use.
#
# DO NOT pip-uninstall cmake/ninja from the venv — FlashInfer's NVFP4 cutlass
# GEMM JIT path shells out to ninja at first NVFP4 forward pass.
RUN find /usr/local/cuda* -name "*_static.a" -delete 2>/dev/null \
    && rm -rf /usr/local/cuda*/extras /usr/local/cuda*/samples /usr/local/cuda*/tools 2>/dev/null \
    || true

ENV PATH=/opt/venv/bin:${PATH}
ENV PYTHONUNBUFFERED=1
ENV VLLM_USAGE_SOURCE=docker

EXPOSE 8000

# Healthcheck via stdlib (runtime base has no curl/wget by default).
HEALTHCHECK --interval=30s --timeout=10s --start-period=5m --retries=3 \
    CMD python3 -c "import urllib.request, sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5).status==200 else 1)"

USER codemonkey
WORKDIR /home/codemonkey

ENTRYPOINT ["python3", "-m", "vllm.entrypoints.openai.api_server"]
