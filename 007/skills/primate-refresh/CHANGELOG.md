# Changelog — primate-refresh

## [1.0.3] - 2026-12-01

- Tests: `PRIMATE_REFRESH_PATH_PREFIX` replaces the list of directories the remote preamble prepends to `PATH`
  (empty = none). The default is unchanged. Without the seam, two `verify` tests found a real
  `/usr/local/bin/docker` before their fake wherever one exists (inside a primate, a Mac with Docker Desktop)
  and asked a real registry for `reg.example`.

## [1.0.2] - 2026-11-21

- Rule 6: the `cuda-*` legs resolve their upstream versions at build time; a multi-arch `<name>:<version>` is
  published only when both GPU legs got the same version (`manifest-push.sh` says so otherwise).

## [1.0.1] - 2026-11-20

- `samba` leaves the default `cpu-amd64` images: the samba primate is retired (the fleet's shares are NFS + Kerberos).

## [1.0.0] - 2026-11-20

- New skill: rebuild and publish the whole primate family multi-arch by driving `primates/build-push.sh` and
  `manifest-push.sh` on the build hosts over ssh. Legs: `cpu-amd64`, `cpu-arm64`, `gpu-amd64`, `gpu-arm64`.
  Commands: `plan`, `preflight`, `sync`, `start` (detached), `status`, `manifest`, `verify`.
- Replaces `spark-build`, which drained a docker-compose vLLM replica and checked a LiteLLM peer. Neither exists
  any more: the fleet's models run in k8s. Its GPU knowledge is kept here: the NVIDIA check, the GB10 memory
  floor for `cuda-vllm`, and the small `MAX_JOBS`/`NVCC_THREADS` for a ~30 GB box. "Is the host free" is now a
  configurable `BUSY_CHECK_CMD`.
- The push secret crosses only on ssh's stdin, never argv or a log, and is shredded on the host when the run exits.
- Hermetic tests: the real remote scripts run through a stub `ssh` against a fixture checkout. Every gate is seen
  to refuse. One real bug was found that way: `pgrep -f` counted the probe's own command line, so every host read
  as "a build is already running".
