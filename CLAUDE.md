# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a personal development environment repository (dotfiles + containerized dev environments) maintained by Jefferson J. Hunt. It contains shell configurations, dotfiles, and the **primates** Docker image build system.

## Repository Structure

- **Root directory**: Dotfiles and shell configuration (zshrc.template, zbase, zaliases, zfuncs, vimrc, etc.)
- **`codemonkey.dockerfile`**: Base Docker image (debian:13-slim) that all primates inherit from
- **`primates/`**: Specialized Docker images built on top of codemonkey (see `primates/CLAUDE.md` for details)
- **`setup`**: Host machine setup script that symlinks dotfiles into `$HOME` and `bin/` shims into `~/.local/bin/`
- **`bin/`**: Host shim scripts symlinked individually into `~/.local/bin/` — `primate-pull` (**the one** registry pull: ensures `<image>:latest` is local, pulling it from the fleet registry if not. The registry is NOT named in this public repo: `$CODEMONKEYS_REGISTRY` or `~/.config/code-monkeys/registry.conf` (`CODEMONKEYS_REGISTRY=<host:port>`); none = exit 2; an ECR registry is refused (the fleet retired AWS ECR for a self-hosted Harbor, g.deceiver forge F4). Auth is a **file**: `primate-pull --login` (the pull robot's secret on stdin) writes `~/.config/code-monkeys/docker/config.json` (0600, no credsStore), so pulls work over ssh and from zoo on a Mac without the keychain; see `primates/registry-lib.sh`), `aws` (local-first wrapper that falls back to running in the `minion` container if no `aws` binary is on PATH), `sops`/`age`/`age-keygen` (run in the `nyckel` primate), `spark-bench` (runs an eval harness in the `spark-bench` primate; see `007/skills/spark-bench/`), and `zoo` (see below). Every one of these ensures its image through `primate-pull`, as do `vault` and `primate()` — that logic used to be copied into five files and missing from the two that needed it most, so a pruned host met "pull access denied … may require 'docker login'" and was sent to `make`
- **`bin/zoo`**: `top(1)` for primates — one python3 script, standard library only (`curses`, HTTP over the docker unix socket, `subprocess`), implementing `zoo-spec.md`. Lists every container carrying the `primate.*` labels (running or stopped, with live CPU/memory/pids), and on the selection: `a` attach/resume a session's tmux, `e` a new shell, `x` remove after a confirm, `n`/`s` start a primate/session from the roster. **zoo runs inside tmux, one instance per terminal**: launched outside tmux it re-execs itself into its OWN unique session (`tmux new-session -s zoo-<uuid>`, no `-A`, so terminals do not mirror), as window 0, and `a`/`e`/`n`/`s` open **new tmux windows** rather than handing over the terminal — so the list keeps refreshing and there is no hand-off code (the source of most of the earlier zsh version's bugs). `ctrl-b w`/`ctrl-b 0` switch and return; a `primate-session` nests tmux, so its prefix is doubled (`ctrl-b ctrl-b`). **tmux is a host prerequisite** — in every primate image, but a bare host needs it installed; without it `zoo` exits with a message (no fallback, by design). `--once` is the exception: a plain unwrapped frame, no tmux needed. Each launch is its own instance (its own list process and session); primates are shared via the docker daemon, not tmux windows. `q` returns to the shell — exits if only the list window is open, else detaches the client so launched/attached windows keep running; stale sessions zoo created (marked with a `@zoo` tmux option, detached, only the list window) are reaped on startup — a user's session merely named `zoo-…` is never touched. Seams add `ZOO_SESSION`. Refusing inside an existing tmux still holds (running in a foreign session is a possible later change). Design points that are not preferences: identification is by label only (never image name — `spark-bench` eval containers share the roster's image); every action re-inspects the selected **64-character id** at the moment of action, so a same-named recreated session is refused, not hit; the container zoo runs in (from `/containers/<id>/` in `/proc/self/mountinfo`, empty on a host) is marked `(here)` and never a target; new windows are targeted at the session with a trailing colon (`new-window -t zoo:`) because window 0 shares the session name; launch and attach call the **zsh functions** by sourcing `~/.zfuncs` in a child zsh, so `zfuncs` stays the one owner of mounts, guards and first-run sync; stats use the API's `one-shot=true` (~6 ms) and compute CPU% as a delta between ticks, so there is no sampler process, no coprocess, no stream. Reaches hosts via `setup`'s `bin/` symlink and home volumes via `upgrade-home.sh`; inside a primate the roster is empty (standalone `~/.zfuncs`, no `primates/`), so `n`/`s` are not offered there. Tests: `python3 -m unittest discover -s tests -p 'test_zoo*.py'` — a hermetic model suite; a pty suite that runs zoo from an interactive `zsh -f -i` (job control on) against a fake daemon and a stub tmux (asserting the tmux commands zoo issues); and a real-tmux end-to-end case against an isolated server (`TMUX_TMPDIR`) that caught a target bug the stub could not. Opt-in live suite `ZOO_LIVE=1` needs tmux/zsh/docker. Seams: `DOCKER_HOST`, `ZOO_ZFUNCS`, `ZOO_MOUNTINFO`, `ZOO_TMUX`, `ZOO_HOST_CAPS`, `ZOO_CONFIG`. **UX (v0.3.0):** rows coloured by state (fallback to plain attributes with no colour, so colour is never the sole signal); the title shows host cpu/RAM from `/info` and a Σ of the running primates; the launch picker greys and refuses images this host can't run (`IMAGE_REQUIREMENTS` + `host_capabilities`/`runnable`: cuda-* need an NVIDIA GPU, spark-bench amd64); the picker, name prompt and kill confirm are centered curses popup boxes; and a letter in the picker is type-ahead (`jump`). All the new decisions are pure functions with unit tests (`style_token`, `aggregate`, `host_facts`, `host_capabilities`, `runnable`, `jump`). **Launch directory (v0.5.2):** `n`/`s` end with a directory prompt (pre-filled with zoo's cwd, home-abbreviated) and start the window there (`new-window -c <dir>`), so each primate can run in a different workspace; the launchers still own the `$HOME` refusal, but zoo pre-flights a non-existent dir and `$HOME` itself so `~` can be edited to a subdirectory instead of the window dying (`abbreviate_home`, `expand_home`, `workdir_problem`, all unit-tested). **v0.5.3** adds **Tab completion** on that prompt — case-insensitive, substring, directories-only (matching the maintainer's zsh `matcher-list`): one match fills and appends `/`, several fill the common stem and list candidates (`complete_dir`); the candidate line is always drawn (blank when none) so the popup keeps a constant height and `_popup`'s per-row blanking clears a vanished list. **Settings (v0.5.0):** per-machine prefs persist in a plain `key = value` `~/.zoo` (`ZOO_CONFIG` overrides; a bad/unknown line warns and falls back to the field default, never blocks start; precedence is defaults < `~/.zoo` < `--interval`). `,` opens a centered settings screen (up/down move, left/right change, Enter/`w` save, Esc/`q` cancel) editing `interval`, the `header`/`selected` styles and the `running`/`stale`/`pending` colours; saving writes the file and applies live (interval + styles re-resolve, no restart). The **header now defaults to bold-underline and the selection to reverse** — before, both were reverse and the selected row read as a second header bar. Pure, unit-tested: `parse_config`/`render_config`, `resolve_interval`, `style_attr`/`curses_color`, `cycle_setting`. **Image updates (v0.6.0):** zoo flags a running primate whose image is behind the registry and can roll it forward. It asks `primate-pull --check <img>` (new: a read-only registry-v2 digest lookup over curl — the daemon's CA + the robot cred from the pull config, nothing printed — reporting `current|update|missing|local|unknown`; an image from the retired ECR reads `update`), **once at startup and again on `C`** (never every refresh), marks a behind row's image with `↑`, and on **`u`** rolls the selected primate onto the newest build: for a session it `primate-pull --force`s (new: re-pulls a present `:latest`, the one thing plain pull won't do), stops the old container (the `<image>-home` volume persists) and recreates it through the §7.2 launchers; for a foreground primate it only pulls. Pure, unit-tested `check_updates`/`update_action`/`_cells` mark + an end-to-end tty roll test; see `zoo-spec.md` §7.9. **v0.6.1:** a rolled session is recreated in its OWN workspace (the mount is read off the old container, not zoo's launch dir, `workspace_mount`), and the confirm (kill + update) now answers only `y`/`n`/`Esc`/`q` and states those keys — a stray key is ignored, not a silent cancel.
- **`vault`**: Secrets manager — stores `ssh/`, `aws/`, `env`, `face`, `gitconfig`, `nfs/` SOPS+age-encrypted (binary mode, one `.sops` file per original) in the private `hemlighet` repo (`~/.local/share/hemlighet` by default — `VAULT_HEMLIGHET` overrides, a legacy `~/hemlighet` is still honoured; under `code-monkeys/personal/`); encrypt/decrypt runs in the containerized `nyckel` primate. `unlock`/`lock`/`status`/`rekey`; sync between machines is hemlighet git push/pull
- **`bin/nfs`**: Mounts the fleet's **Kerberos-only NFSv4** shares from a workstation — `nfs --setup` (writes `/etc/krb5.conf`, takes the first ticket), `nfs --mount SERVER/PATH TARGET`, `--umount`, `--login`, `--status`. The server exports `sec=krb5` with NFSv3/rpcbind off, so a mount needs three things that each failed silently before this existed: a `krb5.conf` naming the KDC (DNS lookup is off), a ticket, and explicit `vers=4,sec=krb5` (Finder's `nfs://` and `showmount` speak v3 and time out). **Names no realm/host** (public repo): `KEY=VALUE` settings resolve env → `~/.config/code-monkeys/nfs.conf` → the vault's `nfs/nfs.conf`, parsed, never sourced (`NFS_REALM`, `NFS_KDC`, `NFS_DOMAIN`, `NFS_PRINCIPAL`, `NFS_EXPORT_ROOT` — which turns `SERVER/PATH` into `SERVER:<root>/PATH` — and `NFS_EXPORT_ROOT[server]`); none = exit 2, or `--setup` asks on a terminal. **The credential is a keytab, never a stored password** (`$NFS_KEYTAB` → `~/.config/code-monkeys/nfs.keytab` → vault `nfs/user.keytab`; made once on the KDC with `ktadd -norandkey` so the password stays valid); with none, `kinit` prompts for the principal's *Kerberos* password (not the login password), and no terminal = exit 3. Design points that are not preferences: `kinit -k -t` is the one spelling MIT and macOS's Heimdal share; a `krb5.conf` that already knows the realm is left alone and a foreign one is never replaced without `--force` (`.bak` kept); `--mount` is idempotent and refuses a target holding a different share; macOS mounts **unprivileged** first (a user may mount onto a dir they own — verified, no `resvport` needed) and only then falls back to sudo, Linux goes straight to sudo; refused inside a container (mount on the host, reach it through the workspace mount); bash 3.2 only (the Macs have no other). Tickets last 10h — nothing renews them yet, `nfs --login` does it by hand. **A krb5 mount whose ticket has lapsed does not fail, it BLOCKS** (macOS marks it `not responding`; `cd` into it hangs forever), so the script never enters or stats a target — it resolves the parent and reads the mount table — `--status` flags such mounts from `nfsstat -m`, and `--umount --force` clears one. A ticket must be for the configured principal to count (one for another realm is not a ticket); realm/KDC/domain must be plain names (they reach a root-written `krb5.conf`); on macOS a failed unprivileged mount goes to sudo only when the error is about privilege. Tests: `tests/test_nfs.py` (stub `kinit`/`klist`/`mount`/`umount`/`sudo`; seams `NFS_CONF`, `NFS_VAULT_DIR`, `NFS_KRB5_CONF`, `NFS_OS`, `NFS_SUDO`, `NFS_IN_CONTAINER`).
- **`zfuncs`**: Shell functions for launching containers (`primate()`, `primate-session()`, `primate-session-list()`, `primate-session-resume()`, `primate-session-kill()`, `primate-upgrade()`, `clamscan()`, etc.). `primate()` runs a foreground `--rm` container tied to the TTY; `primate-session()` runs a **detached, named, long-lived** container (PID 1 = `sleep infinity`) and `docker exec`s into an in-container `tmux` session, so the session survives SSH disconnects — reconnect and re-run `primate-session <image>` to re-attach. A second positional argument names the session (`primate-session claude scratch`), so one image can have several in flight at once. Both launchers label their containers `primate.managed`, and `primate()` also sets `primate.image`, so a single filter finds every primate; session containers carry `primate.session`, `primate.image` and `primate.name` on top of that (see `zoo-spec.md`) — `primate-session-list` shows what is in flight and `primate-session-kill <session>` tears one down (the `<image>-home` volume persists). Both resolve through the label, never a bare container name, so an unrelated container that shares a session's name can never be matched. `primate-session-resume <session>` re-attaches by session name alone, without having to remember the image, and with one session in flight the argument is optional; it refuses to attach the session you are already sitting in to itself. All three share one label-based resolver, so -kill and -resume can never disagree about which container a name means. **zsh completion** covers `primate`, `primate-session` (images, then live session names), `primate-session-kill`/`-resume` (live sessions) and `primate-upgrade` (only the primates that actually have a home volume, plus `--all`), with `--no-workspace`/`--allow-home` offered on both launchers. On the **first run of an image** (no `<image>-home` volume yet) both seed the volume from the image and then run `primates/upgrade-home.sh` against it, so the repo's real configs are in place before the shell starts — the images can only ship placeholders for the gitignored ones (`opencode.json` names `LITELLM_HOST`; the claude primate's `settings.json`/`commands` likewise), and nothing on the `primate` path used to replace them, so a clean install could not produce a working opencode. Seeding happens first because docker copies image content only into a volume that is empty at mount time. It never blocks the launch: no host repo checkout (inside a primate, say) warns and starts with image defaults. Both `primate()` and `primate-session()` refuse to start from `$HOME` — the workspace mount is `$(pwd)`, so that would hand the container every dotfile read-write; pass `--allow-home` to mean it, or `--no-workspace` to skip the mount (`primate-session` re-attaching to an existing container makes no new mount and is never refused).
- **`primates/upgrade-home.sh`**: The one home-volume dotfile-sync script, run inside a `codemonkey:latest` container against a `<image>-home` volume. Both `primate-upgrade` (in `zfuncs`) and `make <name>.upgrade` invoke it; it used to be duplicated inline in both, and the copies had drifted. It syncs the shell dotfiles, the claude config (`settings.json`, `CLAUDE.md`, `commands/`), and — last and guarded, like `primate-pull` and `zoo` — the **007 agent skills** by running `007/skills/scripts/install-skills.sh`, so a primate's `~/.claude/skills`/`~/.kiro/skills` get the repo's skills on first-run seed and on every upgrade. It runs the plain script, not `make` — code-monkeys Makefiles are host entry points and are never invoked inside a container; the Makefile's `install` target delegates to the same script, so host `setup` and the in-container sync share one definition. A missing or failed install warns but never aborts the rest of the sync.
- **`docker-shim`** / **`hostpath`**: Baked into every codemonkey-based image as `/usr/local/bin/docker` and `/usr/local/bin/hostpath` — see Docker-out-of-Docker below.
- **`env`**: Environment variable definitions (tokens, API keys) — never commit secrets here
- **`aws/`**: AWS CLI config and credentials — managed by vault, never commit plaintext
- **`claude/`**: Claude Code settings, custom slash commands, and `CLAUDE.md` (global user memory copied to `~/.claude/CLAUDE.md` in the claude primate — carries the Docker-out-of-Docker note). `setup` links the settings and commands **into** the real `~/.claude` (via `CHILD_LINKS`): `~/.claude/settings.json` and `~/.claude/commands` → this repo. Note `~/.claude` itself must stay a **real directory** — it is Claude Code's live state (credentials, history, projects, daemon cache), so it can never *be* a symlink. (The old `DIR_LINKS` entry `claude::claude` created `~/.claude/claude`, a path nothing reads; the settings never reached Claude Code at all. Fixed.) An existing real `settings.json`/`commands` is never clobbered — setup skips it and tells you to remove it first if you want the repo to manage it. Also copied into the claude primate image by `make -C primates <img>.upgrade`.
- **`007/skills/`**: Agent skills library — portable skills installed into `~/.kiro/skills/` and `~/.claude/skills/` by `setup` on a host, and into a primate's home volume by `upgrade-home.sh` (so first-run seed and `make <name>.upgrade`/`primate-upgrade` both give primates the skills — `~/.claude` is not bind-mounted, only `~/.ssh`/`~/.aws` are). One definition of the install, `007/skills/scripts/install-skills.sh`: the Makefile's `install` target delegates to it (host `setup`), and `upgrade-home.sh` runs it directly (the in-container sync), so no Makefile is ever run inside a container. Run `make test` from `007/` to test. See `007/skills/CONTRIBUTING.md` for authoring guidelines.
- **`Library/`**: macOS-only assets (`KeyBindings/DefaultKeyBinding.dict` is copied to `~/Library/KeyBindings` by setup)
- **`spark/`**: DGX Spark cluster ops. `spark/cluster/` is a host-name-agnostic vLLM replica cluster (compose stacks, scripts, runbook) that consumes the `cuda-vllm` primate, fronted by a model-aware LiteLLM router. Hosts and roles come from a gitignored `spark/cluster/cluster.env`; the maintainer's deployment is currently a single DGX Spark replica (`REPLICAS="hutch.tworivers"`) with the router on the control-plane host (`LB_HOST=minerva.tworivers`, port 8888) — `starsky` was repurposed out of the pool 2026-06-10. See `spark/cluster/CLAUDE.md`.

## Build Commands

All Docker builds are run from the `primates/` directory:

```bash
cd primates
make all                    # Build codemonkey base + all standard targets
make codemonkey.build       # Build just the base image (builds from parent dir)
make <name>.build           # Build a specific image (claude, miniforge3, embedded, etc.)
make all UNSAFE_SSL=true    # Build with SSL verification disabled (tainted build)
make all FRESH=false        # Skip freshclam during codemonkey build (faster, no ClamAV DB update)
make cuda-base.build        # Shared CUDA base (cuda-base:runtime + cuda-base:devel); auto-built by the cuda-* targets
make cuda-llama-cpp.build   # Requires an NVIDIA host — llama.cpp, cross-GPU sm_89/120/121
make cuda-comfy.build       # Requires an NVIDIA host — ComfyUI, cross-GPU
make cuda-vllm.build        # Requires an NVIDIA host — vLLM source build (latest stable release, resolved at build time), native sm_89/120/121 cutlass
make cuda                   # Base + all standard + the three cuda-* GPU images
make clean                  # Remove all built images
```

## Image Hierarchy

```
debian:13-slim → codemonkey → miniforge3 (miniforge3-env) → claude (claude-env)
                            │                             → opencode (opencode-env)
                            │                             → aichat (aichat-env)
                            │                             → kiro (kiro-env)
                            │                             → spark-bench (spark-bench-env, x86-only)
                            → embedded
                            → rust
                            → lamp
                            → huggingface
                            → minion

nvidia/cuda:13.2.1 → cuda-base (runtime + devel flavors; nvtop, codemonkey user, cross-GPU arch defaults)
                       → cuda-llama-cpp (multi-stage: full/light/server; cross-GPU sm_89/120/121)
                       → cuda-comfy
                       → cuda-vllm       (vLLM latest-release source, native sm_89/120/121 cutlass — backs the spark-cluster, runs on the 4090s)

alpine:3.21        → nyckel    (standalone, NOT from codemonkey — age + sops only; the engine behind `vault`)
```

Miniforge3-derived images each get a conda environment (`<image>-env`) that is auto-activated at login. See `primates/CLAUDE.md` for details on adding this to new images.

The codemonkey/miniforge3 chain is **arch-aware via runtime detection** (`uname -m`, `dpkg --print-architecture`) and **TARGETARCH** — the same dockerfiles build cleanly on both aarch64 (Mjolnir, primary dev) and x86_64 (intel-nuc.tworivers, used for `spark-bench`). The three `cuda-*` images resolve their upstream versions (latest stable vLLM / llama.cpp / ComfyUI release + the matching torch) at build time via `primates/resolve-versions.py` and record them in OCI labels; CUDA 13.2.1 / Ubuntu 24.04 stay pinned (see `primates/CLAUDE.md` *Upstream versions*). The CUDA chain builds from `cuda-base`, whose arch defaults span sm_89 (RTX 4090), sm_120 (RTX 5090), and sm_121 (DGX Spark) so the family runs on x86 NVIDIA boxes as well as Spark. `cuda-vllm` now ships native sm_89 alongside sm_120/sm_121 (so it runs on the 4090s too); pass `--build-arg TORCH_CUDA_ARCH_LIST="12.0 12.1+PTX"` for a slimmer Spark-only build.

## Registry — published to the fleet registry (`codemonkeys/*`)

The whole family is published to the fleet's private registry as `<registry>/codemonkeys/*` — a self-hosted Harbor
since g.deceiver forge F4 (AWS ECR is retired; every script here refuses it). **This repo is public and names no
host**: the registry is `$CODEMONKEYS_REGISTRY` or the `CODEMONKEYS_REGISTRY=<host:port>` line of
`~/.config/code-monkeys/registry.conf` (`primates/registry-lib.sh`). Images are **multi-arch** (`linux/amd64` +
`linux/arm64`) so any fleet host pulls its native arch. Exceptions: **`spark-bench` is amd64-only**, and
**`cuda-base` publishes `:runtime` + `:devel`** (no `:latest`). Because the CPU chain `FROM`s local tags, a clean
multi-arch build means building the chain **natively on one x86_64 host and one aarch64 host**:

```bash
# on an x86_64 push host AND an aarch64 push host, with the push robot for that run (CM_PASSWORD_STDIN=1 or
# GD_REGISTRY_PASSWORD_FILE; g.deceiver's harbor-cred.sh build-push -- ...):
primates/build-push.sh                       # CPU chain -> <name>:latest-<amd64|arm64>
primates/build-push.sh cuda-comfy cuda-llama-cpp   # GPU images, on a GPU host of each arch
primates/manifest-push.sh                     # then once: assemble multi-arch :latest via buildx imagetools
```

**Auth is a file, never `docker login` into the shared `~/.docker` and never the keychain.** Pulls: `primate-pull
--login` stores the pull-only robot (`robot$primate-pull`, the `codemonkeys` project only) in
`~/.config/code-monkeys/docker/config.json` (0600, no credsStore); every pull runs with `DOCKER_CONFIG` there.
Pushes: `build-push.sh` / `manifest-push.sh` log the push robot in to a THROWAWAY `DOCKER_CONFIG` for the pushes alone
(no credential = exit 8, nothing built). The docker DAEMON must trust the registry's CA (a host:
`/etc/docker/certs.d/<registry>/ca.crt`; a Mac: the CA in the System keychain, then restart Docker Desktop). The old
ECR credential helper's `credHelpers` entries are removed by `setup` and `upgrade-home.sh`.

## Docker-out-of-Docker

Every codemonkey-based primate can drive the **host's** Docker daemon. **Never conclude Docker is
unavailable without running `docker version` first** — agents have repeatedly given up on
Docker-dependent verification for want of this check.

- **Installed:** `docker-ce-cli`, `docker-buildx-plugin` and `docker-compose-plugin` are in the
  base image, so `docker build`, `docker buildx` and `docker compose` all work in every primate
  (`acl`/`setfacl` is there too).
- **How the socket gets in:** `primate()` / `primate-session()` bind-mount `/var/run/docker.sock`
  and pass `--group-add <socket gid>` (`_primate_docker_gid`: `stat -c %g` on Linux; always `0` on
  macOS, where Docker Desktop's VM presents the socket as `root:root 660` — `--group-add 0` grants
  only the root *group's* rw bit on the socket, not root privileges). That makes plain `docker …`
  work as the unprivileged `codemonkey` user: no sudo, no chmod, no chgrp.
- **If the socket is still denied** (container started by hand without `--group-add`, an older
  `zfuncs` on the host): `/usr/local/bin/docker` is a shim that shadows `/usr/bin/docker` — when
  the socket is not writable and `sudo -n true` succeeds it re-execs the CLI under `sudo -n`,
  quietly, so `docker …` still works. `sudo docker …` is the manual equivalent. Never
  `chmod`/`chgrp` the socket: on a Linux host that inode *is* the host's socket.
- **Bind mounts resolve on the DAEMON HOST, not inside the primate.** `-v /path:/x`, `--mount`,
  and compose `volumes:` are interpreted by the host daemon, so container-local paths (`/tmp/…`,
  `/home/codemonkey/…`) either come up as an EMPTY directory created on the host (a compose
  `./data` mount silently empty) or fail with Docker Desktop's file-sharing error. Only dirs shared
  from the host can be bind-mounted, and only under their HOST path. `primate()` exports those:
  `HOST_WORKSPACE` (host dir at `~/workspace`), `HOST_SSH_DIR`, `HOST_AWS_DIR`. Translation rule:
  `/home/codemonkey/workspace/<x>` → `$HOST_WORKSPACE/<x>`, e.g.
  `docker run -v "$HOST_WORKSPACE/evoc/data:/data" …`; `hostpath ~/workspace/evoc/data` prints it
  (exit 1 for a path that cannot be mounted at all). For compose keep the file local but resolve
  `./` on the host: `docker compose -f ~/workspace/evoc/compose.yaml --project-directory
  "$(hostpath ~/workspace/evoc)" up`. `docker build .`, `docker cp` and `COPY` are unaffected —
  the client streams those from inside the primate.
- The `claude` primate also ships this note as `~/.claude/CLAUDE.md` (from `claude/CLAUDE.md`), so
  Claude Code sees it in every project.

## Key Conventions

- Dockerfiles use `<image-name>.dockerfile` naming; `codemonkey.dockerfile` lives at root, all others in `primates/`
- Container user is `codemonkey` (UID/GID 1000) with sudo, shell is zsh with Oh-My-Zsh
- APT cleanup pattern in Dockerfiles: `apt-get autoclean -y && apt-get autoremove -y && rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*`
- Standard images are **multi-arch (amd64 + arm64), published to the fleet's self-hosted Harbor** (`codemonkeys/*`; see Registry above — AWS ECR was retired, g.deceiver forge F4) — `spark-bench` is amd64-only; the `cuda-*` images build from `cuda-base` with cross-GPU arch defaults (sm_89/sm_120/sm_121), including `cuda-vllm` (override its `TORCH_CUDA_ARCH_LIST` for a slimmer single-target build)
- Shell config is layered: `zshrc.template` sources `~/.zbase` only; `zbase` in turn sources `~/.zfuncs` and `~/.zaliases`
- Git remote `origin` is the self-hosted **Gitea** (`ssh://git@git.tworivers:2222/jeffersonjhunt/…`), the source of truth — push there, never to GitHub (now a stale mirror the PO re-populates from Gitea); main branch is `master`
- Vault-managed plaintext (`ssh/`, `aws/`, `env`, `face`, `gitconfig`, `nfs/`) is gitignored — this repo is PUBLIC and never holds secrets, plaintext or encrypted; the encrypted copies live only in `hemlighet`
- `UNSAFE_SSL=true` build arg disables SSL verification for curl, wget, git, conda, npm, and apt HTTPS during build; skips freshclam; sets `TAINTED_BUILD=true` env var in the image (login warning displayed to user). All config changes are reverted at the end of each install RUN so verification is restored at runtime.
- `FRESH=false` build arg skips `freshclam` (ClamAV signature DB update) on `codemonkey.dockerfile` to speed up builds. Independent of `UNSAFE_SSL` — either knob will skip freshclam.
