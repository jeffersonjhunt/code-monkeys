"""Tests for sdlc's forge.py, against a fake Gitea on localhost."""
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FORGE = str(ROOT / "sdlc" / "scripts" / "forge.py")
TOKEN = "s3cret-token-value"


class FakeGitea:
    """Just enough of Gitea's API: issues, labels, milestones, an org board, pull requests."""

    def __init__(self):
        self.calls = []
        self.issues = {7: {"id": 107, "number": 7, "title": "old", "state": "open", "labels": [],
                           "assignees": [], "milestone": None, "html_url": "u/7"}}
        self.on_board = {107}
        self.cards = {}
        self.pulls = {
            3: {"number": 3, "title": "t", "state": "closed", "merged": True, "merge_commit_sha": "abc123",
                "mergeable": True, "head": {"ref": "feat/7-x", "sha": "def456"}, "html_url": "u/p3"},
            4: {"number": 4, "title": "t", "state": "open", "merged": False, "merge_commit_sha": "zzz",
                "mergeable": True, "head": {"ref": "feat/8-y", "sha": "999"}, "html_url": "u/p4"},
        }
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj=None):
                data = b"" if obj is None else json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _do(self, method):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if n else None
                fake.calls.append((method, self.path, body, self.headers.get("Authorization")))
                if self.headers.get("Authorization") != "token " + TOKEN:
                    return self._send(401, {"message": "token is required"})
                code, obj = fake.route(method, self.path.split("?")[0], body)
                self._send(code, obj)

            def do_GET(self):
                self._do("GET")

            def do_POST(self):
                self._do("POST")

            def do_PATCH(self):
                self._do("PATCH")

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def route(self, method, path, body):
        p = path.removeprefix("/api/v1")
        R = "/repos/acme/widget"
        B = "/orgs/acme/projects/1"
        if method == "GET" and p == R + "/labels":
            return 200, [{"id": 11, "name": "kind/bug"}, {"id": 12, "name": "area/web"}]
        if method == "GET" and p == R + "/milestones":
            return 200, [{"id": 21, "title": "Widget 2.0"}]
        if method == "POST" and p == R + "/issues":
            num = max(self.issues) + 1
            i = {"id": 100 + num, "number": num, "title": body["title"], "state": "open",
                 "labels": [{"name": {11: "kind/bug", 12: "area/web"}[x]} for x in body.get("labels", [])],
                 "assignees": [{"login": a} for a in body.get("assignees", [])],
                 "milestone": {"title": "Widget 2.0"} if body.get("milestone") == 21 else None, "html_url": f"u/{num}"}
            self.issues[num] = i
            return 201, i
        if p.startswith(R + "/issues/") and p.count("/") == 5:
            num = int(p.rsplit("/", 1)[1])
            if num not in self.issues:
                return 404, {"message": "not found"}
            if method == "PATCH":
                self.issues[num]["state"] = body["state"]
            return 200, self.issues[num]
        if method == "POST" and p.startswith(R + "/issues/") and p.endswith("/comments"):
            return 201, {"id": 501, "html_url": "u/c501"}
        if method == "GET" and p == B + "/columns":
            return 200, [{"id": 31, "title": "Next"}, {"id": 32, "title": "In progress"}, {"id": 33, "title": "Done"}]
        if method == "POST" and p.startswith(B + "/issues/") and p.endswith("/move"):
            iid = int(p.split("/")[-2])
            if iid not in self.on_board:
                return 404, {"message": "issue not in project"}
            self.cards[iid] = body["column_id"]
            return 200, None
        if method == "POST" and p.startswith(B + "/columns/"):
            col, iid = int(p.split("/")[-3]), int(p.split("/")[-1])
            self.on_board.add(iid)
            self.cards[iid] = col
            return 201, None
        if method == "POST" and p == R + "/pulls":
            return 201, {"number": 9, "title": body["title"], "state": "open", "merged": False, "mergeable": True,
                         "head": {"ref": body["head"], "sha": "aaa"}, "html_url": "u/p9"}
        if method == "GET" and p.startswith(R + "/pulls/"):
            return 200, self.pulls[int(p.rsplit("/", 1)[1])]
        return 404, {"message": "no route " + p}

    def close(self):
        self.server.shutdown()


def forge(fake, *args, env_extra=None, token=TOKEN, cwd=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("FORGE_")}
    env.update({"FORGE_URL": fake.url if fake else "http://127.0.0.1:9", "FORGE_OWNER": "acme",
                "FORGE_PROJECT": "1"})
    if token is not None:
        env["FORGE_TOKEN"] = token
    env.update(env_extra or {})
    with tempfile.TemporaryDirectory() as d:
        p = subprocess.run([sys.executable, FORGE, "--tracker", "gitea", *args], capture_output=True, text=True,
                           env=env, cwd=cwd or d)
    return p.returncode, json.loads(p.stdout) if p.stdout.strip() else {}, p.stderr


def test_issue_new_resolves_names_to_ids_and_puts_the_card_on_the_board():
    f = FakeGitea()
    try:
        code, out, _ = forge(f, "issue", "new", "widget", "--title", "Fix it", "--body", "b",
                             "--label", "kind/bug", "--label", "AREA/web", "--assign", "bot",
                             "--milestone", "Widget 2.0", "--column", "In progress")
        assert code == 0, out
        assert out["labels"] == ["kind/bug", "area/web"] and out["milestone"] == "Widget 2.0"
        post = [c for c in f.calls if c[0] == "POST" and c[1] == "/api/v1/repos/acme/widget/issues"][0]
        assert post[2]["labels"] == [11, 12] and post[2]["milestone"] == 21
        # not on the board yet: the move is refused, so the card is added, to the right column
        assert out["card"] == "added" and f.cards[100 + out["number"]] == 32
    finally:
        f.close()


def test_card_moves_an_issue_already_on_the_board():
    f = FakeGitea()
    try:
        code, out, _ = forge(f, "card", "widget", "7", "done")
        assert code == 0 and out["card"] == "moved" and f.cards[107] == 33
    finally:
        f.close()


def test_an_unknown_label_or_column_is_refused_and_names_what_exists():
    f = FakeGitea()
    try:
        code, out, _ = forge(f, "issue", "new", "widget", "--title", "x", "--label", "kind/nope")
        assert code == 1 and "kind/nope" in out["error"]
        assert not [c for c in f.calls if c[0] == "POST"], "nothing is filed when a label is wrong"
        code, out, _ = forge(f, "card", "widget", "7", "Shipped")
        assert code == 1 and "Next, In progress, Done" in out["error"]
    finally:
        f.close()


def test_pr_show_gives_the_merge_commit_only_once_merged():
    f = FakeGitea()
    try:
        _, merged, _ = forge(f, "pr", "show", "widget", "3")
        _, open_, _ = forge(f, "pr", "show", "widget", "4")
        assert merged["merged"] and merged["merge_commit"] == "abc123" and merged["head_sha"] == "def456"
        assert not open_["merged"] and open_["merge_commit"] is None
    finally:
        f.close()


def test_issue_close_and_comment_and_pr_new():
    f = FakeGitea()
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as t:
            t.write("long body\n")
        code, out, _ = forge(f, "issue", "comment", "widget", "7", "--body-file", t.name)
        assert code == 0 and out["comment"] == 501
        assert [c for c in f.calls if c[1].endswith("/comments")][0][2] == {"body": "long body\n"}
        code, out, _ = forge(f, "issue", "close", "widget", "7", "--column", "Done")
        assert code == 0 and out["state"] == "closed" and f.cards[107] == 33
        code, out, _ = forge(f, "pr", "new", "widget", "--head", "feat/7-x", "--title", "t", "--body", "Closes #7")
        assert code == 0 and out["number"] == 9 and out["head"] == "feat/7-x"
        os.unlink(t.name)
    finally:
        f.close()


def test_the_token_is_never_printed():
    f = FakeGitea()
    try:
        code, out, err = forge(f, "issue", "show", "widget", "99")
        assert code == 1 and "404" in out["error"]
        assert TOKEN not in json.dumps(out) + err
        # a wrong token: refused, and neither token appears
        code, out, err = forge(f, "issue", "show", "widget", "7", env_extra={"FORGE_TOKEN": TOKEN + "x"})
        assert code == 1
        assert TOKEN not in json.dumps(out) + err
    finally:
        f.close()


def test_an_echoed_token_is_redacted():
    f = FakeGitea()
    orig = f.route
    f.route = lambda m, p, b: (403, {"message": "bad token " + TOKEN})
    try:
        code, out, err = forge(f, "issue", "show", "widget", "7")
        assert code == 1 and "<token>" in out["error"]
        assert TOKEN not in json.dumps(out) + err
    finally:
        f.route = orig
        f.close()


def test_settings_from_an_env_file_and_token_var():
    f = FakeGitea()
    try:
        with tempfile.NamedTemporaryFile("w", delete=False) as e:
            e.write(f"# private\nexport FORGE_URL={f.url}\nROLE_TOKEN='{TOKEN}'\nFORGE_OWNER=acme\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("FORGE_")}
        p = subprocess.run([sys.executable, FORGE, "--tracker", "gitea", "--env", e.name, "--token-var",
                            "ROLE_TOKEN", "issue", "show", "widget", "7"], capture_output=True, text=True, env=env)
        out = json.loads(p.stdout)
        assert p.returncode == 0 and out["number"] == 7, out
        assert TOKEN not in p.stdout + p.stderr
        os.unlink(e.name)
    finally:
        f.close()


def test_missing_settings_and_unsupported_trackers_exit_2():
    code, out, _ = forge(None, "issue", "show", "widget", "7", token=None)
    assert code == 2 and "FORGE_TOKEN" in out["error"]
    code, out, _ = forge(None, "card", "widget", "7", "Done", env_extra={"FORGE_PROJECT": ""})
    assert code == 2 and "FORGE_PROJECT" in out["error"]
    # no tracker in an sdlc block and none given: nothing to talk to
    with tempfile.TemporaryDirectory() as d:
        p = subprocess.run([sys.executable, FORGE, "pr", "show", "widget", "3"], capture_output=True, text=True,
                           cwd=d)
    assert p.returncode == 2 and "tracker" in json.loads(p.stdout)["error"]


def test_the_tracker_comes_from_the_sdlc_block():
    f = FakeGitea()
    try:
        with tempfile.TemporaryDirectory() as d:
            Path(d, "AGENTS.md").write_text("<!-- sdlc:begin -->\ntracker: gitea\n<!-- sdlc:end -->\n")
            env = {k: v for k, v in os.environ.items() if not k.startswith("FORGE_")}
            env.update({"FORGE_URL": f.url, "FORGE_OWNER": "acme", "FORGE_TOKEN": TOKEN})
            p = subprocess.run([sys.executable, FORGE, "pr", "show", "widget", "3"], capture_output=True,
                               text=True, env=env, cwd=d)
        assert p.returncode == 0 and json.loads(p.stdout)["merge_commit"] == "abc123"
    finally:
        f.close()


def test_a_wrong_column_files_nothing():
    f = FakeGitea()
    try:
        code, out, _ = forge(f, "issue", "new", "widget", "--title", "x", "--column", "Shipped")
        assert code == 1 and "Shipped" in out["error"]
        assert not [c for c in f.calls if c[0] == "POST"]
        code, out, _ = forge(f, "issue", "close", "widget", "7", "--column", "Shipped")
        assert code == 1 and f.issues[7]["state"] == "open"
    finally:
        f.close()
