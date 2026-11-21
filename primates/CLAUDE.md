# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**primates** — A containerized development environment system that produces specialized Docker images for different development domains. Maintained by Jefferson J. Hunt.

## Build Commands

```bash
make all                    # Build codemonkey base + all targets (minion, embedded, rust, miniforge3, claude, opencode, aichat, kiro, lamp, huggingface, nyckel)
make codemonkey.build       # Build the codemonkey base image (from parent directory)
make <name>.build           # Build a specific image, e.g. make claude.build
make cuda-base.build        # Build the shared CUDA base (cuda-base:runtime + cuda-base:devel); auto-built by the cuda-* targets
make cuda-llama-cpp.build   # Build llama.cpp, cross-GPU sm_89/120/121 (requires an NVIDIA host)
make cuda-comfy.build       # Build ComfyUI, cross-GPU (requires an NVIDIA host)
make cuda-vllm.build        # Build vLLM (latest stable release, resolved at build time), native sm_89/120/121 cutlass (requires an NVIDIA host)
make cuda                   # Build base + all standard + the three cuda-* GPU images
make spark-bench.build      # Build the LLM-eval harness primate (build on x86 host — intel-nuc.tworivers — for SWE-Bench testbed compatibility)
make all UNSAFE_SSL=true    # Build with SSL verification disabled (sets TAINTED_BUILD=true in images)
make all FRESH=false        # Skip freshclam during codemonkey build (faster)
make clean                  # Remove all built images
```

All builds use `docker buildx build`. `cuda-llama-cpp` and `cuda-vllm` are multi-stage (`--target`).

## Publishing to the fleet registry (`codemonkeys/*`)

The family is published to the fleet's private registry, `<registry>/codemonkeys/*` (a self-hosted Harbor since
g.deceiver forge F4; AWS ECR is retired and refused). The registry comes from `registry.conf` (`registry-lib.sh`: this
public repo names no host). Images are **multi-arch (amd64 + arm64)** so any fleet host pulls its native arch. The
`make` targets above only build **local `<name>:latest` for the host arch**; two helper scripts publish.

**Why native-per-arch (not `buildx --platform`):** the CPU chain `FROM`s local tags
(`codemonkey → miniforge3 → claude`…), so a single emulated multi-platform build is unreliable. Instead
build the chain **natively on one x86_64 host and one aarch64 host**, push per-arch tags, then assemble the
manifest.

```bash
# 1. On an x86_64 push host AND an aarch64 push host, with the push robot for this run:
CM_PASSWORD_STDIN=1 ./build-push.sh < <the push robot's secret file>          # CPU chain -> <name>:latest-<arch>
CM_PASSWORD_STDIN=1 ./build-push.sh cuda-comfy cuda-llama-cpp < <secret file>  # GPU images, on a GPU host of each arch

# 2. Once (assembles the multi-arch :latest manifests):
CM_PASSWORD_STDIN=1 ./manifest-push.sh < <secret file>
```
(From g.deceiver's dev box the secret is `harbor-cred.sh build-push -- ...`'s `$GD_REGISTRY_PASSWORD_FILE`, which both
scripts also read directly; it is never stored on a build host.)

- **`build-push.sh`** derives the arch from `uname -m`, then `make <name>.build FRESH=false` → tag → push
  `<name>:latest-<arch>` for each primate. The push robot is logged in to a **throwaway `DOCKER_CONFIG`** used by the
  pushes only; no credential = exit 8 before anything is built.
- **`manifest-push.sh`** combines the per-arch tags into a multi-arch `:latest` via **`docker buildx
  imagetools create`** (plain `docker manifest create` fails — `docker push` wraps each build in a
  single-entry manifest list it can't nest). It includes only the arches present, so `spark-bench` (amd64
  only) still gets a `:latest`.
- **A new repository** needs nothing: the registry creates it on the first push inside the `codemonkeys` project.
- **Exceptions:** `spark-bench` is **amd64-only** (SWE-Bench testbeds are x86); `cuda-base`
  ships `:runtime` + `:devel`, no `:latest`. **`cuda-vllm` is not in `manifest-push.sh`'s default
  sweep** (a deliberate, hours-long GPU build), so publish it by naming it: `./manifest-push.sh cuda-vllm`.
- **The whole family at once:** the `primate-refresh` skill (`007/skills/primate-refresh`) drives `build-push.sh`
  on one host per arch (plus a GPU host per arch for `cuda-*`) over ssh, then `manifest-push.sh` for every image
  (`cuda-vllm` and `nyckel` included), then verifies every `:latest` has its arches.
- **Standalone primates** (`nyckel`) are NOT in `build-push.sh`/`manifest-push.sh`'s default
  arrays — publish them explicitly: `./build-push.sh nyckel` (on each arch) then `./manifest-push.sh nyckel`.
- **Retired:** `samba` (the fleet's file-server primate) was removed on 2026-11-20: the fleet serves its shares
  over NFSv4.2 + Kerberos since g.deceiver Plan 13 step 2a, and the SMB shares are gone. Its last image stays in
  the registry history; the dockerfile is in git history.

`primate <name>` (in `../zfuncs`) pulls from the fleet registry on demand (`primate-pull`, with its file-based
pull-only login) and retags to the local name, so a fresh host runs any primate without building it first.

## Adding a primate

1. Write `primates/<name>.dockerfile`. That file *is* the roster entry — `zfuncs`' tab completion
   and `primate-upgrade --all` both derive the set of primates from `codemonkey` plus
   `primates/*.dockerfile`, so neither needs telling.
2. If `make all` should build it, add it to `TARGETS` in the Makefile, **in dependency order**
   (below whatever it `FROM`s). If it has a `<name>-home` volume worth syncing dotfiles into, add
   it to `UPGRADE_TARGETS`. If a bare `build-push.sh` / `manifest-push.sh` run should publish it,
   add it to `DEFAULT` / `ALL` there. These are four different questions and each script answers
   its own; they are not copies of one roster.
3. If it needs a conda env, follow *Conda Environments* below.

## Image Hierarchy

```
codemonkey (base, dockerfile in parent dir)
├── miniforge3       (adds Miniforge3 for aarch64/x86_64 via TARGETARCH, conda init for zsh, uv in base env)
│   ├── claude       (adds claude-code via native installer, claude-env conda env)
│   ├── opencode     (adds opencode via curl installer to /usr/local/bin, opencode-env conda env, pre-pointed at spark-cluster vLLM)
│   ├── aichat       (adds aichat, a generic OpenAI-compatible chat REPL, static binary in /usr/local/bin, aichat-env conda env; provider-agnostic — ships only a placeholder config, point AICHAT_CONFIG_DIR at a real one at runtime)
│   ├── kiro         (adds Amazon Kiro CLI via native installer, kiro-env conda env)
│   └── spark-bench  (x86-only — LLM eval harnesses for the spark-cluster; SWE-Bench Verified via SWE-agent, tau2-bench, LiveCodeBench, AIME/GPQA. Runs on intel-nuc.tworivers)
├── embedded         (adds libfmt, libboost, cc65, vasm 6502 assembler — vasm 2.0e is COPIED from the pinned 2026-07-05 embedded image, since upstream's download went away on 2026-11-20; `make embedded.build` pulls that image with the primate-pull login first, so it needs `primate-pull --login`. The binaries are also kept in the internal vasm-binaries repo)
├── rust             (adds the stable Rust toolchain via rustup — rustc/cargo/clippy/rustfmt — in /opt/rust, outside the home volume; CARGO_HOME defaults to ~/.cargo in the volume)
├── lamp             (adds Apache, MariaDB, PHP)
├── huggingface      (adds python3 venv, huggingface-cli)
└── minion           (empty extension of codemonkey)

nvidia/cuda:13.2.1-{runtime,devel}-ubuntu24.04
└── cuda-base        (shared CUDA base; one dockerfile, two flavors — cuda-base:runtime + cuda-base:devel. Adds nvtop, the codemonkey user, the sudo/zsh/git/curl floor, and cross-GPU arch defaults sm_89/sm_120/sm_121)
    ├── cuda-llama-cpp   (build stage on raw cuda devel; shipping stages on cuda-base:runtime — full/light/server; cross-GPU sm_89/120/121)
    ├── cuda-comfy       (cuda-base:runtime; ComfyUI node-based Stable Diffusion GUI, cross-GPU via PyTorch wheels)
    └── cuda-vllm        (build stage on raw cuda devel; runtime stage on cuda-base:devel; vLLM source build of the latest stable release with native sm_89/120/121 cutlass — backs the spark-cluster, unblocks FP8 dense / NVFP4 MoE on Blackwell, and runs on the 4090s)

alpine:3.21
└── nyckel           (age + sops ONLY — the fleet's SOPS/age secrets-ops tooling for the `hemlighet` repo. Deliberately NOT FROM codemonkey: a secrets image stays tiny + minimal-surface and builds on any host/arch with no base. Run containerized, never host-installed.)
```

`cuda-base` is built in two flavors from a single `cuda-base.dockerfile` via the `CUDA_FLAVOR` build arg: `:runtime` (slim, for images that only run prebuilt binaries) and `:devel` (ships nvcc + headers, for images that JIT-compile CUDA at runtime). The three `cuda-*` `.build` Makefile targets list `cuda-base.build` as a prerequisite, so it is built automatically (and so does `build-push.sh`, which runs `make <img>.build`). Build stages of the multi-stage images stay on the raw `nvidia/cuda` devel image — they are throwaway, so only the shipping stages extend `cuda-base`.

### Upstream versions: resolved at build time

The three GPU primates do **not** hard-pin their upstream versions (PO decision 2026-11-21): every `make
cuda-<img>.build` runs **`resolve-versions.py`** first (stdlib python3), which resolves the latest stable upstream
release and prints the `--build-arg`/`--label` lines the build passes verbatim. The image records exactly what it got:
`org.opencontainers.image.version` (the main upstream version) plus `io.codemonkeys.<component>.version` per
component (`vllm`/`llama-cpp`/`comfyui`, `torch`, `torchvision`, `torchaudio`, `flashinfer`, `cuda`).

| image | resolved | from |
|---|---|---|
| `cuda-vllm` | `VLLM_VERSION`; `TORCH_VERSION`, `TORCHVISION_VERSION`, `TORCHAUDIO_VERSION` (+ a `flashinfer` label) | GitHub `releases/latest` of vllm-project/vllm; that tag's `requirements/cuda.txt` — exact `==` pins only (anything else is refused), each checked on the cu130 index for **both** x86_64 and aarch64 cp312 |
| `cuda-llama-cpp` | `LLAMA_CPP_VERSION` | `releases/latest` of ggml-org/llama.cpp (tags are `vX.Y.Z` since v1.0.0; were `bNNNNN`) |
| `cuda-comfy` | `COMFYUI_VERSION`; `PYTORCH_VERSION`, `TORCHVISION_VERSION` | `releases/latest` of Comfy-Org/ComfyUI; the newest stable torch on cu130 with cp312 wheels for both arches; the torchvision of series `0.(m+15)` for torch `2.m` (pytorch/vision's compatibility table) whose own wheel metadata (PEP 658, from the index) accepts that torch |

- **No fallback.** Network, rate limit, unparsable data, a non-exact pin, a missing arch: the resolver exits 1 with
  nothing on stdout, and `make` stops **before `cuda-base.build`** — nothing is built. The dockerfiles' resolved ARGs
  default **empty**, and each build's first `RUN` refuses an empty one, so a bare `docker build` without the
  resolver fails at once. A final `RUN` checks the installed torch family equals the args (= the labels).
- **Override = pin one build.** A non-empty env var (or `make` command-line variable) of the ARG's name wins and is
  reported: `VLLM_VERSION=v0.33.1 make cuda-vllm.build`; values derived from it follow it (torch comes from that
  tag's `cuda.txt`). `TORCHVISION_VERSION` is used by two images, so pin one build at a time. `GITHUB_TOKEN`/`GH_TOKEN`
  lifts GitHub's 60/hour unauthenticated limit. Seams: `RESOLVE_GITHUB_API`, `RESOLVE_GITHUB_RAW`, `RESOLVE_TORCH_INDEX`.
- **Tags.** `build-push.sh` pushes a labelled image as `<name>:<version>-<arch>` beside `:latest-<arch>`;
  `manifest-push.sh` assembles a multi-arch `<name>:<version>` only when **both** arches carry the **same** version
  (two legs run at different times and can straddle a release: then it says so and makes only `:latest` — rebuild
  the stale leg, or pin both with the override).
- **No torchaudio in `cuda-comfy`**: ComfyUI dropped it from `requirements.txt` (v0.46.0) and imports it nowhere. The
  resolver refuses a ComfyUI that lists it again (the dockerfile must change first).
- `make` writes the per-run record to `primates/.resolved/<img>.args` (gitignored).

### CUDA version standard

The whole `cuda-*` family standardizes on **CUDA 13.2.1** (`CUDA_VERSION=13.2.1` in `cuda-base`/`cuda-llama-cpp`/`cuda-vllm`; `cuda-comfy` inherits it via `cuda-base`). Do **not** bump container toolkits to 13.3 yet: the DGX Spark cluster runs the **R580 / CUDA 13.0** appliance driver (`580.173.02` since the 2026-08-28 patch; was `580.142`), and while 13.2.1 and 13.3 containers both run on it via same-major minor-version compatibility, the CUDA 13.3 release notes flag that some Grace Blackwell (GB10) features require the R610 driver bundled with 13.3 — and these boxes are GB10. 13.2.1 is one driver branch above the host (R595); 13.3 is two (R610). Revisit 13.3 only after the appliance driver moves to R610+.

`CUDA_VERSION` and `UBUNTU_VERSION` **stay pinned** in the dockerfiles — the resolver reads and labels them, never resolves them.

PyTorch wheels stay on the **`cu130`** index (CUDA 13.0), not `cu132`: `TORCH_VERSION` follows the pin in vLLM's own `requirements/cuda.txt` exactly (resolved per build; v0.34.0 → `torch==2.14.0`) and cu130 is the index that publishes it — when the torch line moves past cu130, the resolver's both-arch check refuses rather than build. cu130 also matches the cluster's CUDA 13.0 *driver* exactly; the wheels bundle their own CUDA runtime, so the index need not match the container toolkit minor. The resolver checks the index lists every torch-family wheel for **both** x86_64 and aarch64 before anything builds; the `pip install` step is still the final proof. (`cuda-comfy` resolves its own `PYTORCH_VERSION` — the newest both-arch stable torch — independently of vLLM's pin.)

`cuda-vllm` keeps the `-devel` base at runtime (not `-runtime`) because FlashInfer and Triton JIT-compile CUDA kernels at first request — they need `nvcc`, `gcc`/`g++`, and `python3-dev` available inside the container. Its build parallelism (`MAX_JOBS`/`NVCC_THREADS`) defaults to Spark-sized (24/4 → 6 parallel ninja jobs, ~70–90 GB peak on a 121 GB DGX Spark); override both to a small equal value (e.g. `--build-arg MAX_JOBS=6 --build-arg NVCC_THREADS=6`) when building on a low-RAM host like the 30 GB 4090 boxes.

`opencode` installs its binary to `/usr/local/bin/opencode` (not `~/.opencode/bin`, where the installer defaults) so it sits outside `/home/codemonkey` and is not shadowed by the `<image>-home` volume that `primate()` mounts. The version is image-managed — rebuild the image to upgrade; opencode's runtime self-update is disabled in `opencode.json`. `make upgrade` does not touch it (it only syncs dotfiles into the home volume).

## Conda Environments

Images extending miniforge3 automatically create and activate a conda environment named `<image>-env` (e.g., `claude-env`, `opencode-env`). This is driven by:

- **`IMAGE_NAME` build arg** — passed automatically by the Makefile's `%.build` target
- **`/opt/miniforge3/.default-env`** — marker file written at build time containing the env name
- **`zshrc.template`** — reads the marker file at login and runs `conda activate`

To add a conda env to a new miniforge3-derived image, add the following to its Dockerfile:

```dockerfile
ARG IMAGE_NAME=<default-name>
RUN /opt/miniforge3/bin/conda create -y -n ${IMAGE_NAME}-env python \
    && echo "${IMAGE_NAME}-env" > /opt/miniforge3/.default-env
```

## Key Conventions

- Dockerfiles follow the naming pattern `<image-name>.dockerfile`
- The `codemonkey.dockerfile` lives in the parent directory (`../`), not in this workspace
- The default user inside containers is `codemonkey` with home at `/home/codemonkey`
- Shell is zsh inside codemonkey-based images
- Architecture target is aarch64 (ARM64) for miniforge3
- APT cleanup pattern: `apt-get autoclean && autoremove && rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*`
- the `cuda-*` images build cross-GPU (sm_89/sm_120/sm_121) from `cuda-base` and require the host to be running an NVIDIA kernel (or have a visible NVIDIA card — see the `_nv_check` guard in the Makefile)
- **`UNSAFE_SSL` build arg** — when `true`, disables SSL verification for curl (`--insecure`), wget (`--no-check-certificate`), git (`http.sslVerify false`), conda (`ssl_verify false`), npm (`strict-ssl false`), and apt HTTPS (`Acquire::https::Verify-Peer false`) **during the install RUN steps only**; the config changes are reverted at the end of each RUN so the resulting image still verifies SSL at runtime. Also skips `freshclam` (ClamAV DB update). Sets `TAINTED_BUILD=true` env var in the resulting image.
- **`FRESH` build arg** (codemonkey.dockerfile only) — when `false`, skips `freshclam` to speed up the base build. Independent of `UNSAFE_SSL`; either knob will skip freshclam.
- **`TAINTED_BUILD` env var** — baked into every image; `true` if built with `UNSAFE_SSL=true`, `false` otherwise. A login warning is displayed to the user when `TAINTED_BUILD=true`.

## Docker-out-of-Docker

All codemonkey-based primates ship `docker-ce-cli`, `docker-buildx-plugin` and
`docker-compose-plugin`, and `primate()` / `primate-session()` bind-mount the host's
`/var/run/docker.sock` **with `--group-add <socket gid>`** (Linux: `stat -c %g`; macOS: `0`,
since Docker Desktop's VM presents the socket as `root:root 660`). So plain `docker …`,
`docker compose …` and `docker build …` work as the unprivileged `codemonkey` user — no sudo, no
socket fiddling. **Never mark Docker "unavailable" without running `docker version`.**

- **Socket denied anyway?** (container started by hand without `--group-add`, older host
  `zfuncs`) `/usr/local/bin/docker` is a shim ahead of `/usr/bin/docker` on PATH: if the socket
  is not writable and sudo is passwordless it re-execs the CLI under `sudo -n`, quietly. `sudo
  docker …` is the manual equivalent. Do not `chmod`/`chgrp` the socket — it is the host's inode.
  `zshrc.template` additionally puts `codemonkey` in the socket's group for *future* logins
  (`docker exec` / `newgrp`); it cannot fix the current shell, hence the shim.
- **Bind mounts resolve on the DAEMON HOST, not in the primate.** `-v /tmp/x:/x` or a compose
  `./data` volume yields an EMPTY host-created dir (or Docker Desktop's file-sharing error).
  Mount only host-shared dirs, under their HOST path: `/home/codemonkey/workspace/<x>` →
  `$HOST_WORKSPACE/<x>` (`HOST_SSH_DIR`, `HOST_AWS_DIR` likewise; all exported by `primate()`).
  `hostpath <path>` does the translation:
  `docker run -v "$(hostpath ~/workspace/proj/data):/data" …` /
  `docker compose -f ~/workspace/proj/compose.yaml --project-directory "$(hostpath ~/workspace/proj)" up`.
  `docker build .`/`docker cp` are unaffected (streamed by the client).

This means you can build primate images from inside a running container:

```bash
cd workspace/primates   # assuming code-monkeys repo is the workspace
make all                # builds all images via the host daemon (plain docker; sudo not needed)
```
