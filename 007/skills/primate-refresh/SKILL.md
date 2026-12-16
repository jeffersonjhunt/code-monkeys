---
name: primate-refresh
description: Rebuild the whole primate family and publish it to the fleet registry multi-arch — the CPU chain natively on one amd64 and one arm64 host, the cuda-* GPU images (cuda-vllm, cuda-llama-cpp, cuda-comfy) on a GPU host of each arch, then the multi-arch :latest manifests — driving primates/build-push.sh and manifest-push.sh on the build hosts over ssh. Use when asked to "update/rebuild/refresh the primates", "publish the primates", "rebuild cuda-vllm", or when Harbor's codemonkeys/* images are out of date. Replaces spark-build. Hosts come from env or ~/.config/primate-refresh.conf (never hardcoded here).
license: Apache-2.0
metadata:
  author: ooe
  version: "1.0.3"
---

# primate-refresh

Rebuild every primate and publish it to the fleet registry (`<registry>/codemonkeys/*`) for **both arches**.
The CPU chain `FROM`s local tags (`codemonkey → miniforge3 → claude …`), so an emulated multi-platform build
is unreliable: each arch builds **natively** on its own host (`primates/build-push.sh` → `<name>:latest-<arch>`),
then one step assembles the multi-arch `:latest` (`primates/manifest-push.sh`). The `cuda-*` images need an
NVIDIA host of each arch. This skill runs those scripts on the build hosts **over ssh**. It builds nothing itself,
and it never edits the repo on a host: hosts only fast-forward to a pushed ref.

This skill hardcodes **no** hostnames, users, paths or registry. Hosts live in
`~/.config/primate-refresh.conf` (or env), private to each machine; see `primate-refresh.conf.example`. The
registry is each build host's own `~/.config/code-monkeys/registry.conf` (`primates/registry-lib.sh`).

## The legs

| leg | default images | notes |
|---|---|---|
| `cpu-amd64` | the chain + `spark-bench`, `nyckel` | `spark-bench` is amd64-only |
| `cpu-arm64` | the chain + `nyckel` | |
| `gpu-amd64` | `cuda-comfy cuda-llama-cpp cuda-vllm` | default `BUILD_ARGS=--build-arg MAX_JOBS=6 --build-arg NVCC_THREADS=6` (a ~30 GB box); needs ≥ 20 GiB available |
| `gpu-arm64` | `cuda-comfy cuda-llama-cpp cuda-vllm` | a GB10: `cuda-vllm` peaks at ~70–90 GB with its default 24/4 parallelism; needs ≥ 90 GiB available |

The chain is `codemonkey minion embedded rust miniforge3 lamp huggingface claude opencode aichat kiro`. Each
leg's images, build args and memory floor can be overridden in the config. A leg with no host is skipped.
`cuda-base` is built by the `cuda-*` targets as a prerequisite and is not published.

## How to run it

All commands run from wherever this skill is installed (a primate is fine: everything happens on the hosts).

1. **Plan** (no network): `scripts/primate-refresh plan`. Check the hosts, images and build args with the user.
2. **Preflight**: `scripts/primate-refresh preflight`. For every leg's host it checks: ssh works; the arch
   matches the leg; docker answers; the checkout is clean and fast-forwards to `CM_REF`; `registry.conf` is set
   and is not ECR; the registry answers over TLS with the host's trust (401 or 200); no build is already running.
   GPU legs also need `nvidia-smi` and the leg's free-memory floor. If `BUSY_CHECK_CMD` is set, it must pass
   (see *Is the host free?*). Any refusal → exit 1, naming the host and the reason. Fix it, never route around it.
3. **Sync**: `scripts/primate-refresh sync` fast-forwards each host's checkout to `CM_REF` (`--ff-only`; a dirty
   checkout is refused). What gets built is a pushed commit, nothing local.
4. **Start** the legs **detached**, under the push robot:
   ```
   <wrapper that sets GD_REGISTRY_PASSWORD_FILE> scripts/primate-refresh start cpu-amd64 cpu-arm64
   ```
   Legs on **different hosts run in parallel**; legs named for the **same host run one after another**, in the
   order given (e.g. `start cpu-arm64 gpu-arm64` on one GB10: the CPU chain first, then the GPU images). Each host
   logs to `~/<LOG_DIR>/<stamp>.log`. A failed image stops that host's remaining legs.
5. **Poll**: `scripts/primate-refresh status` every so often, not continuously: per host, RUNNING or
   `FINISHED rc=N`, and the last `>>>` lines. The CPU chain takes tens of minutes per arch; `cuda-vllm` takes
   hours. Use a background waiter, not a tight loop.
6. **Manifest** once every leg has `FINISHED rc=0`: `<wrapper> scripts/primate-refresh manifest`. It runs
   `manifest-push.sh` on `MANIFEST_HOST` (default the amd64 CPU host) for every image of every leg. That includes
   `cuda-vllm` and `nyckel`, which `manifest-push.sh`'s own default sweep leaves out.
7. **Verify**: `scripts/primate-refresh verify --since <the start time, ISO8601>`. Every image's `:latest` must
   carry each arch its legs build, each built after `--since`. It reads with the host's pull-only credential
   (`primate-pull --login`). Report the table to the user.

### The push secret

`start` and `manifest` need the push robot's secret as a **file** on the agent's side, in
`$GD_REGISTRY_PASSWORD_FILE` (what a credential wrapper such as g.deceiver's `harbor-cred.sh build-push -- …`
exports for one run) or `$PUSH_SECRET_FILE`. Without one, exit 8 before any host is touched. The secret crosses
**only on ssh's stdin**, never argv or a log. On the host it sits in a 0700 `/dev/shm` dir for the run and is
shredded when the run exits, on every path. Never print it, never `cat` it into a command line.

### Is the host free?

A build host may also be a cluster node or serve something. `BUSY_CHECK_CMD` is a local command, with `{host}`
replaced by the host. It exits non-zero when the host is busy (e.g. "workload pods are scheduled on that node",
or "a model server holds its GPU"). `preflight` refuses a busy host. `--allow-busy` turns that into a warning,
and only the user may choose it: a GPU build next to a running model server competes for the same memory and
can OOM either one.

## Hard rules

1. **Hosts execute, they are not edited.** Only `sync` moves a checkout, and only `--ff-only` to a pushed ref.
   A bug found on a host is fixed in the repo and pushed, never patched in place.
2. **Native per arch.** Never `buildx --platform` the chain from one host; the `FROM`s are local tags.
3. **One build per host at a time.** `preflight` refuses a host already running `build-push.sh`/`manifest-push.sh`.
4. **The registry is never ECR.** `build-push.sh`/`manifest-push.sh` refuse it, and so does `preflight`.
5. **Publishing `:latest` moves no deployment.** Consumers that pin a digest (a cluster's `cuda-vllm` or `nyckel`
   pins, for instance) keep running the old image until they are deliberately re-pinned. That is their change,
   not this skill's.
6. **The `cuda-*` legs resolve their upstream versions when they build** (`primates/resolve-versions.py`, latest
   stable release), so the two GPU legs can straddle an upstream release. `manifest-push.sh` then makes only
   `:latest` for that image and says the arches disagree; no `<name>:<version>` is published. Report it, and rebuild
   the stale leg. To build a **tested** version instead of the latest, pin it per leg with `<LEG>_PINS`
   (config or env), e.g. `GPU_ARM64_PINS="LLAMA_CPP_VERSION=v1.1.1"` -- pin **both** GPU legs alike, or the
   arches disagree. Only the resolver's own names (`VLLM_VERSION`, `LLAMA_CPP_VERSION`, `COMFYUI_VERSION`, the
   torch ones) and plain version strings are accepted; anything else exits 2 before any host is touched. `plan`
   shows a leg's pins, and each leg's log line records them. See `primates/CLAUDE.md` *Upstream versions*. A
   resolution failure (GitHub rate limit, a non-exact pin) fails the leg before anything is built.

## Configuration

Env overrides the file (`${PRIMATE_REFRESH_CONF:-~/.config/primate-refresh.conf}`). See
`primate-refresh.conf.example` for every key. The minimum is `CM_DIR` plus one `*_HOST`.

## Tests

`007/skills/tests/test_primate_refresh.py` runs the real remote scripts locally through a stub `ssh`, against a
fixture checkout with a fake `build-push.sh`/`manifest-push.sh`, `docker`, `curl` and `nvidia-smi`. Every preflight
gate is seen to refuse, the secret is shown never to reach argv or the log, and a failed leg stops the rest. No
network, registry or docker is used.
