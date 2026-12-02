# Changelog

## 1.2.1

- **Waiting on a run no longer uses `pgrep -f craft-all.sh`.** That pattern matches every command line
  that mentions the name — the waiting command's own included — so a waiter could wait on itself or on an
  unrelated shell. `craft-all.sh` now writes `ROOT/craft-all.pid` while it runs (removed when it ends) and
  ends the report with `craft-all exit rc=<n> failed=<count>`. Step 4 waits on the pid printed at launch
  and reads that line; a report without it is a run that was killed.

## 1.2.0

- Add **craft-fonts provisioning** so local builds match the official (CI) releases. Every Craft app
  embeds a sibling `storytold/craft-fonts` checkout, pinning a revision, but most apps set
  `CRAFT_FONTS_DIR` only in CI — so a plain local build silently shipped **without** the CJK / Hebrew /
  Arabic / Thai UI faces (non-Latin text rendered as empty boxes). Before each app's build,
  `craft-all.sh` now resolves that app's pinned craft-fonts revision (its `packaging/fonts.sh`, else the
  CI workflow's `craft-fonts-ref` / `fonts-ref` / `CRAFT_FONTS_REF`), puts the shared `ROOT/craft-fonts`
  checkout there (clones if absent; otherwise moves it only when safe — never over a dirty tree or
  local-only commits), and exports `CRAFT_FONTS_DIR` (plus `CRAFT_FONTS_REQUIRED` where CI marks
  `require-craft-fonts`). Apps may pin different revisions; builds are serial, so each gets its own.
- Why it mattered: one app (lightcraft) self-provisions craft-fonts in its own `packaging/fonts.sh`, so
  it was the only one built *with* fonts — and the only one that could **hard-fail** when a pre-existing
  craft-fonts checkout went stale behind its pin (fonts.sh never updates an existing checkout). The
  other five were quietly building font-less. Provisioning fixes both: the stale-checkout failure and
  the fidelity gap.
- Report gains a per-app `fonts:` line; `--list` shows each app's resolved craft-fonts ref and whether
  the shared checkout already matches (and `[required]` where enforced).

## 1.1.1

- Fix: the run/dry-run commands now **forward `--deploy-dest "$CRAFT_DEPLOY_DEST"`** to the host.
  Config is read agent-side, but `craft-all.sh` runs on the build host over ssh and never sees the
  agent's env — so without forwarding it, `CRAFT_DEPLOY_DEST` was unset on the host and deploy
  silently stayed off (`deploy: <off>`) despite being configured. Documented the forwarding rule in
  step 1. (Script unchanged — it already honored `--deploy-dest`.)

## 1.1.0

- Add a **publish/deploy step**. When `CRAFT_DEPLOY_DEST` (or `--deploy-dest`) is set, each
  successfully-built app's `.dmg` + matching `-cli-*.zip` are rsync'd there over ssh from the build
  host after packaging (old versions kept, never deleted). Deploys by default when a destination is
  configured; `--deploy` forces it, `--no-deploy` skips. Uses macOS-`openrsync`-safe flags (`-rtz`,
  no `--chmod`). The report and `--list` now show the deploy destination and per-app deploy status.
- This restores a step that used to be a manual copy through an SMB mount at `/Volumes/Software` and
  silently lapsed when that share migrated to NFS+Kerberos — now it is scripted and mount-independent.

## 1.0.0

- Initial release. Refresh a suite of macOS app workspaces into `.dmg` artifacts on a build Mac,
  driven over ssh from a primate.
- `scripts/craft-all.sh`: generalized from the loose, unversioned script that lived on the build
  host — now takes `--root`/`$CRAFT_ROOT` (so the one versioned copy runs against any workspace),
  `--manifest`/`$CRAFT_MANIFEST` (clone any listed repo not yet present, so adding an app is one
  manifest line, across orgs), a `--list` dry run, and a robust PATH for non-login ssh on macOS.
  Discovery, `--ff-only` pulls, per-app drift, packaging and the report are unchanged.
- Config (`BUILD_HOST`, `CRAFT_ROOT`, `CRAFT_ARCH`, …) is read from env or
  `~/.config/craft-build.conf`; the public repo hardcodes no host, path or repo URL.
