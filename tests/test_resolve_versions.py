"""The cuda-* primates resolve their upstream versions at build time (PO 2026-11-21): primates/resolve-versions.py
against a local fixture server (its RESOLVE_GITHUB_API / RESOLVE_GITHUB_RAW / RESOLVE_TORCH_INDEX seams), the
Makefile wiring (stub docker), build-push.sh's <version>-<arch> tag and manifest-push.sh's multi-arch :<version>
(stub docker), and the dockerfiles' empty-version guards. Nothing here reaches the network or a real daemon.

    uv run --no-project --with pytest pytest -q tests/test_resolve_versions.py
"""
from __future__ import annotations

import http.server
import importlib.util
import json
import os
import re
import subprocess
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
PRIM = REPO / "primates"
RESOLVER = PRIM / "resolve-versions.py"
REG = "registry.example:8443"
CUDA_TXT = """# Common dependencies
-r common.txt

numba == 0.65.0 # Required for N-gram speculative decoding
torch==2.14.0
torchaudio==2.11.0
# These must be updated alongside torch
torchvision==0.29.0 # Required for phi3v processor
torchcodec >= 0.14
flashinfer-python==0.7.3
tokenspeed-mla==2.0.3; platform_system == "Linux"
humming-kernels[cu13]==0.1.19
"""
COMFY_REQS = "comfyui-frontend-package==1.59.6\ntorch\ntorchsde\ntorchvision\nnumpy>=1.25.0\n"


def release(tag, prerelease=False, draft=False):
    return json.dumps({"tag_name": tag, "prerelease": prerelease, "draft": draft}).encode()


def index_page(project, wheels):
    """wheels: [(version, pytag, arch)] -> a PEP 503 page with PEP 658 metadata flags, like download.pytorch.org."""
    links = []
    for v, py, arch in wheels:
        fn = f"{project}-{v.replace('+', '%2B')}-{py}-{py}-manylinux_2_28_{arch}.whl"
        links.append(f'<a href="/files/{fn}#sha256=00" data-core-metadata="sha256=00">{fn.replace("%2B", "+")}</a><br/>')
    return f"<html><body><h1>Links for {project}</h1>{''.join(links)}</body></html>".encode()


def both(project, *versions, py="cp312"):
    return [(f"{v}+cu130", py, a) for v in versions for a in ("x86_64", "aarch64")]


def meta(name, version, torch_req):
    req = f"Requires-Dist: torch {torch_req}\n" if torch_req else ""
    return f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\nRequires-Dist: numpy\n{req}".encode()


def default_routes():
    r = {
        "/gh/repos/vllm-project/vllm/releases/latest": release("v0.34.0"),
        "/gh/repos/ggml-org/llama.cpp/releases/latest": release("v1.0.0"),
        "/gh/repos/Comfy-Org/ComfyUI/releases/latest": release("v0.46.0"),
        "/raw/vllm-project/vllm/v0.34.0/requirements/cuda.txt": CUDA_TXT.encode(),
        "/raw/Comfy-Org/ComfyUI/v0.46.0/requirements.txt": COMFY_REQS.encode(),
    }
    torch = both("torch", "2.13.0", "2.14.0", "2.14.1") + [("2.15.0+cu130", "cp312", "x86_64"),  # one arch only
                                                          ("2.15.0rc1+cu130", "cp312", "aarch64"),
                                                          ("2.16.0+cu130", "cp313", "x86_64")]
    tv = both("torchvision", "0.28.0", "0.29.0", "0.29.1")
    ta = both("torchaudio", "2.10.0", "2.11.0")
    set_index(r, "torch", torch)
    set_index(r, "torchvision", tv, {"0.28.0": "(==2.13.0)", "0.29.0": "(==2.14.0)", "0.29.1": "(>=2.14.0)"})
    set_index(r, "torchaudio", ta, {"2.10.0": "==2.10.0", "2.11.0": None})
    return r


def set_index(routes, project, wheels, reqs=None):
    routes[f"/idx/cu130/{project}/"] = index_page(project, wheels)    # its last path part is the wheels' local tag
    for v, py, arch in wheels:
        fn = f"{project}-{v.replace('+', '%2B')}-{py}-{py}-manylinux_2_28_{arch}.whl"
        routes[f"/files/{fn}.metadata"] = meta(project, v, (reqs or {}).get(v.split("+")[0]))


@pytest.fixture
def server():
    routes = default_routes()

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path
            body = routes.get(path)
            if isinstance(body, int):
                self.send_response(body); self.end_headers(); return
            if body is None:
                self.send_response(404); self.end_headers(); return
            self.send_response(200); self.end_headers(); self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    yield routes, url
    srv.shutdown()


OVERRIDES = ("VLLM_VERSION", "TORCH_VERSION", "TORCHVISION_VERSION", "TORCHAUDIO_VERSION", "LLAMA_CPP_VERSION",
             "COMFYUI_VERSION", "PYTORCH_VERSION", "GITHUB_TOKEN", "GH_TOKEN")


def renv(url, **extra):
    e = {k: v for k, v in os.environ.items() if k not in OVERRIDES and not k.startswith("RESOLVE_")}
    e.update(RESOLVE_GITHUB_API=f"{url}/gh", RESOLVE_GITHUB_RAW=f"{url}/raw", RESOLVE_TORCH_INDEX=f"{url}/idx/cu130")
    e.update(extra)
    return e


def resolve(image, e):
    r = subprocess.run(["python3", str(RESOLVER), image], capture_output=True, text=True, env=e, timeout=60)
    return r.returncode, r.stdout, r.stderr


def as_dict(out):
    d = {}
    for line in out.splitlines():
        kind, kv = line.split(" ", 1)
        k, v = kv.split("=", 1)
        d[(kind, k)] = v
    return d


# --- the resolver -------------------------------------------------------------------------------------------------

def test_vllm_resolves_the_release_and_its_exact_cuda_txt_pins(server):
    routes, url = server
    rc, out, err = resolve("cuda-vllm", renv(url))
    assert rc == 0, err
    d = as_dict(out)
    assert d[("--build-arg", "VLLM_VERSION")] == "v0.34.0"
    assert d[("--build-arg", "TORCH_VERSION")] == "2.14.0"
    assert d[("--build-arg", "TORCHVISION_VERSION")] == "0.29.0"
    assert d[("--build-arg", "TORCHAUDIO_VERSION")] == "2.11.0"
    assert ("--build-arg", "FLASHINFER_VERSION") not in d, "the dockerfile does not install flashinfer itself"
    assert d[("--label", "io.codemonkeys.flashinfer.version")] == "0.7.3"
    assert d[("--label", "org.opencontainers.image.version")] == "v0.34.0"
    assert d[("--label", "io.codemonkeys.vllm.version")] == "v0.34.0"
    assert d[("--label", "io.codemonkeys.torch.version")] == "2.14.0"
    assert d[("--label", "io.codemonkeys.cuda.version")] == "13.2.1", "read from the dockerfile, never resolved"


def test_vllm_refuses_a_non_exact_torch_pin(server):
    routes, url = server
    routes["/raw/vllm-project/vllm/v0.34.0/requirements/cuda.txt"] = CUDA_TXT.replace("torch==2.14.0",
                                                                                     "torch>=2.14.0").encode()
    rc, out, err = resolve("cuda-vllm", renv(url))
    assert rc == 1 and out == "", out
    assert "not an exact == pin" in err and "nothing will be built" in err


def test_vllm_refuses_a_pin_the_index_lacks_for_one_arch(server):
    routes, url = server
    set_index(routes, "torchaudio", [("2.11.0+cu130", "cp312", "x86_64"), ("2.11.0", "cp312", "aarch64")])
    rc, out, err = resolve("cuda-vllm", renv(url))
    assert rc == 1 and out == "", out
    assert "torchaudio==2.11.0" in err and "both" in err


def test_llama_cpp_takes_releases_latest(server):
    routes, url = server
    rc, out, err = resolve("cuda-llama-cpp", renv(url))
    assert rc == 0, err
    assert as_dict(out) == {("--build-arg", "LLAMA_CPP_VERSION"): "v1.0.0",
                            ("--label", "io.codemonkeys.llama-cpp.version"): "v1.0.0",
                            ("--label", "io.codemonkeys.cuda.version"): "13.2.1",
                            ("--label", "org.opencontainers.image.version"): "v1.0.0"}


@pytest.mark.parametrize("flag", ["prerelease", "draft"])
def test_a_prerelease_or_draft_latest_is_refused(server, flag):
    """releases/latest never names a prerelease; if it ever did, the build stops rather than ship one."""
    routes, url = server
    routes["/gh/repos/ggml-org/llama.cpp/releases/latest"] = release("v1.1.0-rc1", **{flag: True})
    rc, out, err = resolve("cuda-llama-cpp", renv(url))
    assert rc == 1 and out == "" and "prerelease/draft" in err


def test_comfy_takes_the_newest_torch_with_both_arches_and_the_torchvision_that_accepts_it(server):
    """torch 2.15.0 is x86_64-only, 2.15.0rc1 is a prerelease, 2.16.0 is cp313: all skipped -> 2.14.1.
    torchvision 0.29.0 pins torch==2.14.0, so it is NOT paired with 2.14.1; 0.29.1 (>=2.14.0) is."""
    routes, url = server
    rc, out, err = resolve("cuda-comfy", renv(url))
    assert rc == 0, err
    d = as_dict(out)
    assert d[("--build-arg", "COMFYUI_VERSION")] == "v0.46.0"
    assert d[("--build-arg", "PYTORCH_VERSION")] == "2.14.1"
    assert d[("--build-arg", "TORCHVISION_VERSION")] == "0.29.1"
    assert ("--build-arg", "TORCHAUDIO_VERSION") not in d


def test_comfy_refuses_a_torchvision_whose_metadata_rejects_the_torch(server):
    """Negative: without 0.29.1, the only 0.29.x is 0.29.0 (torch==2.14.0) -- never paired with torch 2.14.1."""
    routes, url = server
    set_index(routes, "torchvision", both("torchvision", "0.28.0", "0.29.0"),
              {"0.28.0": "(==2.13.0)", "0.29.0": "(==2.14.0)"})
    rc, out, err = resolve("cuda-comfy", renv(url))
    assert rc == 1 and out == "", out
    assert "torchvision 0.29.0 declares torch ['==2.14.0']" in err and "accepts torch 2.14.1" in err


def test_comfy_refuses_when_no_torchvision_series_matches_the_newest_torch(server):
    """torch 2.15.0 on both arches but no torchvision 0.30: 0.29.1's `torch>=2.14.0` would accept it -- the series
    rule refuses instead of pairing a torchvision with a torch it was not built for."""
    routes, url = server
    set_index(routes, "torch", both("torch", "2.14.1", "2.15.0"))
    rc, out, err = resolve("cuda-comfy", renv(url))
    assert rc == 1 and out == "", out
    assert "no torchvision 0.30.x" in err


def test_comfy_refuses_a_comfyui_that_needs_torchaudio_again(server):
    routes, url = server
    routes["/raw/Comfy-Org/ComfyUI/v0.46.0/requirements.txt"] = (COMFY_REQS + "torchaudio\n").encode()
    rc, out, err = resolve("cuda-comfy", renv(url))
    assert rc == 1 and out == "" and "torchaudio" in err


def test_an_override_wins_and_is_reported_and_derived_pins_follow_it(server):
    routes, url = server
    routes["/raw/vllm-project/vllm/v0.33.1/requirements/cuda.txt"] = CUDA_TXT.replace(
        "torch==2.14.0", "torch==2.13.0").replace("torchvision==0.29.0", "torchvision==0.28.0").encode()
    routes["/gh/repos/vllm-project/vllm/releases/latest"] = 500       # proves the override never asks GitHub
    rc, out, err = resolve("cuda-vllm", renv(url, VLLM_VERSION="v0.33.1"))
    assert rc == 0, err
    d = as_dict(out)
    assert d[("--build-arg", "VLLM_VERSION")] == "v0.33.1"
    assert d[("--label", "org.opencontainers.image.version")] == "v0.33.1"
    assert d[("--build-arg", "TORCH_VERSION")] == "2.13.0", "torch follows the overridden tag's cuda.txt"
    assert "VLLM_VERSION=v0.33.1 from the environment (override" in err
    rc, out, err = resolve("cuda-comfy", renv(url, COMFYUI_VERSION="v0.46.0", PYTORCH_VERSION="2.14.0"))
    assert rc == 0, err
    assert as_dict(out)[("--build-arg", "TORCHVISION_VERSION")] == "0.29.1", "0.29.1 accepts 2.14.0 and is newer"


def test_an_override_that_is_not_a_plain_version_is_refused(server):
    routes, url = server
    rc, out, err = resolve("cuda-llama-cpp", renv(url, LLAMA_CPP_VERSION="v1 --label x=y"))
    assert rc == 1 and out == "" and "not a plain version" in err


def test_a_network_failure_fails_with_nothing_on_stdout(server):
    routes, url = server
    rc, out, err = resolve("cuda-llama-cpp", renv("http://127.0.0.1:9"))       # nothing listens on port 9
    assert rc == 1 and out == "", out
    assert "REFUSED" in err and "no fallback" in err


def test_a_github_rate_limit_fails_and_says_so(server):
    routes, url = server
    routes["/gh/repos/ggml-org/llama.cpp/releases/latest"] = 403
    rc, out, err = resolve("cuda-llama-cpp", renv(url))
    assert rc == 1 and out == "" and "rate limit" in err


def test_garbage_from_github_fails(server):
    routes, url = server
    routes["/gh/repos/Comfy-Org/ComfyUI/releases/latest"] = b"<html>not json</html>"
    rc, out, err = resolve("cuda-comfy", renv(url))
    assert rc == 1 and out == "" and "not JSON" in err


def test_an_unknown_image_is_a_usage_error():
    r = subprocess.run(["python3", str(RESOLVER), "minion"], capture_output=True, text=True)
    assert r.returncode == 1 and r.stdout == "" and "usage" in r.stderr


def load_resolver():
    spec = importlib.util.spec_from_file_location("resolve_versions", RESOLVER)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.mark.parametrize("v,spec,ok", [
    ("2.14.1", "==2.14.0", False), ("2.14.0", "==2.14.0", True), ("2.14.1", ">=2.14.0", True),
    ("2.15.0", ">=2.14.0,<2.15", False), ("2.14.1", "==2.14.*", True), ("2.13.9", "~=2.14.0", False),
    ("2.14.5", "~=2.14.0", True), ("2.14", "==2.14.0", True), ("2.14.0", "!=2.14.0", False),
])
def test_specifier_subset(v, spec, ok):
    assert load_resolver().satisfies(v, spec) is ok


def test_requirement_parse_strips_markers_extras_comments_and_includes():
    m = load_resolver()
    r = m.requirement_specs(CUDA_TXT)
    assert r["torch"] == "==2.14.0" and r["numba"] == "==0.65.0" and r["tokenspeed-mla"] == "==2.0.3"
    assert r["humming-kernels"] == "==0.1.19" and r["torchcodec"] == ">=0.14" and "common.txt" not in str(r)


# --- the dockerfiles ----------------------------------------------------------------------------------------------

DOCKERFILES = {"cuda-vllm": ("VLLM_VERSION", "TORCH_VERSION", "TORCHVISION_VERSION", "TORCHAUDIO_VERSION"),
               "cuda-llama-cpp": ("LLAMA_CPP_VERSION",),
               "cuda-comfy": ("COMFYUI_VERSION", "PYTORCH_VERSION", "TORCHVISION_VERSION")}


def runs(dockerfile):
    """Every RUN instruction, with its continuation lines joined as docker joins them."""
    text = (PRIM / f"{dockerfile}.dockerfile").read_text()
    return [m.replace("\\\n", "") for m in re.findall(r"^RUN ((?:.*\\\n)*.*)$", text, re.M)]


@pytest.mark.parametrize("img", DOCKERFILES)
def test_resolved_args_default_empty_and_the_guard_refuses_each_empty_one(img):
    text = (PRIM / f"{img}.dockerfile").read_text()
    for a in DOCKERFILES[img]:
        assert re.search(rf"^ARG {a}=$", text, re.M), f"{img}: ARG {a} must default empty"
    guard = next(r for r in runs(img) if "is empty" in r)
    assert runs(img).index(guard) == 0, "the guard is the first RUN of the build"
    full = {a: "1.0" for a in DOCKERFILES[img]}
    base = {"PATH": os.environ["PATH"]}
    assert subprocess.run(["sh", "-c", guard], env={**base, **full}).returncode == 0
    for a in DOCKERFILES[img]:                                        # negative: each one empty fails, naming it
        r = subprocess.run(["sh", "-c", guard], env={**base, **full, a: ""}, capture_output=True, text=True)
        assert r.returncode != 0 and f"{a} is empty" in r.stderr and f"make {img}.build" in r.stderr


@pytest.mark.parametrize("img,pairs", [
    ("cuda-vllm", {"torch": "TORCH_VERSION", "torchvision": "TORCHVISION_VERSION", "torchaudio": "TORCHAUDIO_VERSION"}),
    ("cuda-comfy", {"torch": "PYTORCH_VERSION", "torchvision": "TORCHVISION_VERSION"}),
])
def test_the_install_check_fails_when_the_venv_differs_from_the_labels(tmp_path, img, pairs):
    check = next(r for r in runs(img) if "label/install mismatch" in r)
    site = tmp_path / "site"
    for pkg in pairs:
        d = site / f"{pkg}-9.9.dist-info"; d.mkdir(parents=True)
        (d / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {pkg}\nVersion: 9.9+cu130\n")
    env = {"PATH": os.environ["PATH"], "PYTHONPATH": str(site), **{v: "9.9" for v in pairs.values()}}
    check_cmd = check.replace("import vllm;", "pass;").replace("import torch;", "pass;")   # no real torch here
    check_cmd = check_cmd.replace('print("vllm", vllm.__version__)', 'print()').replace(
        'print("torch", torch.__version__, "cuda:", torch.version.cuda)', 'print()')
    assert subprocess.run(["sh", "-c", check_cmd], env=env, capture_output=True).returncode == 0
    first = next(iter(pairs.values()))
    r = subprocess.run(["sh", "-c", check_cmd], env={**env, first: "9.8"}, capture_output=True, text=True)
    assert r.returncode != 0 and "label/install mismatch" in r.stderr                 # negative


def test_cuda_and_ubuntu_stay_pinned_and_the_python_tag_matches_ubuntu_2404():
    for df in ("cuda-vllm", "cuda-llama-cpp", "cuda-base"):
        text = (PRIM / f"{df}.dockerfile").read_text()
        assert re.search(r"^ARG CUDA_VERSION=13\.2\.1$", text, re.M), df
        assert re.search(r"^ARG UBUNTU_VERSION=24\.04$", text, re.M), df
    assert load_resolver().PY_TAG == "cp312", "Ubuntu 24.04's python3 is 3.12"


def test_the_dockerfiles_install_from_the_index_the_resolver_checks():
    src = RESOLVER.read_text()
    idx = re.search(r'"RESOLVE_TORCH_INDEX", "([^"]+)"', src).group(1)
    for df in ("cuda-vllm", "cuda-comfy"):
        assert f"ARG TORCH_INDEX={idx}\n" in (PRIM / f"{df}.dockerfile").read_text(), df


def test_llama_cpp_ships_the_conversion_package_its_convert_script_imports():
    assert "cp -r conversion /app/full" in (PRIM / "cuda-llama-cpp.dockerfile").read_text()


# --- the Makefile -------------------------------------------------------------------------------------------------

DOCKER = r'''#!/bin/sh
printf '%s cfg=%s\n' "$*" "${DOCKER_CONFIG:-none}" >> "$STUB/calls"
case "$1 $2" in
  "image inspect")
    eval "last=\${$#}"; f="$STUB/label-$(echo "$last" | tr '/:' '__')"
    [ -e "$f" ] && cat "$f" && exit 0; echo "<no value>"; exit 0 ;;
  "buildx imagetools")
    if [ "$3" = inspect ]; then
      f="$STUB/remote-$(echo "$4" | tr '/:' '__')"; [ -e "$f" ] || exit 1
      [ "$5" = "--format" ] && cat "$f"; exit 0
    fi ;;
esac
case "$1" in login) cat > /dev/null ;; esac
exit 0
'''


@pytest.fixture
def stub(tmp_path):
    b = tmp_path / "bin"; b.mkdir()
    (b / "docker").write_text(DOCKER); (b / "docker").chmod(0o755)
    (b / "nvidia-smi").write_text("#!/bin/sh\nexit 0\n"); (b / "nvidia-smi").chmod(0o755)
    (tmp_path / "shm").mkdir()
    e = {k: v for k, v in os.environ.items()
         if k not in OVERRIDES and not k.startswith(("CODEMONKEYS_", "GD_REGISTRY", "CM_", "RESOLVE_"))}
    e.update(PATH=f"{b}:{os.environ['PATH']}", STUB=str(tmp_path), HOME=str(tmp_path), CM_SHM=str(tmp_path / "shm"))
    return tmp_path, e


def calls(t):
    return (t / "calls").read_text().splitlines() if (t / "calls").exists() else []


def make(target, e, t):
    r = subprocess.run(["make", "-s", "-C", str(PRIM), target, f"RESOLVED={t / 'resolved'}"],
                       capture_output=True, text=True, env=e, timeout=120)
    return r.returncode, r.stdout + r.stderr


@pytest.mark.parametrize("img,arg,ver", [("cuda-llama-cpp", "LLAMA_CPP_VERSION", "v1.0.0"),
                                         ("cuda-comfy", "COMFYUI_VERSION", "v0.46.0"),
                                         ("cuda-vllm", "VLLM_VERSION", "v0.34.0")])
def test_make_passes_the_resolved_args_and_labels_to_the_build(server, stub, img, arg, ver):
    routes, url = server
    t, e = stub
    rc, out = make(f"{img}.build", renv(url, **e), t)
    assert rc == 0, out
    build = [c for c in calls(t) if c.startswith("buildx build") and f"-t {img}:latest" in c]
    assert len(build) == 1, calls(t)
    assert f"--build-arg {arg}={ver}" in build[0]
    assert f"--label org.opencontainers.image.version={ver}" in build[0]
    assert "--label io.codemonkeys.cuda.version=13.2.1" in build[0]


def test_make_builds_nothing_when_resolution_fails(server, stub):
    """Negative: resolution runs before cuda-base.build, so a failure means no docker call at all."""
    routes, url = server
    t, e = stub
    routes["/gh/repos/vllm-project/vllm/releases/latest"] = 403
    rc, out = make("cuda-vllm.build", renv(url, **e), t)
    assert rc != 0 and "version resolution FAILED -- nothing built" in out, out
    assert calls(t) == [], calls(t)


def test_make_refuses_an_empty_resolution_rather_than_build_with_empty_defaults(stub):
    """Negative: a resolver that 'succeeds' with no output must not become a bare build of the image."""
    t, e = stub
    fake = t / "bin" / "fake-resolver"; fake.write_text("#!/bin/sh\nexit 0\n"); fake.chmod(0o755)
    r = subprocess.run(["make", "-s", "-C", str(PRIM), "cuda-comfy.build", f"RESOLVED={t / 'resolved'}",
                        f"PYTHON3={fake}"], capture_output=True, text=True, env=e, timeout=120)
    assert r.returncode != 0 and "cuda-comfy: no resolved versions -- nothing built" in r.stderr, r.stdout + r.stderr
    assert not any("-t cuda-comfy:latest" in c for c in calls(t)), calls(t)


def test_make_override_on_the_command_line_reaches_the_resolver(server, stub):
    routes, url = server
    t, e = stub
    r = subprocess.run(["make", "-s", "-C", str(PRIM), "cuda-llama-cpp.build", f"RESOLVED={t / 'resolved'}",
                        "LLAMA_CPP_VERSION=v0.9.9"], capture_output=True, text=True, env=renv(url, **e), timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert any("--build-arg LLAMA_CPP_VERSION=v0.9.9" in c for c in calls(t))


def test_make_override_reaches_the_resolver(server, stub):
    routes, url = server
    t, e = stub
    rc, out = make("cuda-llama-cpp.build", renv(url, **e, LLAMA_CPP_VERSION="b10679"), t)
    assert rc == 0, out
    assert any("--build-arg LLAMA_CPP_VERSION=b10679" in c for c in calls(t))
    assert "from the environment (override" in out


# --- build-push.sh / manifest-push.sh -----------------------------------------------------------------------------

def arch():
    return {"x86_64": "amd64", "aarch64": "arm64", "arm64": "arm64"}[os.uname().machine]


def push_env(t, e):
    (t / "robot").write_text("pushSECRET\n")
    mk = t / "bin" / "make"
    mk.write_text("#!/bin/sh\necho \"make $*\" >> \"$STUB/calls\"\nexit 0\n"); mk.chmod(0o755)
    return dict(e, CODEMONKEYS_REGISTRY=REG, GD_REGISTRY_PASSWORD_FILE=str(t / "robot"))


def test_build_push_also_pushes_the_version_tag(stub):
    t, e = stub
    (t / "label-cuda-comfy_latest").write_text("v0.46.0\n")
    r = subprocess.run(["bash", str(PRIM / "build-push.sh"), "cuda-comfy", "minion"], capture_output=True, text=True,
                       env=push_env(t, e), timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    c = calls(t); a = arch()
    assert any(x.startswith(f"tag cuda-comfy:latest {REG}/codemonkeys/cuda-comfy:v0.46.0-{a}") for x in c), c
    vpush = [x for x in c if x.startswith(f"push {REG}/codemonkeys/cuda-comfy:v0.46.0-{a}")]
    assert vpush and "cfg=none" not in vpush[0], "pushed with the throwaway login"
    assert any(x.startswith(f"push {REG}/codemonkeys/cuda-comfy:latest-{a}") for x in c)
    assert not any(":v" in x and "minion" in x for x in c), "an unversioned image gets no version tag"


def test_build_push_refuses_a_label_that_is_not_a_tag(stub):
    t, e = stub
    (t / "label-cuda-comfy_latest").write_text("v0.46.0 bad\n")
    r = subprocess.run(["bash", str(PRIM / "build-push.sh"), "cuda-comfy"], capture_output=True, text=True,
                       env=push_env(t, e), timeout=60)
    assert r.returncode == 1 and "not a valid tag" in r.stdout
    assert not any("v0.46.0" in x and x.startswith("push") for x in calls(t))


def image_json(version, listed=True):
    cfg = {"architecture": "x", "config": {"Labels": {"org.opencontainers.image.version": version} if version else {}}}
    return json.dumps({"linux/x": cfg, "unknown/unknown": {"config": {}}} if listed else cfg)


def remote(t, ref, body="{}"):
    (t / ("remote-" + ref.replace("/", "_").replace(":", "_"))).write_text(body)


def run_manifest(t, e, *names):
    r = subprocess.run(["bash", str(PRIM / "manifest-push.sh"), *names], capture_output=True, text=True,
                       env=push_env(t, e), timeout=60)
    return r.returncode, r.stdout + r.stderr


def test_manifest_push_assembles_the_version_when_both_arches_agree(stub):
    t, e = stub
    repo = f"{REG}/codemonkeys/cuda-vllm"
    remote(t, f"{repo}:latest-amd64", image_json("v0.34.0"))
    remote(t, f"{repo}:latest-arm64", image_json("v0.34.0", listed=False))
    remote(t, f"{repo}:v0.34.0-amd64"); remote(t, f"{repo}:v0.34.0-arm64")
    rc, out = run_manifest(t, e, "cuda-vllm")
    assert rc == 0, out
    creates = [x for x in calls(t) if x.startswith("buildx imagetools create")]
    assert any(f"-t {repo}:latest {repo}:latest-amd64 {repo}:latest-arm64" in x for x in creates), creates
    assert any(f"-t {repo}:v0.34.0 {repo}:v0.34.0-amd64 {repo}:v0.34.0-arm64" in x for x in creates), creates
    assert "manifest cuda-vllm:v0.34.0" in out


def test_manifest_push_makes_only_latest_when_the_arches_disagree(stub):
    """Negative: amd64 built v0.34.0, arm64 built v0.33.1 -> say so, no :<version>."""
    t, e = stub
    repo = f"{REG}/codemonkeys/cuda-vllm"
    remote(t, f"{repo}:latest-amd64", image_json("v0.34.0"))
    remote(t, f"{repo}:latest-arm64", image_json("v0.33.1"))
    remote(t, f"{repo}:v0.34.0-amd64"); remote(t, f"{repo}:v0.33.1-arm64")
    rc, out = run_manifest(t, e, "cuda-vllm")
    assert rc == 0, out
    creates = [x for x in calls(t) if x.startswith("buildx imagetools create")]
    assert len(creates) == 1 and f"-t {repo}:latest " in creates[0], creates
    assert "arches disagree (amd64=v0.34.0, arm64=v0.33.1)" in out


def test_manifest_push_makes_no_version_from_one_arch_or_an_unversioned_image(stub):
    t, e = stub
    repo = f"{REG}/codemonkeys/cuda-comfy"
    remote(t, f"{repo}:latest-amd64", image_json("v0.46.0"))
    remote(t, f"{REG}/codemonkeys/minion:latest-amd64", image_json(None))
    remote(t, f"{REG}/codemonkeys/minion:latest-arm64", image_json(None))
    rc, out = run_manifest(t, e, "cuda-comfy", "minion")
    assert rc == 0, out
    creates = [x for x in calls(t) if x.startswith("buildx imagetools create")]
    assert [x.split()[4] for x in creates] == [f"{repo}:latest", f"{REG}/codemonkeys/minion:latest"], creates
    assert "only amd64 carries a version (v0.46.0)" in out


def test_manifest_push_fails_when_a_version_tag_is_missing(stub):
    t, e = stub
    repo = f"{REG}/codemonkeys/cuda-vllm"
    remote(t, f"{repo}:latest-amd64", image_json("v0.34.0"))
    remote(t, f"{repo}:latest-arm64", image_json("v0.34.0"))
    remote(t, f"{repo}:v0.34.0-amd64")
    rc, out = run_manifest(t, e, "cuda-vllm")
    assert rc == 1 and f"{repo}:v0.34.0-arm64 is missing" in out
    assert not any(f"-t {repo}:v0.34.0" in x for x in calls(t))
