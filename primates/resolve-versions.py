#!/usr/bin/env python3
"""resolve-versions.py -- resolve the latest stable upstream versions a cuda-* primate builds, at build time.

The GPU primates do not hard-pin their upstream versions (PO decision 2026-11-21): each build resolves the latest
stable upstream release, and the image records exactly what it got in OCI labels. CUDA_VERSION / UBUNTU_VERSION stay
pinned in the dockerfiles (the GB10 hosts' R580 driver; primates/CLAUDE.md "CUDA version standard") -- they are read
from there and recorded, never resolved.

Usage:  resolve-versions.py <cuda-vllm|cuda-llama-cpp|cuda-comfy>

stdout: one docker argument per line, ready for word-splitting into `docker buildx build` (values are checked
        against a narrow charset, so nothing needs quoting):
            --build-arg VLLM_VERSION=v0.34.0
            --label org.opencontainers.image.version=v0.34.0
            --label io.codemonkeys.vllm.version=v0.34.0
            ...
stderr: what was resolved, and from where; every override that was honoured.
exit:   0 resolved; 1 anything else (network, rate limit, unparsable, a refused pin, no matching wheel) -- and then
        NOTHING is printed on stdout. There is no fallback to a stale default.

What each image resolves:
  cuda-vllm       VLLM_VERSION = GitHub releases/latest of vllm-project/vllm (never a prerelease or a draft);
                  TORCH_VERSION / TORCHVISION_VERSION / TORCHAUDIO_VERSION = that tag's requirements/cuda.txt, which
                  must pin each with an exact `==` (anything else is refused), and the cu130 index must publish each
                  for BOTH linux x86_64 and aarch64 at the image's python. flashinfer-python is installed by
                  cuda.txt itself (no build arg), so it is only recorded as a label, when cuda.txt pins it exactly.
  cuda-llama-cpp  LLAMA_CPP_VERSION = releases/latest of ggml-org/llama.cpp.
  cuda-comfy      COMFYUI_VERSION = releases/latest of Comfy-Org/ComfyUI (comfyanonymous/ComfyUI redirects there);
                  PYTORCH_VERSION = the newest stable torch on the cu130 index with wheels for both arches;
                  TORCHVISION_VERSION = the torchvision that matches it -- see choose_torchvision() for the rule.
                  The image installs no torchaudio: ComfyUI dropped it from requirements.txt (v0.46.0) and imports
                  it nowhere; if a resolved ComfyUI lists it again, this refuses (the dockerfile must change first).

Overrides: a build arg already set (non-empty) in the environment wins -- `VLLM_VERSION=v0.33.1 make cuda-vllm.build`
pins one build -- and is reported on stderr. Values derived from an overridden one follow it (TORCH_VERSION comes
from the overridden vLLM tag's cuda.txt). An override applies to every image whose dockerfile uses that ARG name
(TORCHVISION_VERSION is used by two), so pin one build at a time.

Seams (tests): RESOLVE_GITHUB_API (default https://api.github.com), RESOLVE_GITHUB_RAW (default
https://raw.githubusercontent.com), RESOLVE_TORCH_INDEX (default https://download.pytorch.org/whl/cu130). A
GITHUB_TOKEN / GH_TOKEN, when set, is sent to the GitHub API (60 requests/hour unauthenticated).

Standard library only: python3 is on every build host.
"""
from __future__ import annotations

import html.parser
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
TIMEOUT = 30
# cuda-base and the vLLM build stage are Ubuntu 24.04, whose python3 is 3.12: wheels must be cp312.
# tests/test_resolve_versions.py asserts UBUNTU_VERSION=24.04 in the dockerfiles, so this cannot drift silently.
PY_TAG = "cp312"
ARCHES = ("x86_64", "aarch64")
REPOS = {"vllm": "vllm-project/vllm", "llama.cpp": "ggml-org/llama.cpp", "comfyui": "Comfy-Org/ComfyUI"}
SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,127}$")


class Refuse(Exception):
    """Anything that must stop the build."""


def note(msg: str) -> None:
    print(f"resolve-versions: {msg}", file=sys.stderr)


def base(var: str, default: str) -> str:
    return (os.environ.get(var) or default).rstrip("/")


def fetch(url: str, *, github_api: bool = False) -> bytes:
    headers = {"User-Agent": "code-monkeys-resolve-versions"}
    if github_api:
        headers["Accept"] = "application/vnd.github+json"
        tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code in (403, 429) and github_api:
            raise Refuse(f"{url}: HTTP {e.code} (GitHub rate limit? set GITHUB_TOKEN, or pin with an override)")
        raise Refuse(f"{url}: HTTP {e.code}")
    except (urllib.error.URLError, OSError) as e:
        raise Refuse(f"{url}: {getattr(e, 'reason', e)}")


# --- versions -------------------------------------------------------------------------------------------------------

_REL = re.compile(r"^(\d+(?:\.\d+)*)((?:a|b|rc|\.?dev|\.?post)\d*)?(?:\+([A-Za-z0-9.]+))?$")


def parse_version(v: str) -> tuple[tuple[int, ...], str, str]:
    """'2.14.1+cu130' -> ((2, 14, 1), '', 'cu130'). The middle is any pre/dev/post suffix ('' for a final release)."""
    m = _REL.match(v)
    if not m:
        raise Refuse(f"unparsable version {v!r}")
    return tuple(int(x) for x in m.group(1).split(".")), m.group(2) or "", m.group(3) or ""


def release(v: str) -> tuple[int, ...]:
    return parse_version(v)[0]


def is_stable(v: str) -> bool:
    return parse_version(v)[1] == ""


def _pad(a: tuple[int, ...], n: int) -> tuple[int, ...]:
    return a + (0,) * (n - len(a))


def satisfies(version: str, spec: str) -> bool:
    """A small PEP 440 subset, enough for wheel metadata pins: ==, ===, !=, >=, <=, >, <, ~=, and ==X.* wildcards.
    Local labels (+cu130) are ignored on the candidate, as pip does for a public specifier."""
    v = release(version)
    for clause in filter(None, (c.strip() for c in spec.split(","))):
        m = re.match(r"^(===|==|!=|>=|<=|~=|>|<)\s*([0-9][0-9A-Za-z.*+]*)$", clause)
        if not m:
            raise Refuse(f"unsupported version specifier {clause!r}")
        op, want = m.groups()
        if want.endswith(".*"):
            prefix = tuple(int(x) for x in want[:-2].split("."))
            hit = v[: len(prefix)] == prefix
            if (op == "==" and not hit) or (op == "!=" and hit):
                return False
            if op not in ("==", "!="):
                raise Refuse(f"unsupported version specifier {clause!r}")
            continue
        w = release(want.split("+")[0])
        n = max(len(v), len(w))
        a, b = _pad(v, n), _pad(w, n)
        ok = {"==": a == b, "===": a == b, "!=": a != b, ">=": a >= b, "<=": a <= b, ">": a > b, "<": a < b}.get(op)
        if op == "~=":
            if len(w) < 2:
                raise Refuse(f"invalid specifier {clause!r}")
            ok = a >= b and v[: len(w) - 1] == w[:-1]
        if not ok:
            return False
    return True


# --- GitHub ---------------------------------------------------------------------------------------------------------

def latest_release(repo: str) -> str:
    """releases/latest is GitHub's newest non-draft, non-prerelease release; both flags are checked anyway."""
    url = f"{base('RESOLVE_GITHUB_API', 'https://api.github.com')}/repos/{repo}/releases/latest"
    try:
        d = json.loads(fetch(url, github_api=True))
    except ValueError:
        raise Refuse(f"{url}: not JSON")
    tag = d.get("tag_name") if isinstance(d, dict) else None
    if not tag or not isinstance(tag, str):
        raise Refuse(f"{url}: no tag_name in the response")
    if d.get("prerelease") or d.get("draft"):
        raise Refuse(f"{url}: latest release {tag} is a prerelease/draft -- refusing it")
    return tag


def raw_file(repo: str, ref: str, path: str) -> str:
    url = f"{base('RESOLVE_GITHUB_RAW', 'https://raw.githubusercontent.com')}/{repo}/{ref}/{path}"
    try:
        return fetch(url).decode()
    except UnicodeDecodeError:
        raise Refuse(f"{url}: not text")


def requirement_specs(text: str) -> dict[str, str]:
    """{normalized name: specifier} for a requirements file; options, -r includes and markers are skipped/stripped."""
    out = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        line = line.split(";", 1)[0].strip()
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*(.*)$", line)
        if not m:
            raise Refuse(f"unparsable requirement line {line!r}")
        out[re.sub(r"[-_.]+", "-", m.group(1)).lower()] = m.group(3).replace(" ", "")
    return out


def exact_pin(reqs: dict[str, str], name: str, where: str) -> str:
    spec = reqs.get(name)
    if spec is None:
        raise Refuse(f"{where} does not list {name}")
    m = re.match(r"^===?([0-9][0-9A-Za-z.+]*)$", spec)
    if not m:
        raise Refuse(f"{where} pins {name}{spec!r}, not an exact == pin -- refusing to guess a version")
    return m.group(1)


# --- the PyTorch wheel index ----------------------------------------------------------------------------------------

class _Links(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[tuple[str, str, bool]] = []
        self._href, self._meta, self._text = None, False, ""

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            a = dict(attrs)
            self._href, self._text = a.get("href"), ""
            self._meta = "data-core-metadata" in a or "data-dist-info-metadata" in a

    def handle_data(self, data):
        if self._href is not None:
            self._text += data

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._text.strip(), self._href, self._meta))
            self._href = None


class Wheel:
    def __init__(self, filename: str, url: str, has_meta: bool):
        self.filename, self.url, self.has_meta = filename, url, has_meta
        parts = filename[:-4].split("-")
        self.version = urllib.parse.unquote(parts[1])
        self.python, self.platform = parts[-3], parts[-1]


def index_wheels(project: str) -> list[Wheel]:
    idx = base("RESOLVE_TORCH_INDEX", "https://download.pytorch.org/whl/cu130")
    page = f"{idx}/{project}/"
    p = _Links()
    try:
        p.feed(fetch(page).decode())
    except UnicodeDecodeError:
        raise Refuse(f"{page}: not text")
    wheels = []
    for text, href, meta in p.links:
        name = urllib.parse.unquote(text or href.rsplit("/", 1)[-1].split("#", 1)[0])
        if name.endswith(".whl") and len(name[:-4].split("-")) >= 5:
            wheels.append(Wheel(name, urllib.parse.urljoin(page, href.split("#", 1)[0]), meta))
    if not wheels:
        raise Refuse(f"{page}: no wheels listed (unparsable index page?)")
    return wheels


def index_local_tag() -> str:
    return base("RESOLVE_TORCH_INDEX", "https://download.pytorch.org/whl/cu130").rsplit("/", 1)[-1]


def both_arch_versions(wheels: list[Wheel]) -> dict[str, dict[str, Wheel]]:
    """{public version: {arch: wheel}} for STABLE CUDA builds (local tag == the index's, e.g. +cu130) at PY_TAG on
    linux, keeping only versions present for every arch in ARCHES."""
    tag = index_local_tag()
    by: dict[str, dict[str, Wheel]] = {}
    for w in wheels:
        try:
            rel, pre, local = parse_version(w.version)
        except Refuse:
            continue
        if pre or local != tag or w.python != PY_TAG or "linux" not in w.platform:
            continue
        arch = next((a for a in ARCHES if w.platform.endswith(a)), None)
        if arch:
            by.setdefault(w.version.split("+")[0], {})[arch] = w
    return {v: a for v, a in by.items() if all(x in a for x in ARCHES)}


def newest(versions) -> str | None:
    return max(versions, key=release, default=None)


def torch_requirement(w: Wheel) -> str | None:
    """The `Requires-Dist: torch ...` specifier from the wheel's PEP 658 metadata; None when it declares none."""
    if not w.has_meta:
        raise Refuse(f"{w.filename}: the index publishes no metadata for it -- cannot check its torch pairing")
    text = fetch(w.url + ".metadata").decode(errors="replace")
    if not re.search(r"^Name:", text, re.M):
        raise Refuse(f"{w.url}.metadata: not wheel metadata")
    for line in text.splitlines():
        m = re.match(r"^Requires-Dist:\s*torch\s*(?:\(([^)]*)\)|([^;]*))\s*(;.*)?$", line, re.I)
        if m and not (m.group(3) or "").strip(" ;").startswith("extra"):
            return (m.group(1) or m.group(2) or "").replace(" ", "")
    return None


def require_on_index(project: str, version: str) -> None:
    if version not in both_arch_versions(index_wheels(project)):
        raise Refuse(f"{project}=={version}: the {index_local_tag()} index has no {PY_TAG} wheel for both "
                     f"{' and '.join(ARCHES)} -- refusing")


def choose_torchvision(torch: str) -> str:
    """torchvision for a given torch, from the index -- two rules, both must hold:
      1. the series: torchvision 0.(m+15) pairs with torch 2.m. This is pytorch/vision's published compatibility
         table (torch 2.14 <-> torchvision 0.29, 2.11 <-> 0.26, ...), unchanged since torch 2.0 <-> 0.15. Without
         it, a torchvision whose metadata says only `torch>=2.14.0` would be paired with a later torch it was not
         built against.
      2. the wheel's own metadata (PEP 658, served by the index) must accept that torch -- torchvision 0.29.0
         says torch==2.14.0, so it is NOT taken for torch 2.14.1; 0.29.1 (torch>=2.14.0) is.
    Of the both-arch candidates that pass, the newest wins. None pass = refuse."""
    t = release(torch)
    if len(t) < 2 or t[0] != 2:
        raise Refuse(f"torch {torch}: the torchvision series rule only covers torch 2.x -- refusing to guess")
    series = (0, t[1] + 15)
    cands = {v: a for v, a in both_arch_versions(index_wheels("torchvision")).items() if release(v)[:2] == series}
    for v in sorted(cands, key=release, reverse=True):
        specs = {torch_requirement(w) for w in cands[v].values()}
        if all(s and satisfies(torch, s) for s in specs):
            return v
        note(f"torchvision {v} declares torch {sorted(s or 'nothing' for s in specs)} -- not for torch {torch}")
    raise Refuse(f"no torchvision 0.{series[1]}.x on the {index_local_tag()} index accepts torch {torch} on both "
                 f"arches -- refusing to guess")


# --- dockerfile facts -----------------------------------------------------------------------------------------------

def dockerfile_arg(dockerfile: str, name: str) -> str:
    m = re.search(rf"^ARG {name}=(\S+)\s*$", (HERE / dockerfile).read_text(), re.M)
    if not m:
        raise Refuse(f"{dockerfile} has no pinned ARG {name}")
    return m.group(1)


# --- per image ------------------------------------------------------------------------------------------------------

class Plan:
    def __init__(self):
        self.args: dict[str, str] = {}
        self.labels: dict[str, str] = {}

    def arg(self, name: str, resolve, label: str | None = None) -> str:
        """Use an override from the environment, else resolve(). Records the build arg and its component label."""
        v = os.environ.get(name, "")
        if v:
            note(f"{name}={v} from the environment (override -- not resolved)")
        else:
            v = resolve()
            note(f"{name}={v}")
        self.args[name] = v
        if label:
            self.labels[f"io.codemonkeys.{label}.version"] = v
        return v


def plan_vllm() -> Plan:
    p = Plan()
    repo = REPOS["vllm"]
    tag = p.arg("VLLM_VERSION", lambda: latest_release(repo), "vllm")
    reqs: dict[str, str] | None = None

    def cuda_txt() -> dict[str, str]:
        nonlocal reqs
        if reqs is None:
            reqs = requirement_specs(raw_file(repo, tag, "requirements/cuda.txt"))
        return reqs

    where = f"{repo}@{tag} requirements/cuda.txt"
    for name, pkg in (("TORCH_VERSION", "torch"), ("TORCHVISION_VERSION", "torchvision"),
                      ("TORCHAUDIO_VERSION", "torchaudio")):
        v = p.arg(name, lambda pkg=pkg: exact_pin(cuda_txt(), pkg, where), pkg)
        require_on_index(pkg, v)
        if os.environ.get(name) and reqs is not None and cuda_txt().get(pkg) not in (f"=={v}", f"==={v}"):
            note(f"WARNING: {name}={v} overrides {where} ({pkg}{cuda_txt().get(pkg)}); vLLM's pip step may refuse it")
    fi = cuda_txt().get("flashinfer-python", "")
    if re.match(r"^==[0-9][0-9A-Za-z.+]*$", fi):
        p.labels["io.codemonkeys.flashinfer.version"] = fi[2:]
    else:
        note(f"flashinfer-python is not exactly pinned in {where} ({fi or 'absent'}) -- not recorded")
    p.labels["io.codemonkeys.cuda.version"] = dockerfile_arg("cuda-vllm.dockerfile", "CUDA_VERSION")
    p.labels["org.opencontainers.image.version"] = tag
    return p


def plan_llama_cpp() -> Plan:
    p = Plan()
    tag = p.arg("LLAMA_CPP_VERSION", lambda: latest_release(REPOS["llama.cpp"]), "llama-cpp")
    p.labels["io.codemonkeys.cuda.version"] = dockerfile_arg("cuda-llama-cpp.dockerfile", "CUDA_VERSION")
    p.labels["org.opencontainers.image.version"] = tag
    return p


def plan_comfy() -> Plan:
    p = Plan()
    repo = REPOS["comfyui"]
    tag = p.arg("COMFYUI_VERSION", lambda: latest_release(repo), "comfyui")
    where = f"{repo}@{tag} requirements.txt"
    reqs = requirement_specs(raw_file(repo, tag, "requirements.txt"))
    if "torchaudio" in reqs:
        raise Refuse(f"{where} lists torchaudio again; cuda-comfy.dockerfile installs none -- add it (and its "
                     f"resolution here) before building this ComfyUI")

    def newest_torch() -> str:
        v = newest(both_arch_versions(index_wheels("torch")))
        if not v:
            raise Refuse(f"no stable torch on the {index_local_tag()} index has {PY_TAG} wheels for both arches")
        return v

    torch = p.arg("PYTORCH_VERSION", newest_torch, "torch")
    require_on_index("torch", torch)
    tv = p.arg("TORCHVISION_VERSION", lambda: choose_torchvision(torch), "torchvision")
    require_on_index("torchvision", tv)
    for pkg, v in (("torch", torch), ("torchvision", tv)):
        if pkg not in reqs:
            raise Refuse(f"{where} no longer lists {pkg} -- the dockerfile's install no longer matches it")
        if reqs[pkg] and not satisfies(v, reqs[pkg]):
            raise Refuse(f"{where} wants {pkg}{reqs[pkg]}, which {v} does not satisfy -- refusing")
    base_df = "cuda-base.dockerfile"
    p.labels["io.codemonkeys.cuda.version"] = dockerfile_arg(base_df, "CUDA_VERSION")
    p.labels["org.opencontainers.image.version"] = tag
    return p


PLANS = {"cuda-vllm": plan_vllm, "cuda-llama-cpp": plan_llama_cpp, "cuda-comfy": plan_comfy}


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in PLANS:
        print(f"usage: {Path(argv[0]).name} <{'|'.join(PLANS)}>", file=sys.stderr)
        return 1
    try:
        plan = PLANS[argv[1]]()
        for k, v in {**plan.args, **plan.labels}.items():
            if not SAFE.match(v):
                raise Refuse(f"{k}={v!r}: not a plain version string -- refusing it")
    except Refuse as e:
        note(f"{argv[1]}: REFUSED: {e}")
        note(f"{argv[1]}: nothing resolved; nothing will be built (no fallback to a stale default)")
        return 1
    lines = [f"--build-arg {k}={v}" for k, v in plan.args.items()]
    lines += [f"--label {k}={v}" for k, v in plan.labels.items()]
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
