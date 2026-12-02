#!/usr/bin/env bash
# craft-all.sh — pull, build, package and publish a set of macOS app workspaces.
#
# Pure mechanism, no private data: it operates on whatever repos live under a ROOT
# directory. For every sibling directory that has packaging/macos/package.sh it:
#   0. (optional) clones any repo named in a manifest that is not yet present
#   1. git fetch + git pull --ff-only      (unless --no-pull)
#   2. records the drift since the previous HEAD
#   3. provisions craft-fonts at the revision the app pins, and builds with it (see below)
#   4. runs packaging/macos/package.sh --arch <arch>   (unless --no-package)
#   5. reports the resulting .dmg
#   6. (optional) deploys the .dmg + matching -cli .zip to DEPLOY_DEST via rsync-over-ssh
#
# craft-fonts provisioning (step 3): every Craft app embeds a sibling storytold/craft-fonts
# checkout in its official (CI) build, pinning a revision (in packaging/fonts.sh or the CI
# workflow's craft-fonts-ref). But most apps' LOCAL packaging never sets CRAFT_FONTS_DIR —
# only CI does — so a plain local build silently ships without the CJK/Hebrew/Arabic/Thai
# UI faces (the one app whose fonts.sh self-provisions is also the only one that can hard-
# fail on a stale checkout). To match the official releases, before each app's build we
# resolve its pinned revision, put the shared checkout there (clone if absent; otherwise
# move it only when safe — never over a dirty tree or local-only commits), and export
# CRAFT_FONTS_DIR (plus CRAFT_FONTS_REQUIRED where CI enforces it). Apps may pin different
# revisions; builds are serial, so each gets its own just before it runs.
#
# Usage: craft-all.sh [--root DIR] [--manifest FILE] [--arch aarch64|x86_64|universal]
#                     [--no-pull] [--no-package] [--only "app1 app2 ..."]
#                     [--deploy | --no-deploy] [--deploy-dest USER@HOST:PATH] [--list]
#
#   --root DIR       workspace root holding the app repos (default: this script's dir,
#                    or $CRAFT_ROOT). Lets the one versioned copy run against any root.
#   --manifest FILE  "name = git-remote" lines; any name not already cloned under ROOT
#                    is cloned before the build (default: $CRAFT_MANIFEST, else
#                    $ROOT/craft.manifest if it exists). '#' comments and blanks ignored.
#   --deploy-dest X  rsync destination for built artifacts (default: $CRAFT_DEPLOY_DEST),
#                    e.g. user@host:/path. When set, each rc=0 app's .dmg and its
#                    matching -cli-*.zip are rsync'd there after packaging.
#   --deploy         force the deploy on (errors if no destination is configured).
#   --no-deploy      skip the deploy even if a destination is configured.
#                    Default: deploy iff a destination is configured.
#   --list           print the clone/build/deploy plan, then exit (no network, no build).
#
# Waiting on a run: it writes its pid to ROOT/craft-all.pid while it runs (removed when it ends) and
# ends the report with one line, "craft-all exit rc=<n> failed=<count>". Wait on the pid, then read
# that line — a report without it is a run that was killed, not one that finished. Do not wait with
# `pgrep -f craft-all.sh`: it matches every command line that mentions the name, the waiter's included.
#
# Artifacts land in each app's dist/release/; old version-stamped builds are kept, both
# locally and at the destination (the deploy never deletes).
set -u

# Non-login ssh on macOS drops almost all PATH; package.sh needs brew tools, the cargo
# toolchain and ~/.local/bin shims. Set a robust PATH so this runs the same over ssh.
export PATH="$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${CRAFT_ROOT:-$SELF_DIR}"
MANIFEST="${CRAFT_MANIFEST:-}"
ARCH="${CRAFT_ARCH:-aarch64}"
DEPLOY_DEST="${CRAFT_DEPLOY_DEST:-}"
DEPLOY=""          # "" = auto (deploy iff DEPLOY_DEST set); 1 = force on; 0 = skip
PULL=1
PACKAGE=1
ONLY=""
LIST=0

while [ $# -gt 0 ]; do
  case "$1" in
    --root) ROOT="$2"; shift 2 ;;
    --manifest) MANIFEST="$2"; shift 2 ;;
    --arch) ARCH="$2"; shift 2 ;;
    --deploy-dest) DEPLOY_DEST="$2"; shift 2 ;;
    --deploy) DEPLOY=1; shift ;;
    --no-deploy) DEPLOY=0; shift ;;
    --no-pull) PULL=0; shift ;;
    --no-package) PACKAGE=0; shift ;;
    --only) ONLY="$2"; shift 2 ;;
    --list) LIST=1; shift ;;
    -h|--help) awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

ROOT="$(cd "$ROOT" 2>/dev/null && pwd)" || { echo "root not found: $ROOT" >&2; exit 1; }
[ -n "$MANIFEST" ] || { [ -f "$ROOT/craft.manifest" ] && MANIFEST="$ROOT/craft.manifest"; }

# resolve whether we deploy: explicit flag wins; otherwise deploy iff a destination is set
DO_DEPLOY=0
case "$DEPLOY" in
  1) [ -n "$DEPLOY_DEST" ] || { echo "--deploy needs a destination (CRAFT_DEPLOY_DEST / --deploy-dest)" >&2; exit 2; }; DO_DEPLOY=1 ;;
  0) DO_DEPLOY=0 ;;
  *) [ -n "$DEPLOY_DEST" ] && DO_DEPLOY=1 ;;
esac

ts() { date "+%Y-%m-%d %H:%M:%S"; }
REPORT="$ROOT/craft-all.report.txt"
say() { echo "$@" | tee -a "$REPORT"; }

workspace_version() {  # $1 = repo dir
  awk '/^\[/{p=($0=="[workspace.package]");next} p&&$1=="version"{gsub(/[" ]/,"",$3);print $3;exit}' "$1/Cargo.toml" 2>/dev/null
}

# --- craft-fonts provisioning ---------------------------------------------------------
# Every Craft app embeds storytold/craft-fonts in its official (CI) build, pinning a
# revision; its local packaging usually does NOT set CRAFT_FONTS_DIR (only CI does), so a
# plain local build ships without the embedded CJK/Hebrew/Arabic/Thai UI faces. We mirror
# CI: resolve each app's pinned craft-fonts revision, put the shared checkout there, and
# export CRAFT_FONTS_DIR (plus CRAFT_FONTS_REQUIRED where CI enforces it) for that build.
# Apps may pin different revisions; builds are serial, so each gets its own just-in-time.

# The craft-fonts revision an app builds against: its packaging/fonts.sh pin is
# authoritative (e.g. lightcraft); otherwise the craft-fonts-ref / fonts-ref /
# CRAFT_FONTS_REF pinned in its CI workflows. Echoes a 40-hex sha; or the sentinel
# "default" for an app whose CI embeds craft-fonts but pins no sha (its ref resolves to
# the craft-fonts default-branch tip, e.g. solidcraft's empty env.CRAFT_FONTS_REF); or
# nothing when the app does not embed craft-fonts at all.
fonts_ref() {  # $1 = app dir
  local d="$1" sha
  sha="$(grep -oE 'revision=[0-9a-f]{40}' "$d/packaging/fonts.sh" 2>/dev/null | head -1 | cut -d= -f2)"
  [ -n "$sha" ] && { echo "$sha"; return 0; }
  sha="$(grep -rhoE '(craft-fonts-ref|fonts-ref|CRAFT_FONTS_REF): *[0-9a-f]{40}' \
          "$d/.github/workflows" 2>/dev/null | grep -oE '[0-9a-f]{40}' | head -1)"
  [ -n "$sha" ] && { echo "$sha"; return 0; }
  # Unpinned consumer: CI checks out storytold/craft-fonts and exports CRAFT_FONTS_DIR,
  # but pins no sha, so it builds against the craft-fonts default-branch tip.
  if grep -rqE 'storytold/craft-fonts' "$d/.github/workflows" 2>/dev/null \
     && grep -rqE 'CRAFT_FONTS_DIR' "$d/.github/workflows" 2>/dev/null; then
    echo default
  fi
}

# 1 if the app's CI marks craft-fonts required (hard-fail on a missing face), else 0.
fonts_required() {  # $1 = app dir
  grep -rqE 'require-craft-fonts: *true|CRAFT_FONTS_REQUIRED' "$1/.github/workflows" 2>/dev/null \
    && echo 1 || echo 0
}

# Put the shared craft-fonts checkout at <sha>: clone if absent, else move it there
# conservatively — never over a dirty tree or local-only commits. Echoes a status note.
provision_fonts() {  # $1 = craft-fonts dir, $2 = sha or "default"
  local fd="$1" sha="$2" head
  [ -d "$fd/.git" ] || git clone -q https://github.com/storytold/craft-fonts "$fd" 2>/dev/null \
      || { echo "clone FAILED"; return 0; }
  if [ "$sha" = default ]; then
    [ "$PULL" = 1 ] && git -C "$fd" fetch -q origin 2>/dev/null
    sha="$(git -C "$fd" ls-remote https://github.com/storytold/craft-fonts HEAD 2>/dev/null | cut -f1)"
    [ -n "$sha" ] || sha="$(git -C "$fd" rev-parse origin/HEAD 2>/dev/null)"
    [ -n "$sha" ] || { echo "default-tip unresolved"; return 0; }
  fi
  head="$(git -C "$fd" rev-parse HEAD 2>/dev/null)"
  [ "$head" = "$sha" ] && { echo "ok (${sha:0:12})"; return 0; }
  [ -z "$(git -C "$fd" status --porcelain 2>/dev/null)" ] || { echo "DIRTY, using ${head:0:12}"; return 0; }
  git -C "$fd" cat-file -e "${sha}^{commit}" 2>/dev/null || { [ "$PULL" = 1 ] && git -C "$fd" fetch -q origin 2>/dev/null; }
  git -C "$fd" cat-file -e "${sha}^{commit}" 2>/dev/null || { echo "ref missing, using ${head:0:12}"; return 0; }
  # Refuse if HEAD carries commits not reachable from the ref and not on any remote
  # (would orphan local work); a forward/rewind along a shared, pushed line is safe.
  [ -z "$(git -C "$fd" log --oneline "${sha}..HEAD" --not --remotes 2>/dev/null)" ] \
    || { echo "local commits, using ${head:0:12}"; return 0; }
  git -C "$fd" checkout -q --detach "$sha" 2>/dev/null \
    && echo "synced ${head:0:12} -> ${sha:0:12}" || echo "checkout FAILED (${sha:0:12})"
}

# resolve the clone plan from the manifest (name<TAB>remote for names missing under ROOT)
clone_plan() {
  [ -n "$MANIFEST" ] && [ -f "$MANIFEST" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%%#*}"
    case "$line" in *=*) ;; *) continue ;; esac
    name="${line%%=*}"; name="$(echo "$name" | tr -d '[:space:]')"
    remote="${line#*=}"; remote="$(echo "$remote" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')"
    [ -n "$name" ] && [ -n "$remote" ] || continue
    [ -d "$ROOT/$name/.git" ] && continue
    printf '%s\t%s\n' "$name" "$remote"
  done < "$MANIFEST"
}

if [ "$LIST" = 1 ]; then
  echo "root:     $ROOT"
  echo "manifest: ${MANIFEST:-<none>}"
  echo "arch:     $ARCH"
  echo "deploy:   $([ "$DO_DEPLOY" = 1 ] && echo "$DEPLOY_DEST" || echo "<off>")"
  echo "would clone:"
  clone_plan | while IFS=$'\t' read -r n r; do echo "  $n <- $r"; done
  echo "would build (dirs with packaging/macos/package.sh):"
  fd="${CRAFT_FONTS_DIR:-$ROOT/craft-fonts}"
  fhead="$([ -d "$fd/.git" ] && git -C "$fd" rev-parse HEAD 2>/dev/null)"
  for d in "$ROOT"/*/; do
    [ -f "${d}packaging/macos/package.sh" ] || continue
    n="$(basename "$d")"
    if [ -n "$ONLY" ]; then case " $ONLY " in *" $n "*) ;; *) continue ;; esac; fi
    ref="$(fonts_ref "${d%/}")"
    if [ "$ref" = default ]; then
      echo "  $n  (craft-fonts: default-branch tip)"
    elif [ -n "$ref" ]; then
      req="$([ "$(fonts_required "${d%/}")" = 1 ] && echo ' [required]')"
      if [ "$fhead" = "$ref" ]; then echo "  $n  (craft-fonts ${ref:0:12}: ok$req)";
      else echo "  $n  (craft-fonts ${ref:0:12}: would provision from ${fhead:0:12}$req)"; fi
    else
      echo "  $n  (no craft-fonts)"
    fi
  done
  exit 0
fi

: > "$REPORT"
PIDFILE="$ROOT/craft-all.pid"
FAILED=0
echo "$$" > "$PIDFILE"
# The exit line is written from a trap so it is the last line however the script leaves; kill -9
# leaves none, and that absence is the signal. Only remove a pid file that is still ours.
finish() {
  local rc=$?
  say "craft-all exit rc=$rc failed=$FAILED  $(ts)"
  [ "$(cat "$PIDFILE" 2>/dev/null)" = "$$" ] && rm -f "$PIDFILE"
}
trap finish EXIT
say "craft-all $(ts)  root=$ROOT arch=$ARCH pull=$PULL package=$PACKAGE deploy=$([ "$DO_DEPLOY" = 1 ] && echo "$DEPLOY_DEST" || echo off)"

# clone any manifest repos not yet present
clone_plan | while IFS=$'\t' read -r name remote; do
  say "cloning $name <- $remote"
  git -C "$ROOT" clone -q "$remote" "$name" >>"$ROOT/$name-pull.log" 2>&1 || say "  CLONE-FAILED $name (see $name-pull.log)"
done

# discover apps
apps=()
for d in "$ROOT"/*/; do
  [ -f "${d}packaging/macos/package.sh" ] || continue
  name="$(basename "$d")"
  if [ -n "$ONLY" ]; then case " $ONLY " in *" $name "*) ;; *) continue ;; esac; fi
  apps+=("$name")
done

say "apps: ${apps[*]:-<none found>}"
say ""

rows=()
for app in "${apps[@]}"; do
  dir="$ROOT/$app"
  cd "$dir" || continue
  br="$(git rev-parse --abbrev-ref HEAD 2>/dev/null)"
  before="$(git rev-parse HEAD 2>/dev/null)"
  pullnote="skipped"
  if [ "$PULL" = 1 ]; then
    git fetch -q origin 2>>"$ROOT/$app-pull.log"
    if git pull -q --ff-only >>"$ROOT/$app-pull.log" 2>&1; then pullnote="ok"; else pullnote="PULL-FAILED"; fi
  fi
  after="$(git rev-parse HEAD 2>/dev/null)"
  if [ "$before" = "$after" ]; then
    drift="no change"
  else
    n="$(git rev-list --count "$before..$after" 2>/dev/null)"
    ss="$(git diff --shortstat "$before..$after" 2>/dev/null | sed 's/^ *//')"
    drift="$n commit(s); $ss"
  fi
  ver="$(workspace_version "$dir")"

  rc="-"; dmg="not-built"; dep="-"; fnote="off"
  if [ "$PACKAGE" = 1 ]; then
    # Provision craft-fonts to the app's pinned revision and build with CRAFT_FONTS_DIR
    # set (plus CRAFT_FONTS_REQUIRED where CI enforces it), matching the official release.
    fdir="${CRAFT_FONTS_DIR:-$ROOT/craft-fonts}"
    fref="$(fonts_ref "$dir")"; freq=0
    if [ -n "$fref" ]; then
      freq="$(fonts_required "$dir")"
      fnote="$(provision_fonts "$fdir" "$fref")$([ "$freq" = 1 ] && echo ' [required]')"
      say "----- $app fonts: $fnote  $(ts) -----"
    else
      fnote="no craft-fonts"
    fi
    say "===== $app v$ver : package.sh --arch $ARCH  $(ts) ====="
    ( cd "$dir"
      if [ -n "$fref" ]; then
        export CRAFT_FONTS_DIR="$fdir"
        [ "$freq" = 1 ] && export CRAFT_FONTS_REQUIRED=1
      fi
      bash packaging/macos/package.sh --arch "$ARCH"
    ) >"$ROOT/$app-package.log" 2>&1
    rc=$?
    d="$(ls -t "$dir"/dist/release/*-"$ARCH".dmg 2>/dev/null | head -1)"
    [ -n "$d" ] && dmg="$(basename "$d")" || dmg="(none)"
    say "----- $app rc=$rc  dmg=$dmg  $(ts) -----"
    if [ "$DO_DEPLOY" = 1 ]; then
      if [ "$rc" = 0 ] && [ -n "$d" ]; then
        cli="$(ls -t "$dir"/dist/release/*-cli-*-"$ARCH".zip 2>/dev/null | head -1)"
        # openrsync-safe flags (macOS default rsync rejects --chmod): -rtz, no perm/owner preserve.
        if rsync -rtz "$d" ${cli:+"$cli"} "$DEPLOY_DEST/" >"$ROOT/$app-deploy.log" 2>&1; then
          dep="deployed"
        else
          dep="DEPLOY-FAILED"
        fi
        say "----- $app deploy=$dep -> $DEPLOY_DEST  $(ts) -----"
      else
        dep="skipped(rc=$rc)"
      fi
    fi
  fi
  case "$rc" in 0|-) ;; *) FAILED=$((FAILED + 1)) ;; esac
  rows+=("$app|$br|${before:0:9}|${after:0:9}|$pullnote|$ver|$rc|$dmg|$drift|$dep|$fnote")
done

say ""
say "================ SUMMARY ================"
for r in "${rows[@]}"; do
  IFS='|' read -r app br before after pullnote ver rc dmg drift dep fnote <<<"$r"
  say "$app ($br)  $before -> $after  pull=$pullnote  v$ver  rc=$rc  deploy=$dep"
  say "    drift: $drift"
  say "    dmg:   $dmg"
  say "    fonts: $fnote"
done
say "craft-all done $(ts)"
