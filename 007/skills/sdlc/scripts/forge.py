#!/usr/bin/env python3
"""The forge work of the coordination pattern, in one place: issues, comments, board cards, pull requests.

A coordinator does the same handful of forge calls many times a day: file an issue from a template,
comment on it, move its card, open a pull request, check whether the owner has merged it and by which
commit. Written by hand each time they drift (a label by name where the API wants an id, a card added
twice, a token echoed in an error). This script does them one way.

    forge.py issue new REPO --title T [--body-file F] [--label L]... [--assign U]... [--milestone M] [--column C]
    forge.py issue show REPO N
    forge.py issue comment REPO N (--body T | --body-file F)
    forge.py issue close REPO N [--column C]
    forge.py card REPO N COLUMN                       # Gitea boards only
    forge.py pr new REPO --head B [--base main] --title T (--body T | --body-file F)
    forge.py pr show REPO N                            # merged? by which commit? mergeable?

Settings (never in a repository; see references/coordination.md):
    FORGE_URL      the forge's address, e.g. https://git.example:3000 (Gitea)
    FORGE_TOKEN    the role's API token; or --token-var NAME to read it from another variable
    FORGE_OWNER    the user or organisation that owns the repositories and the board
    FORGE_PROJECT  the board's project id (Gitea)
    FORGE_INSECURE 1 to accept a self-signed certificate
--env FILE loads KEY=VALUE lines from a private file first (values are never printed).
The tracker comes from the project's sdlc block (`tracker:`), or --tracker. GitHub goes through `gh`.

JSON on stdout. Exit 0 = done, 1 = the forge refused or the input was wrong, 2 = not configured or not
supported (a board on GitHub, GitLab).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sdlc_config  # noqa: E402


class ForgeError(Exception):
    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def load_env_file(path: str) -> None:
    """KEY=VALUE lines into the environment; existing variables win. `export ` and quotes allowed."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as e:
        raise ForgeError(f"cannot read --env file: {e.strerror}", 2)
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):]
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def body_of(args: argparse.Namespace) -> str:
    if getattr(args, "body_file", None):
        return Path(args.body_file).read_text(encoding="utf-8")
    return getattr(args, "body", None) or ""


# --- Gitea ----------------------------------------------------------------------------------------


class Gitea:
    def __init__(self, url: str, token: str, owner: str, project: str | None, insecure: bool):
        self.api = url.rstrip("/") + "/api/v1"
        self.token = token
        self.owner = owner
        self.project = project
        self.ctx = ssl._create_unverified_context() if insecure else None  # noqa: S323 — opt-in only

    def call(self, method: str, path: str, body: object | None = None) -> object | None:
        req = urllib.request.Request(
            self.api + path,
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": "token " + self.token, "Content-Type": "application/json",
                     "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=30) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise ForgeError(self._redact(f"{method} {path}: HTTP {e.code} {detail}".strip()))
        except urllib.error.URLError as e:
            raise ForgeError(self._redact(f"{method} {path}: {e.reason}"), 2)
        return json.loads(raw) if raw.strip() else None

    def _redact(self, text: str) -> str:
        return text.replace(self.token, "<token>") if self.token else text

    def repo(self, name: str) -> str:
        owner, _, repo = name.rpartition("/")
        return f"/repos/{urllib.parse.quote(owner or self.owner)}/{urllib.parse.quote(repo)}"

    # board
    def _board(self) -> str:
        if not self.project:
            raise ForgeError("no board: set FORGE_PROJECT (the project's id)", 2)
        return f"/orgs/{urllib.parse.quote(self.owner)}/projects/{self.project}"

    def column_id(self, title: str) -> int:
        cols = self.call("GET", self._board() + "/columns") or []
        for c in cols:
            if c["title"].lower() == title.lower():
                return c["id"]
        raise ForgeError(f"no column {title!r} on the board; it has: {', '.join(c['title'] for c in cols)}")

    def place(self, issue_id: int, col: int) -> str:
        """Move the card to column `col`, adding it to the board if it is not there yet."""
        try:
            self.call("POST", f"{self._board()}/issues/{issue_id}/move", {"column_id": col})
            return "moved"
        except ForgeError as moved:
            try:
                self.call("POST", f"{self._board()}/columns/{col}/issues/{issue_id}")
                return "added"
            except ForgeError as added:
                raise ForgeError(f"could not move ({moved}) or add ({added}) the card")

    # issues
    def _ids(self, repo: str, kind: str, names: list[str]) -> list[int]:
        items = self.call("GET", f"{self.repo(repo)}/{kind}?limit=100") or []
        key = "name" if kind == "labels" else "title"
        by = {i[key].lower(): i["id"] for i in items}
        missing = [n for n in names if n.lower() not in by]
        if missing:
            raise ForgeError(f"no such {kind[:-1]} in {repo}: {', '.join(missing)}")
        return [by[n.lower()] for n in names]

    def issue_new(self, repo, title, body, labels, assignees, milestone, column) -> dict:
        data: dict = {"title": title, "body": body}
        if labels:
            data["labels"] = self._ids(repo, "labels", labels)
        if assignees:
            data["assignees"] = assignees
        if milestone:
            data["milestone"] = self._ids(repo, "milestones", [milestone])[0]
        col = self.column_id(column) if column else None  # checked before anything is filed
        i = self.call("POST", f"{self.repo(repo)}/issues", data)
        out = self._issue(i)
        if col is not None:
            out["card"] = self.place(i["id"], col)
        return out

    def issue_show(self, repo, number) -> dict:
        return self._issue(self.call("GET", f"{self.repo(repo)}/issues/{number}"))

    def issue_comment(self, repo, number, body) -> dict:
        c = self.call("POST", f"{self.repo(repo)}/issues/{number}/comments", {"body": body})
        return {"comment": c["id"], "url": c.get("html_url")}

    def issue_close(self, repo, number, column) -> dict:
        col = self.column_id(column) if column else None
        i = self.call("PATCH", f"{self.repo(repo)}/issues/{number}", {"state": "closed"})
        out = self._issue(i)
        if col is not None:
            out["card"] = self.place(i["id"], col)
        return out

    def card(self, repo, number, column) -> dict:
        col = self.column_id(column)
        i = self.call("GET", f"{self.repo(repo)}/issues/{number}")
        return {"number": i["number"], "column": column, "card": self.place(i["id"], col)}

    @staticmethod
    def _issue(i: dict) -> dict:
        return {
            "number": i["number"],
            "title": i["title"],
            "state": i["state"],
            "labels": [l["name"] for l in i.get("labels") or []],
            "assignees": [a["login"] for a in i.get("assignees") or []],
            "milestone": (i.get("milestone") or {}).get("title"),
            "url": i.get("html_url"),
        }

    # pull requests
    def pr_new(self, repo, head, base, title, body) -> dict:
        p = self.call("POST", f"{self.repo(repo)}/pulls", {"head": head, "base": base, "title": title, "body": body})
        return self._pr(p)

    def pr_show(self, repo, number) -> dict:
        return self._pr(self.call("GET", f"{self.repo(repo)}/pulls/{number}"))

    @staticmethod
    def _pr(p: dict) -> dict:
        return {
            "number": p["number"],
            "title": p["title"],
            "state": p["state"],
            "merged": bool(p.get("merged")),
            "merge_commit": p.get("merge_commit_sha") if p.get("merged") else None,
            "mergeable": p.get("mergeable"),
            "head": (p.get("head") or {}).get("ref"),
            "head_sha": (p.get("head") or {}).get("sha"),
            "url": p.get("html_url"),
        }


# --- GitHub, through gh ---------------------------------------------------------------------------


class GitHub:
    def __init__(self, owner: str | None):
        if not shutil.which("gh"):
            raise ForgeError("tracker is github but `gh` is not installed", 2)
        self.owner = owner

    def repo(self, name: str) -> str:
        return name if "/" in name or not self.owner else f"{self.owner}/{name}"

    @staticmethod
    def gh(*args: str) -> str:
        p = subprocess.run(["gh", *args], capture_output=True, text=True)
        if p.returncode:
            raise ForgeError(f"gh {args[0]} {args[1]}: {(p.stderr or p.stdout).strip()[:300]}")
        return p.stdout

    FIELDS = "number,title,state,labels,assignees,milestone,url"

    def _issue(self, repo, number) -> dict:
        i = json.loads(self.gh("issue", "view", str(number), "-R", self.repo(repo), "--json", self.FIELDS))
        return {
            "number": i["number"], "title": i["title"], "state": i["state"].lower(),
            "labels": [l["name"] for l in i.get("labels") or []],
            "assignees": [a["login"] for a in i.get("assignees") or []],
            "milestone": (i.get("milestone") or {}).get("title"), "url": i.get("url"),
        }

    def issue_new(self, repo, title, body, labels, assignees, milestone, column) -> dict:
        if column:
            raise ForgeError("boards on GitHub are not supported; leave out --column", 2)
        args = ["issue", "create", "-R", self.repo(repo), "--title", title, "--body", body]
        for l in labels:
            args += ["--label", l]
        for a in assignees:
            args += ["--assignee", a]
        if milestone:
            args += ["--milestone", milestone]
        url = self.gh(*args).strip().splitlines()[-1]
        return self._issue(repo, url.rsplit("/", 1)[-1])

    def issue_show(self, repo, number) -> dict:
        return self._issue(repo, number)

    def issue_comment(self, repo, number, body) -> dict:
        url = self.gh("issue", "comment", str(number), "-R", self.repo(repo), "--body", body).strip()
        return {"comment": None, "url": url or None}

    def issue_close(self, repo, number, column) -> dict:
        if column:
            raise ForgeError("boards on GitHub are not supported; leave out --column", 2)
        self.gh("issue", "close", str(number), "-R", self.repo(repo))
        return self._issue(repo, number)

    def card(self, repo, number, column) -> dict:
        raise ForgeError("boards on GitHub are not supported by forge.py; move the card in the project", 2)

    def pr_new(self, repo, head, base, title, body) -> dict:
        url = self.gh("pr", "create", "-R", self.repo(repo), "--head", head, "--base", base,
                      "--title", title, "--body", body).strip().splitlines()[-1]
        return self.pr_show(repo, url.rsplit("/", 1)[-1])

    def pr_show(self, repo, number) -> dict:
        p = json.loads(self.gh("pr", "view", str(number), "-R", self.repo(repo), "--json",
                               "number,title,state,mergeCommit,mergeable,headRefName,headRefOid,url"))
        merged = p["state"] == "MERGED"
        return {
            "number": p["number"], "title": p["title"], "state": p["state"].lower(), "merged": merged,
            "merge_commit": (p.get("mergeCommit") or {}).get("oid") if merged else None,
            "mergeable": {"MERGEABLE": True, "CONFLICTING": False}.get(p.get("mergeable")),
            "head": p.get("headRefName"), "head_sha": p.get("headRefOid"), "url": p.get("url"),
        }


# --- wiring ---------------------------------------------------------------------------------------


def make_forge(args: argparse.Namespace):
    tracker = args.tracker or sdlc_config.load().get("tracker", "none")
    if tracker == "gitea":
        url = os.environ.get("FORGE_URL")
        token = os.environ.get(args.token_var or "FORGE_TOKEN")
        owner = os.environ.get("FORGE_OWNER")
        missing = [n for n, v in (("FORGE_URL", url), (args.token_var or "FORGE_TOKEN", token),
                                  ("FORGE_OWNER", owner)) if not v]
        if missing:
            raise ForgeError(f"not configured: set {', '.join(missing)} (or give --env FILE)", 2)
        return Gitea(url, token, owner, os.environ.get("FORGE_PROJECT"),
                     os.environ.get("FORGE_INSECURE") == "1")
    if tracker == "github":
        return GitHub(os.environ.get("FORGE_OWNER"))
    raise ForgeError(f"tracker {tracker!r} is not supported (gitea, github); set it in the sdlc block "
                     "or give --tracker", 2)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--env", help="a private KEY=VALUE file to load first")
    ap.add_argument("--token-var", help="the variable holding the token (default FORGE_TOKEN)")
    ap.add_argument("--tracker", choices=["gitea", "github"], help="override the sdlc block's tracker")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def with_body(p, required=False):
        g = p.add_mutually_exclusive_group(required=required)
        g.add_argument("--body")
        g.add_argument("--body-file")

    issue = sub.add_parser("issue").add_subparsers(dest="action", required=True)
    p = issue.add_parser("new")
    p.add_argument("repo"); p.add_argument("--title", required=True); with_body(p)
    p.add_argument("--label", action="append", default=[]); p.add_argument("--assign", action="append", default=[])
    p.add_argument("--milestone"); p.add_argument("--column")
    p = issue.add_parser("show"); p.add_argument("repo"); p.add_argument("number", type=int)
    p = issue.add_parser("comment"); p.add_argument("repo"); p.add_argument("number", type=int); with_body(p, True)
    p = issue.add_parser("close"); p.add_argument("repo"); p.add_argument("number", type=int); p.add_argument("--column")
    p = sub.add_parser("card"); p.add_argument("repo"); p.add_argument("number", type=int); p.add_argument("column")
    pr = sub.add_parser("pr").add_subparsers(dest="action", required=True)
    p = pr.add_parser("new"); p.add_argument("repo"); p.add_argument("--head", required=True)
    p.add_argument("--base", default="main"); p.add_argument("--title", required=True); with_body(p, True)
    p = pr.add_parser("show"); p.add_argument("repo"); p.add_argument("number", type=int)

    args = ap.parse_args(argv)
    try:
        if args.env:
            load_env_file(args.env)
        f = make_forge(args)
        if args.cmd == "card":
            out = f.card(args.repo, args.number, args.column)
        elif args.cmd == "issue" and args.action == "new":
            out = f.issue_new(args.repo, args.title, body_of(args), args.label, args.assign, args.milestone, args.column)
        elif args.cmd == "issue" and args.action == "show":
            out = f.issue_show(args.repo, args.number)
        elif args.cmd == "issue" and args.action == "comment":
            out = f.issue_comment(args.repo, args.number, body_of(args))
        elif args.cmd == "issue" and args.action == "close":
            out = f.issue_close(args.repo, args.number, args.column)
        elif args.cmd == "pr" and args.action == "new":
            out = f.pr_new(args.repo, args.head, args.base, args.title, body_of(args))
        else:
            out = f.pr_show(args.repo, args.number)
    except ForgeError as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return e.code
    print(json.dumps({"ok": True, **out}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
