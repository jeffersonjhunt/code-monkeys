#!/usr/bin/env bash
# manifest-push.sh — assemble multi-arch :latest manifests from the per-arch tags build-push.sh pushed.
#
# Run once, with the build-push robot (as build-push.sh), AFTER build-push.sh has run on both an x86_64 and an aarch64
# host. Combines <name>:latest-amd64 + <name>:latest-arm64 into a multi-arch <name>:latest manifest. When both arches'
# images carry the same org.opencontainers.image.version label (the cuda-* images), it also assembles <name>:<version>
# from <name>:<version>-<arch>; when they differ, it says so and makes only :latest.
# Pass names to limit the set (e.g. single-arch or GPU primates handled separately).
#
# Usage:  ./manifest-push.sh [primate ...]
set -uo pipefail

NS=codemonkeys
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=registry-lib.sh
. "$HERE/registry-lib.sh"
REG="$(cm_registry manifest-push)" || exit 2
case "${ECR_REGISTRY:-}" in *.dkr.ecr.*) echo "manifest-push: REFUSED: ECR_REGISTRY names ECR -- retired" >&2; exit 2 ;; esac
PUSHCFG="$(cm_push_login manifest-push "$REG")" || exit 8
trap 'cm_shred_dir "$PUSHCFG"' EXIT
trap 'exit 130' INT TERM HUP        # -> the EXIT trap: the login is shredded on every path
export DOCKER_CONFIG="$PUSHCFG"      # imagetools inspect + create both talk to the registry, nothing else here

# The default sweep. Deliberately excluded, publish these by name instead:
#   nyckel         — a standalone primate, published explicitly (see primates/CLAUDE.md)
#   cuda-base      — ships :runtime + :devel, has no :latest to assemble
#   cuda-vllm      — an hours-long GPU build, published deliberately: `./manifest-push.sh cuda-vllm`
#                    (the primate-refresh skill names it, with every other image its legs built)
ALL=(codemonkey minion embedded rust miniforge3 lamp huggingface claude opencode aichat kiro spark-bench cuda-comfy cuda-llama-cpp)
if [ "$#" -gt 0 ]; then ALL=("$@"); fi

# version_of REF -> the org.opencontainers.image.version label of REF's image in the registry ('' when none or
# unreadable). imagetools prints .Image as one config for a plain manifest, or a {platform: config} map for a list
# (what `docker push` makes). Entries without the label (an attestation manifest, say) are ignored; a list whose
# labelled entries disagree yields '' (no single version can be claimed for it).
version_of() {
  docker buildx imagetools inspect "$1" --format '{{ json .Image }}' 2>/dev/null | python3 -c '
import json, sys
try:
    d = json.load(sys.stdin)
except ValueError:
    sys.exit(0)
cfgs = [d] if isinstance(d, dict) and "config" in d else (list(d.values()) if isinstance(d, dict) else [])
vs = {((c.get("config") or {}).get("Labels") or {}).get("org.opencontainers.image.version", "") for c in cfgs if isinstance(c, dict)} - {""}
print(vs.pop() if len(vs) == 1 else "")'
}

fail=0
for p in "${ALL[@]}"; do
  repo="$REG/$NS/$p"
  # `docker push` wraps each arch build in a single-entry manifest LIST, which `docker manifest create`
  # refuses to nest. `buildx imagetools create` dereferences the source lists and assembles + pushes a
  # real multi-arch manifest in one step. Only include arches that exist (e.g. spark-bench is amd64-only).
  members=()
  docker buildx imagetools inspect "$repo:latest-amd64" >/dev/null 2>&1 && members+=("$repo:latest-amd64")
  docker buildx imagetools inspect "$repo:latest-arm64" >/dev/null 2>&1 && members+=("$repo:latest-arm64")
  if [ "${#members[@]}" -eq 0 ]; then echo "  skip $p — no arch tags in $REG"; continue; fi
  if docker buildx imagetools create -t "$repo:latest" "${members[@]}"; then
    echo "  manifest $p:latest -> ${members[*]##*:}"
  else
    echo "  !!! manifest FAILED: $p"; fail=1; continue
  fi
  # A versioned image (org.opencontainers.image.version: the cuda-* images, resolved at build time) also gets a
  # multi-arch <name>:<version> -- but only when BOTH arches carry the SAME version: a :<version> that mixed two
  # upstream releases would be a lie. Built from the <version>-<arch> tags build-push.sh pushed beside :latest-<arch>.
  va=$(version_of "$repo:latest-amd64"); vb=$(version_of "$repo:latest-arm64")
  if [ -z "$va$vb" ]; then continue; fi
  if [ "${#members[@]}" -ne 2 ]; then
    echo "  $p: only ${members[0]##*-} carries a version (${va:-$vb}) -- no multi-arch :<version>, only :latest"; continue
  fi
  if [ "$va" != "$vb" ]; then
    echo "  $p: the arches disagree (amd64=${va:-none}, arm64=${vb:-none}) -- no :<version> manifest, only :latest"; continue
  fi
  if ! printf '%s' "$va" | grep -Eq '^[A-Za-z0-9_][A-Za-z0-9_.-]{0,100}$'; then
    echo "  !!! $p: version label '$va' is not a valid tag"; fail=1; continue
  fi
  vmembers=("$repo:$va-amd64" "$repo:$va-arm64")
  for m in "${vmembers[@]}"; do
    docker buildx imagetools inspect "$m" >/dev/null 2>&1 || { echo "  !!! $p: $m is missing (rebuild with this build-push.sh)"; fail=1; continue 2; }
  done
  if docker buildx imagetools create -t "$repo:$va" "${vmembers[@]}"; then
    echo "  manifest $p:$va -> amd64 arm64"
  else
    echo "  !!! manifest FAILED: $p:$va"; fail=1
  fi
done
exit $fail
