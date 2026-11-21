# cuda-comfy — ComfyUI on the shared CUDA base (runtime flavor).
# The codemonkey user, nvtop, and the sudo/zsh/git/curl floor come from
# cuda-base; ComfyUI rides PyTorch's prebuilt wheels (already multi-arch),
# so it inherits cuda-base's broad TORCH_CUDA_ARCH_LIST and runs on
# sm_89/sm_120/sm_121 without a source build.
ARG CUDA_BASE=cuda-base:runtime
FROM ${CUDA_BASE}

# Upstream versions are RESOLVED at build time, not pinned here: `make cuda-comfy.build` runs
# primates/resolve-versions.py -- ComfyUI's latest stable GitHub release, and the newest stable torch on
# the cu130 index with cp312 wheels for BOTH x86_64 and aarch64, with the torchvision that matches it
# (series 0.(m+15) for torch 2.m, and the wheel's own metadata must accept that torch). No torchaudio:
# ComfyUI dropped it from requirements.txt (v0.46.0) and imports it nowhere; the resolver refuses a
# ComfyUI that lists it again. Empty defaults + the guard below: a bare `docker build` fails at once.
ARG COMFYUI_VERSION=
ARG PYTORCH_VERSION=
ARG TORCHVISION_VERSION=
ARG TORCH_INDEX=https://download.pytorch.org/whl/cu130

RUN for kv in "COMFYUI_VERSION=${COMFYUI_VERSION}" "PYTORCH_VERSION=${PYTORCH_VERSION}" \
              "TORCHVISION_VERSION=${TORCHVISION_VERSION}"; do \
        [ -n "${kv#*=}" ] || { echo "cuda-comfy: ${kv%%=*} is empty -- build with 'make cuda-comfy.build' (primates/resolve-versions.py resolves it)" >&2; exit 1; }; \
    done

RUN apt-get update \
    && apt-get install -y \
    python3 \
    python3-pip \
    python3-venv \
    libgl1 \
    libglib2.0-0 \
    && apt autoremove -y \
    && apt clean -y \
    && rm -rf /tmp/* /var/tmp/* \
    && find /var/cache/apt/archives /var/lib/apt/lists -not -name lock -type f -delete \
    && find /var/cache -type f -delete

WORKDIR /app

RUN git clone --branch ${COMFYUI_VERSION} --depth 1 https://github.com/Comfy-Org/ComfyUI.git .

RUN pip install --break-system-packages \
    torch==${PYTORCH_VERSION} torchvision==${TORCHVISION_VERSION} \
    --index-url ${TORCH_INDEX}

RUN pip install --break-system-packages -r requirements.txt

# The labels say which torch/torchvision this image holds: fail the build if requirements.txt swapped them.
RUN python3 -c 'import sys; from importlib.metadata import version as v; \
want = {"torch": "'"${PYTORCH_VERSION}"'", "torchvision": "'"${TORCHVISION_VERSION}"'"}; \
got = {k: v(k).split("+")[0] for k in want}; print("installed", got); sys.exit(0 if got == want else "label/install mismatch")'

RUN chown -R codemonkey:codemonkey /app

EXPOSE 8188
USER codemonkey

COPY cuda-comfy-entrypoint.sh /usr/local/bin/entrypoint.sh
ENTRYPOINT ["entrypoint.sh"]
