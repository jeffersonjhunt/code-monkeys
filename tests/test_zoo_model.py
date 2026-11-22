#!/usr/bin/env python3
"""tests/test_zoo_model.py — zoo's docker client, label filter, sample maths and text frame.

Hermetic: no daemon, no images, no tty, no ambient state (spec req 29). The transport seam in
bin/zoo takes a callable, so a FakeDaemon here answers the three API calls U0 makes and records
every request it receives — which lets assertions be positive ("stats were requested for exactly
these ids") rather than absences that the code doing nothing would also satisfy (spec req 31).

Run:  python3 -m unittest discover -s tests -p 'test_zoo*.py'
"""
import importlib.machinery
import importlib.util
import io
import json
import pathlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("zoo", str(ROOT / "bin" / "zoo"))
_spec = importlib.util.spec_from_loader("zoo", _loader)
zoo = importlib.util.module_from_spec(_spec)
sys.modules["zoo"] = zoo   # dataclasses resolve the module by name while the class is built
_loader.exec_module(zoo)


def cid(prefix: str) -> str:
    """A realistic 64-character id with a recognisable prefix."""
    return (prefix + "0" * 64)[:64]


SESSION_OLD = cid("aa")     # a session from before primate.managed existed
SESSION_NEW = cid("bb")     # a session with the full label set
SESSION_STOPPED = cid("cc")
FOREGROUND = cid("dd")      # a `primate` container
EVAL = cid("ee")            # an unlabelled spark-bench eval container — must be invisible
CHROMA = cid("ff")          # something else entirely


def listing_row(id_, name, image, labels, state="running", status="Up 3 hours"):
    return {"Id": id_, "Names": ["/" + name], "Image": image, "Labels": labels,
            "State": state, "Status": status}


def fixture_listing():
    return [
        listing_row(CHROMA, "evoc-vectordb-1", "chromadb/chroma:0.5.23", {"maintainer": "x"}),
        listing_row(EVAL, "sweb-eval-7", "spark-bench:latest", {}),
        listing_row(FOREGROUND, "wonderful_kirch", "minion:latest",
                    {"primate.managed": "", "primate.image": "minion"}),
        listing_row(SESSION_NEW, "scratch", "claude:latest",
                    {"primate.managed": "", "primate.session": "", "primate.image": "claude",
                     "primate.name": "scratch"}),
        listing_row(SESSION_OLD, "evoc", "claude:latest",
                    {"primate.session": "", "primate.image": "claude", "primate.name": "evoc"}),
        listing_row(SESSION_STOPPED, "build", "claude:latest",
                    {"primate.managed": "", "primate.session": "", "primate.image": "claude",
                     "primate.name": "build"}, state="exited", status="Exited (0) 2 days ago"),
    ]


def inspect_doc(c):
    """/containers/{id}/json, from a listing row: the fields zoo reads."""
    return {"Id": c["Id"], "Name": c["Names"][0],
            "Config": {"Image": c["Image"], "Labels": c["Labels"]},
            "State": {"Status": c["State"], "Running": c["State"] == "running"}}


def stats_doc(cpu_total, system_cpu, online=4, usage=2_000_000, inactive_file=500_000,
              limit=8_000_000, pids=7):
    return {
        "cpu_stats": {"cpu_usage": {"total_usage": cpu_total}, "system_cpu_usage": system_cpu,
                      "online_cpus": online},
        "precpu_stats": {"cpu_usage": {"total_usage": 0}, "system_cpu_usage": 0},
        "memory_stats": {"usage": usage, "limit": limit, "stats": {"inactive_file": inactive_file}},
        "pids_stats": {"current": pids},
    }


class FakeDaemon:
    """A transport: answers the U0 calls from fixtures and logs what was asked."""

    STATS_RE = re.compile(r"^/containers/([0-9a-f]{64})/stats\?stream=false&one-shot=true$")

    def __init__(self, containers=None, stats=None):
        self.containers = fixture_listing() if containers is None else containers
        self.stats = {} if stats is None else stats   # id -> doc | callable | int (HTTP status)
        self.requests = []
        self.timeouts = []
        self.down = False
        self.slow_stats = False

    INSPECT_RE = re.compile(r"^/containers/([0-9a-f]{64})/json$")
    DELETE_RE = re.compile(r"^/containers/([0-9a-f]{64})\?force=true$")
    START_RE = re.compile(r"^/containers/([0-9a-f]{64})/start$")

    def find(self, id_):
        return next((c for c in self.containers if c["Id"] == id_), None)

    def __call__(self, method, url, timeout=None):
        self.requests.append((method, url))
        self.timeouts.append((method, url, timeout))
        if self.down:
            raise zoo.DockerError("connect: connection refused")
        if self.slow_stats and self.STATS_RE.match(url):
            raise zoo.Timeout(f"GET {url}: timed out after 1s")
        if url == "/containers/json?all=true":
            return 200, json.dumps(self.containers).encode()
        if url == "/info":
            return 200, json.dumps({"NCPU": 18, "MemTotal": 33596223488}).encode()
        m = self.INSPECT_RE.match(url)
        if m:
            c = self.find(m.group(1))
            if c is None:
                return 404, b'{"message":"No such container"}'
            return 200, json.dumps(inspect_doc(c)).encode()
        m = self.DELETE_RE.match(url)
        if m and method == "DELETE":
            c = self.find(m.group(1))
            if c is None:
                return 404, b'{"message":"No such container"}'
            self.containers.remove(c)
            return 204, b""
        m = self.START_RE.match(url)
        if m and method == "POST":
            c = self.find(m.group(1))
            if c is None:
                return 404, b'{"message":"No such container"}'
            if c["State"] == "running":
                return 304, b""
            c["State"], c["Status"] = "running", "Up 1 second"
            return 204, b""
        m = self.STATS_RE.match(url)
        if m:
            entry = self.stats.get(m.group(1))
            if entry is None:
                return 404, b'{"message":"No such container"}'
            if callable(entry):
                entry = entry()
            if isinstance(entry, int):
                return entry, b'{"message":"boom"}'
            return 200, json.dumps(entry).encode()
        return 404, b'{"message":"page not found"}'

    def stats_requested_for(self):
        return [self.STATS_RE.match(u).group(1) for _, u in self.requests if self.STATS_RE.match(u)]


# --------------------------------------------------------------------------- rows


class RowsTest(unittest.TestCase):
    def test_only_labelled_containers_become_rows(self):
        rows = zoo.rows_from_listing(fixture_listing())
        ids = {r.id for r in rows}
        self.assertEqual(ids, {SESSION_OLD, SESSION_NEW, SESSION_STOPPED, FOREGROUND})
        # The trap the spec names: spark-bench is a roster image AND the image of eval containers.
        self.assertNotIn(EVAL, ids)
        self.assertNotIn(CHROMA, ids)

    def test_session_label_alone_is_still_a_session(self):
        rows = {r.id: r for r in zoo.rows_from_listing(fixture_listing())}
        self.assertEqual(rows[SESSION_OLD].kind, zoo.SESSION)
        self.assertEqual(rows[SESSION_OLD].name, "evoc")

    def test_kind_name_image_and_state_come_from_labels(self):
        rows = {r.id: r for r in zoo.rows_from_listing(fixture_listing())}
        fg = rows[FOREGROUND]
        self.assertEqual((fg.kind, fg.name, fg.image, fg.running), (zoo.PRIMATE, "wonderful_kirch", "minion", True))
        st = rows[SESSION_STOPPED]
        self.assertEqual((st.kind, st.name, st.running, st.status),
                         (zoo.SESSION, "build", False, "Exited (0) 2 days ago"))

    def test_image_falls_back_to_the_docker_image_without_a_label(self):
        row = zoo.row_from_listing(listing_row(cid("11"), "x", "kiro:latest", {"primate.managed": ""}))
        self.assertEqual(row.image, "kiro:latest")

    def test_sessions_sort_first_then_by_name(self):
        rows = zoo.rows_from_listing(fixture_listing())
        self.assertEqual([r.name for r in rows], ["build", "evoc", "scratch", "wonderful_kirch"])

    def test_a_row_without_an_id_is_an_error_not_a_row(self):
        with self.assertRaises(zoo.DockerError):
            zoo.row_from_listing({"Names": ["/x"], "Labels": {"primate.managed": ""}})
        with self.assertRaises(zoo.DockerError):
            zoo.row_from_listing({"Id": "", "Labels": {"primate.managed": ""}})


# --------------------------------------------------------------------------- identity


MOUNTINFO_IN_CONTAINER = (
    "1234 1000 0:200 / / rw,relatime - overlay overlay rw,lowerdir=/var/lib/docker/overlay2/l/ABC,"
    "upperdir=/var/lib/docker/overlay2/" + "f" * 64 + "/diff\n"
    "1250 1234 254:1 /docker/containers/" + SESSION_NEW + "/hostname /etc/hostname rw - ext4 /dev/vda1 rw\n"
    "1251 1234 254:1 /docker/containers/" + SESSION_NEW + "/hosts /etc/hosts rw - ext4 /dev/vda1 rw\n"
)
MOUNTINFO_ON_HOST = (
    "25 30 0:23 / /sys rw,nosuid - sysfs sysfs rw\n"
    "300 25 254:1 /var/lib/docker/overlay2/" + "e" * 64 + "/merged /mnt rw - ext4 /dev/vda1 rw\n"
)


class IdentityTest(unittest.TestCase):
    def test_self_id_comes_from_the_containers_path_only(self):
        self.assertEqual(zoo.self_container_id(MOUNTINFO_IN_CONTAINER), SESSION_NEW)
        # A layer id is also 64 hex characters; it must not be mistaken for the container.
        self.assertEqual(zoo.self_container_id(MOUNTINFO_ON_HOST), "")
        self.assertEqual(zoo.self_container_id(""), "")

    def test_reading_a_missing_mountinfo_is_a_host(self):
        self.assertEqual(zoo.read_self_container_id("/nonexistent/zoo/mountinfo"), "")

    def test_the_own_row_is_marked_and_offers_nothing(self):
        rows = {r.id: r for r in zoo.rows_from_listing(fixture_listing())}
        lines = zoo.layout(list(rows.values()), {}, 120, self_id=SESSION_NEW)
        self.assertTrue(any("scratch (here)" in l for l in lines))
        self.assertFalse(any("evoc (here)" in l for l in lines))
        self.assertEqual(zoo.actions_for(rows[SESSION_NEW], SESSION_NEW), [])
        self.assertEqual(zoo.actions_for(rows[SESSION_OLD], SESSION_NEW), [("x", "kill")])
        self.assertEqual(zoo.actions_for(None, SESSION_NEW), [])
        # An empty self id is a host: it matches nothing, rather than everything.
        self.assertEqual(zoo.actions_for(rows[SESSION_NEW], ""), [("x", "kill")])
        self.assertFalse(any("(here)" in l for l in zoo.layout(list(rows.values()), {}, 120, self_id="")))


class VerifyTargetTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeDaemon()
        self.docker = zoo.Docker(self.fake)
        self.rows = {r.id: r for r in zoo.rows_from_listing(fixture_listing())}

    def test_a_live_unchanged_target_verifies(self):
        fresh = zoo.verify_target(self.docker, self.rows[SESSION_OLD], "")
        self.assertEqual((fresh.id, fresh.kind, fresh.name), (SESSION_OLD, zoo.SESSION, "evoc"))
        self.assertIn(("GET", f"/containers/{SESSION_OLD}/json"), self.fake.requests)

    def refusal(self, row, self_id=""):
        with self.assertRaises(zoo.Refusal) as ctx:
            zoo.verify_target(self.docker, row, self_id)
        return str(ctx.exception)

    def test_refuses_the_container_zoo_runs_in(self):
        msg = self.refusal(self.rows[SESSION_NEW], self_id=SESSION_NEW)
        self.assertIn("zoo is running in", msg)
        self.assertNotIn(("GET", f"/containers/{SESSION_NEW}/json"), self.fake.requests)

    def test_refuses_a_gone_container(self):
        self.fake.containers = [c for c in self.fake.containers if c["Id"] != SESSION_OLD]
        self.assertIn("is gone", self.refusal(self.rows[SESSION_OLD]))

    def test_refuses_when_the_labels_are_gone(self):
        self.fake.find(SESSION_OLD)["Labels"] = {}
        self.assertIn("no longer labelled", self.refusal(self.rows[SESSION_OLD]))

    def test_refuses_a_renamed_container(self):
        self.fake.find(SESSION_OLD)["Names"] = ["/other"]
        self.fake.find(SESSION_OLD)["Labels"]["primate.name"] = "other"
        self.assertIn("now named other", self.refusal(self.rows[SESSION_OLD]))

    def test_refuses_a_kind_change(self):
        # SESSION_NEW keeps primate.managed, so it is still a primate — just not a session now.
        del self.fake.find(SESSION_NEW)["Labels"]["primate.session"]
        self.assertIn("now a primate", self.refusal(self.rows[SESSION_NEW]))

    def test_refuses_when_the_daemon_cannot_answer(self):
        self.fake.down = True
        self.assertIn("cannot verify", self.refusal(self.rows[SESSION_OLD]))

    def test_refuses_an_unusable_row(self):
        row = zoo.Row(id="", kind=zoo.SESSION, name="x", image="i", running=True, status="")
        self.assertIn("nothing usable", self.refusal(row))


class SelectionTest(unittest.TestCase):
    def test_selection_follows_the_container_not_the_index(self):
        rows = zoo.rows_from_listing(fixture_listing())   # build, evoc, scratch, wonderful_kirch
        evoc = rows[1]
        newcomer = zoo.row_from_listing(listing_row(cid("01"), "aardvark", "claude:latest",
                                                    {"primate.session": "", "primate.name": "aardvark"}))
        rows2 = zoo.rows_from_listing([*fixture_listing(), listing_row(cid("01"), "aardvark", "claude:latest",
                                                                        {"primate.session": "", "primate.name": "aardvark"})])
        self.assertEqual(rows2[0].name, "aardvark")
        self.assertEqual(rows2[zoo.follow_selection(rows2, 1, evoc.id)].id, evoc.id)
        # The container is gone: the index is clamped, not raised.
        self.assertEqual(zoo.follow_selection(rows[:2], 5, "nonexistent"), 1)
        self.assertEqual(zoo.follow_selection([], 3, evoc.id), 0)
        # No remembered id: the index is the choice.
        self.assertEqual(zoo.follow_selection(rows2, 2, ""), 2)
        del newcomer


class NameProblemTest(unittest.TestCase):
    def test_docker_alphabet_only(self):
        self.assertEqual(zoo.name_problem(""), "")
        self.assertEqual(zoo.name_problem("scratch"), "")
        self.assertEqual(zoo.name_problem("build.2_x-y"), "")
        self.assertIn("start with a letter or digit", zoo.name_problem("-x"))
        self.assertIn("start with a letter or digit", zoo.name_problem(".hidden"))
        self.assertNotEqual(zoo.name_problem("a b"), "")
        self.assertNotIn(" ", zoo.NAME_CHARS)
        self.assertNotIn("'", zoo.NAME_CHARS)


class WorkdirTest(unittest.TestCase):
    def test_abbreviate_and_expand_round_trip_under_home(self):
        self.assertEqual(zoo.abbreviate_home("/home/jo/Source/Edda", "/home/jo"), "~/Source/Edda")
        self.assertEqual(zoo.abbreviate_home("/home/jo", "/home/jo"), "~")
        self.assertEqual(zoo.abbreviate_home("/home/jo", "/home/jo/"), "~")      # trailing slash on HOME
        self.assertEqual(zoo.abbreviate_home("/opt/x", "/home/jo"), "/opt/x")    # not under home: unchanged
        self.assertEqual(zoo.abbreviate_home("/home/joseph/x", "/home/jo"), "/home/joseph/x")  # prefix, not a path boundary
        self.assertEqual(zoo.expand_home("~/Source/Edda", "/home/jo"), "/home/jo/Source/Edda")
        self.assertEqual(zoo.expand_home("~", "/home/jo"), "/home/jo")
        self.assertEqual(zoo.expand_home("/opt/x", "/home/jo"), "/opt/x")
        self.assertEqual(zoo.expand_home("~user/x", "/home/jo"), "~user/x")      # only bare ~ and ~/ expand

    def test_problem_catches_missing_dir_and_home_but_passes_a_subdir(self):
        with tempfile.TemporaryDirectory() as home:
            sub = os.path.join(home, "proj")
            os.mkdir(sub)
            self.assertEqual(zoo.workdir_problem("", home), "enter a directory for the workspace")
            self.assertIn("not a directory", zoo.workdir_problem(os.path.join(home, "nope"), home))
            self.assertIn("$HOME", zoo.workdir_problem(home, home))       # the whole home is refused
            self.assertIn("$HOME", zoo.workdir_problem("~", home))        # same, via the ~ the prompt offers
            self.assertEqual(zoo.workdir_problem(sub, home), "")          # a real subdirectory is fine
            self.assertEqual(zoo.workdir_problem("~/proj", home), "")     # and via ~


class CompleteDirTest(unittest.TestCase):
    def _tree(self, home):
        for d in ("Source", "Documents", "Downloads", ".hidden"):
            os.mkdir(os.path.join(home, d))
        os.mkdir(os.path.join(home, "Source", "Edda"))
        open(os.path.join(home, "notadir"), "w").close()

    def test_substring_case_insensitive_single_match_descends(self):
        with tempfile.TemporaryDirectory() as home:
            self._tree(home)
            # 'our' is a mid-word, lowercase substring of 'Source' — and the only dir with it.
            self.assertEqual(zoo.complete_dir("~/our", home, home), ("~/Source/", []))
            self.assertEqual(zoo.complete_dir("~/Sou", home, home), ("~/Source/", []))
            # descending: a trailing slash lists children, one match completes it
            self.assertEqual(zoo.complete_dir("~/Source/", home, home), ("~/Source/Edda/", []))

    def test_several_matches_fill_the_common_stem_and_list(self):
        with tempfile.TemporaryDirectory() as home:
            self._tree(home)
            # 'o' is in Source, Documents, Downloads -> no shared leading stem, so just list them.
            text, cands = zoo.complete_dir("~/o", home, home)
            self.assertEqual(text, "~/")
            self.assertEqual(set(cands), {"Source", "Documents", "Downloads"})
            # 'do' -> Documents, Downloads: common prefix 'Do' (first match's casing), both listed
            text, cands = zoo.complete_dir("~/do", home, home)
            self.assertEqual(text, "~/Do")
            self.assertEqual(set(cands), {"Documents", "Downloads"})

    def test_files_and_hidden_dirs_are_excluded_unless_dotted(self):
        with tempfile.TemporaryDirectory() as home:
            self._tree(home)
            self.assertEqual(zoo.complete_dir("~/nota", home, home), ("~/nota", []))   # a file: no match
            self.assertEqual(zoo.complete_dir("~/.hid", home, home), ("~/.hidden/", []))  # dotted frag -> hidden ok
            # a bare substring that also sits inside the hidden name does NOT pull it in
            self.assertNotIn(".hidden", zoo.complete_dir("~/d", home, home)[1])

    def test_relative_head_lists_against_cwd_and_missing_dir_is_a_noop(self):
        with tempfile.TemporaryDirectory() as home:
            self._tree(home)
            self.assertEqual(zoo.complete_dir("Docu", home, home), ("Documents/", []))   # relative -> cwd
            self.assertEqual(zoo.complete_dir("~/nope/x", home, home), ("~/nope/x", []))  # unlistable head


class PrintableTest(unittest.TestCase):
    def test_control_characters_never_reach_a_cell(self):
        row = zoo.row_from_listing(listing_row(cid("77"), "ev\x1b[2Joc", "cla\x07ude:latest",
                                               {"primate.session": "", "primate.name": "ev\x1b[2Joc"},
                                               status="Up\x00 1 hour"))
        self.assertEqual((row.name, row.image, row.status), ("ev?[2Joc", "cla?ude:latest", "Up? 1 hour"))
        self.assertEqual(zoo.printable("plain-name_1.2"), "plain-name_1.2")
        self.assertEqual(zoo.printable("caf\u00e9"), "caf\u00e9")   # printable non-ASCII is kept


class KillTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeDaemon()
        self.docker = zoo.Docker(self.fake)
        self.rows = {r.id: r for r in zoo.rows_from_listing(fixture_listing())}

    def deletes(self):
        return [u for m, u in self.fake.requests if m == "DELETE"]

    def test_kill_removes_exactly_the_verified_id(self):
        msg = zoo.kill(self.docker, self.rows[SESSION_OLD], "")
        self.assertEqual(self.deletes(), [f"/containers/{SESSION_OLD}?force=true"])
        self.assertIsNone(self.fake.find(SESSION_OLD))
        self.assertEqual(msg, "removed session evoc; volume claude-home kept")

    def test_a_recreated_name_is_not_killed_in_its_place(self):
        stale = self.rows[SESSION_OLD]
        self.fake.containers.remove(self.fake.find(SESSION_OLD))
        self.fake.containers.append(listing_row(cid("a1"), "evoc", "claude:latest",
                                                {"primate.session": "", "primate.image": "claude",
                                                 "primate.name": "evoc"}))
        with self.assertRaises(zoo.Refusal):
            zoo.kill(self.docker, stale, "")
        self.assertEqual(self.deletes(), [])
        self.assertIsNotNone(self.fake.find(cid("a1")))

    def test_a_container_gone_between_y_and_rm_is_not_a_failure(self):
        # inspect succeeds (it is there), then the DELETE meets a 404: someone else removed it.
        fake = self.fake
        real_call = fake.__call__

        def racing(method, url, timeout=None):
            status, body = real_call(method, url, timeout)
            if method == "DELETE":
                return 404, b'{"message":"No such container"}'
            return status, body
        docker = zoo.Docker(racing)
        msg = zoo.kill(docker, self.rows[SESSION_OLD], "")
        self.assertEqual(msg, "session evoc was already gone; volume claude-home kept")

    def test_kill_refuses_self_before_asking_the_daemon(self):
        with self.assertRaises(zoo.Refusal):
            zoo.kill(self.docker, self.rows[SESSION_NEW], SESSION_NEW)
        self.assertEqual(self.fake.requests, [])

    def test_confirm_text_says_what_dies_and_what_survives(self):
        text = zoo.confirm_kill_text(self.rows[SESSION_OLD])
        self.assertIn("session 'evoc'", text)
        self.assertIn("tmux server", text)
        self.assertIn("claude-home survives", text)
        text = zoo.confirm_kill_text(self.rows[FOREGROUND])
        self.assertIn("primate 'wonderful_kirch'", text)
        self.assertIn("loses its shell", text)
        self.assertIn("minion-home survives", text)
        text = zoo.confirm_kill_text(self.rows[SESSION_STOPPED])
        self.assertIn("stopped session 'build'", text)
        self.assertIn("no longer be resumed", text)

    def test_actions_depend_on_kind_state_and_a_docker_cli(self):
        rows = self.rows
        cli = "/usr/bin/docker"
        self.assertEqual(zoo.actions_for(rows[SESSION_OLD], "", cli), [("a", "attach"), ("e", "shell"), ("x", "kill")])
        self.assertEqual(zoo.actions_for(rows[SESSION_STOPPED], "", cli), [("a", "resume"), ("x", "kill")])
        self.assertEqual(zoo.actions_for(rows[FOREGROUND], "", cli), [("e", "shell"), ("x", "kill")])
        # No docker CLI: nothing that hands over the terminal is offered, kill still is.
        self.assertEqual(zoo.actions_for(rows[SESSION_OLD], "", None), [("x", "kill")])
        self.assertEqual(zoo.actions_for(rows[SESSION_NEW], SESSION_NEW, cli), [])

    def test_why_not_explains_every_unoffered_key(self):
        rows = self.rows
        self.assertIn("nothing is selected", zoo.why_not("a", None, "", "docker"))
        self.assertIn("zoo is running in", zoo.why_not("e", rows[SESSION_NEW], SESSION_NEW, "docker"))
        self.assertIn("no docker command", zoo.why_not("a", rows[SESSION_OLD], "", None))
        self.assertIn("no tmux", zoo.why_not("a", rows[FOREGROUND], "", "docker"))
        self.assertIn("not running", zoo.why_not("e", rows[SESSION_STOPPED], "", "docker"))

    def test_footer_lists_only_offered_keys(self):
        self.assertTrue(zoo.footer_text([("x", "kill")]).startswith("x kill  "))
        self.assertNotIn("kill", zoo.footer_text([]))


class AttachAndShellTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeDaemon()
        self.docker = zoo.Docker(self.fake)
        self.rows = {r.id: r for r in zoo.rows_from_listing(fixture_listing())}

    def starts(self):
        return [u for m, u in self.fake.requests if m == "POST"]

    def test_attach_is_a_window_running_tmux_by_id(self):
        win = zoo.attach(self.docker, self.rows[SESSION_OLD], "", "/bin/docker", "screen-256color")
        self.assertEqual(win.name, "attach-evoc")
        self.assertEqual(list(win.argv), ["/bin/docker", "exec", "-it", "-e", "TERM=screen-256color",
                                          SESSION_OLD, "tmux", "new-session", "-A", "-s", "main"])
        self.assertIsNone(win.cwd)         # attach needs no host directory
        self.assertEqual(self.starts(), [])

    def test_attach_to_a_stopped_session_starts_it_first(self):
        win = zoo.attach(self.docker, self.rows[SESSION_STOPPED], "", "docker", "xterm")
        self.assertEqual(self.starts(), [f"/containers/{SESSION_STOPPED}/start"])
        self.assertEqual(self.fake.find(SESSION_STOPPED)["State"], "running")
        self.assertEqual(win.name, "attach-build")
        self.assertEqual(list(win.argv)[5:], [SESSION_STOPPED, "tmux", "new-session", "-A", "-s", "main"])

    def test_attach_refuses_a_foreground_primate(self):
        with self.assertRaises(zoo.Refusal) as ctx:
            zoo.attach(self.docker, self.rows[FOREGROUND], "", "docker", "xterm")
        self.assertIn("no tmux", str(ctx.exception))
        self.assertEqual(self.starts(), [])

    def test_attach_verifies_first(self):
        self.fake.containers.remove(self.fake.find(SESSION_STOPPED))
        with self.assertRaises(zoo.Refusal):
            zoo.attach(self.docker, self.rows[SESSION_STOPPED], "", "docker", "xterm")
        self.assertEqual(self.starts(), [])
        with self.assertRaises(zoo.Refusal):
            zoo.attach(self.docker, self.rows[SESSION_NEW], SESSION_NEW, "docker", "xterm")

    def test_shell_is_a_window_with_a_new_shell(self):
        win = zoo.shell(self.docker, self.rows[FOREGROUND], "", "docker", "xterm")
        self.assertEqual(win.name, "shell-wonderful_kirch")
        self.assertEqual(list(win.argv)[:6], ["docker", "exec", "-it", "-e", "TERM=xterm", FOREGROUND])
        self.assertIn("exec zsh", win.argv[-1])
        self.assertIn("exec sh", win.argv[-1])
        self.assertIsNone(win.cwd)

    def test_shell_refuses_a_stopped_container(self):
        with self.assertRaises(zoo.Refusal) as ctx:
            zoo.shell(self.docker, self.rows[SESSION_STOPPED], "", "docker", "xterm")
        self.assertIn("not running", str(ctx.exception))

    def test_mutating_calls_get_the_long_timeout_and_reads_the_short_one(self):
        self.fake.stats[SESSION_NEW] = stats_doc(1, 2)
        self.docker.start(SESSION_STOPPED)
        self.docker.remove(SESSION_OLD)
        self.docker.stats(SESSION_NEW)
        self.docker.inspect(SESSION_NEW)
        by_method = {(m, u.split("/")[-1].split("?")[0]): t for m, u, t in self.fake.timeouts}
        self.assertEqual(by_method[("POST", "start")], zoo.MUTATE_TIMEOUT)
        self.assertEqual(by_method[("DELETE", SESSION_OLD)], zoo.MUTATE_TIMEOUT)
        self.assertIsNone(by_method[("GET", "stats")])
        self.assertIsNone(by_method[("GET", "json")])
        self.assertGreaterEqual(zoo.MUTATE_TIMEOUT, 10 * zoo.SOCKET_TIMEOUT)

    def test_start_tolerates_already_running(self):
        self.docker.start(SESSION_OLD)   # 304 from the daemon is not an error
        self.assertEqual(self.starts(), [f"/containers/{SESSION_OLD}/start"])


# --------------------------------------------------------------------------- launching


ZFUNCS_STUB = """
function _primate_roster() { print -r -- codemonkey; print -r -- claude; print -r -- minion }
function primate() { print -r -- "primate $*" }
"""
ZFUNCS_STUB_NO_ROSTER = """
function _primate_roster() { return 1 }
"""


class FakeRun:
    def __init__(self, stdout="", returncode=0, raise_=None):
        self.stdout, self.returncode, self.raise_ = stdout, returncode, raise_
        self.calls = []

    def __call__(self, argv, **kw):
        self.calls.append(argv)
        if self.raise_:
            raise self.raise_
        return subprocess.CompletedProcess(argv, self.returncode, self.stdout, "")


class RosterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.zf = os.path.join(self.tmp.name, "zfuncs")
        with open(self.zf, "w") as fh:
            fh.write(ZFUNCS_STUB)

    def tearDown(self):
        self.tmp.cleanup()

    def test_roster_is_read_through_zsh_from_the_given_file(self):
        run = FakeRun("codemonkey\nclaude\n  minion \n\nnot a name!\n")
        self.assertEqual(zoo.read_roster(self.zf, run), ["codemonkey", "claude", "minion"])
        self.assertEqual(run.calls[0][:3], ["zsh", "-c", zoo.ROSTER_SNIPPET])
        self.assertEqual(run.calls[0][4], self.zf)

    def test_no_file_no_zsh_or_a_failing_function_means_no_roster(self):
        self.assertEqual(zoo.read_roster(os.path.join(self.tmp.name, "absent"), FakeRun("claude")), [])
        self.assertEqual(zoo.read_roster(self.zf, FakeRun("claude", returncode=1)), [])
        self.assertEqual(zoo.read_roster(self.zf, FakeRun(raise_=FileNotFoundError("zsh"))), [])
        self.assertEqual(zoo.read_roster(self.zf, FakeRun(raise_=subprocess.TimeoutExpired("zsh", 15))), [])

    @unittest.skipUnless(shutil.which("zsh"), "SKIPPED: zsh not installed; the real-zsh roster read was not tested")
    def test_real_zsh_reads_a_stub_roster_and_an_empty_one(self):
        self.assertEqual(zoo.read_roster(self.zf), ["codemonkey", "claude", "minion"])
        with open(self.zf, "w") as fh:
            fh.write(ZFUNCS_STUB_NO_ROSTER)
        self.assertEqual(zoo.read_roster(self.zf), [])

    def test_zfuncs_path_defaults_to_home(self):
        self.assertEqual(zoo.zfuncs_path({"HOME": "/Users/x"}), "/Users/x/.zfuncs")
        self.assertEqual(zoo.zfuncs_path({"HOME": "/Users/x", "ZOO_ZFUNCS": "/tmp/zf"}), "/tmp/zf")


class LaunchPlanTest(unittest.TestCase):
    def test_primate_is_a_window_that_sources_zfuncs_and_carries_cwd(self):
        win = zoo.launch_plan(zoo.PRIMATE, "/h/.zfuncs", "claude", "", "/work/proj")
        self.assertEqual(win.name, "primate-claude")
        self.assertEqual(list(win.argv), ["zsh", "-c", zoo.ZFUNCS_SNIPPET, "zoo-launch", "/h/.zfuncs", "primate", "claude"])
        self.assertEqual(win.cwd, "/work/proj")   # primate() mounts $(pwd); the window must start there

    def test_session_window_name_and_argv_track_the_name(self):
        win = zoo.launch_plan(zoo.SESSION, "/h/.zfuncs", "claude", "scratch", "/w")
        self.assertEqual(win.name, "session-scratch")
        self.assertEqual(list(win.argv)[5:], ["primate-session", "claude", "scratch"])
        self.assertEqual(win.cwd, "/w")
        win = zoo.launch_plan(zoo.SESSION, "/h/.zfuncs", "claude", "", "/w")
        self.assertEqual(win.name, "session-claude")   # no name given: window named for the image
        self.assertEqual(list(win.argv)[5:], ["primate-session", "claude"])

    def test_footer_and_help_offer_launch_only_with_a_roster(self):
        self.assertIn("n new  s session", zoo.footer_text([("x", "kill")], roster=True))
        self.assertNotIn("n new", zoo.footer_text([("x", "kill")], roster=False))
        self.assertTrue(any("start a primate" in l for l in zoo.help_lines(True)))
        self.assertTrue(any("unavailable" in l for l in zoo.help_lines(False)))
        self.assertFalse(any("unavailable" in l for l in zoo.help_lines(True)))


# --------------------------------------------------------------------------- tmux


class FakeTmuxRun:
    """Records every tmux argv and answers list-windows from a scripted window list."""

    def __init__(self, windows=None, fail=None):
        self.windows = list(windows or [])   # list of (index, name)
        self.fail = fail or set()            # subcommands whose returncode should be non-zero
        self.calls = []

    def __call__(self, argv, **kw):
        # argv[0] is the tmux binary; argv[1] the subcommand.
        self.calls.append(argv[1:])
        sub = argv[1] if len(argv) > 1 else ""
        rc = 1 if sub in self.fail else 0
        out = ""
        if sub == "list-windows" and rc == 0:
            out = "".join(f"{i}\t{n}\n" for i, n in self.windows)
        return subprocess.CompletedProcess(argv, rc, out, "" if rc == 0 else "boom")

    def subcommands(self):
        return [c[0] for c in self.calls]


class TmuxPathTest(unittest.TestCase):
    def test_seam_wins_then_path_then_none(self):
        self.assertEqual(zoo.tmux_path({"ZOO_TMUX": "/x/tmux"}), "/x/tmux")
        import shutil as _sh
        real = _sh.which("tmux")
        got = zoo.tmux_path({"PATH": "/usr/bin:/bin"})
        # On this box tmux is on PATH; assert it resolves to a real path or None consistently.
        self.assertEqual(got, real if real and got else got)
        self.assertIsNone(zoo.tmux_path({"PATH": "/nonexistent-dir-zoo"}))


class ShouldWrapTest(unittest.TestCase):
    def test_wrap_only_an_interactive_run_not_already_in_tmux(self):
        self.assertTrue(zoo.should_wrap(once=False, in_tmux_flag=False, environ={}))
        self.assertFalse(zoo.should_wrap(once=True, in_tmux_flag=False, environ={}))     # --once
        self.assertFalse(zoo.should_wrap(once=False, in_tmux_flag=True, environ={}))     # re-exec
        self.assertFalse(zoo.should_wrap(once=False, in_tmux_flag=False, environ={"TMUX": "/tmp/tmux-1000/default,1,0"}))


class WrapArgvTest(unittest.TestCase):
    def test_reexecs_zoo_into_its_own_unique_session(self):
        argv = zoo.wrap_argv("/usr/bin/tmux", "/home/x/.local/bin/zoo", ["-i", "5"], "zoo-4242")
        self.assertEqual(argv[:5], ["/usr/bin/tmux", "new-session", "-s", "zoo-4242", "-n"])
        self.assertNotIn("-A", argv)                 # no attach-or-create: each launch is its own
        inner = argv[-1]
        self.assertIn("--in-tmux", inner)
        self.assertIn("-i 5", inner)

    def test_new_session_name_is_unique_and_prefixed(self):
        self.assertEqual(zoo.new_session_name(token="abc"), "zoo-abc")
        n1, n2 = zoo.new_session_name(), zoo.new_session_name()
        self.assertTrue(n1.startswith("zoo-") and n2.startswith("zoo-"))
        self.assertNotEqual(n1, n2)                              # random per launch, not pid
        self.assertEqual(len(n1), len("zoo-") + 12)             # uuid4 hex[-12:]
        self.assertEqual(zoo.new_session_name(environ={"ZOO_SESSION": "zoo-pin"}), "zoo-pin")

    def test_a_spaced_argv0_is_quoted(self):
        inner = zoo.wrap_argv("tmux", "/home/my dir/zoo", [], "zoo-1")[-1]
        self.assertIn("'/home/my dir/zoo'", inner)

    def test_the_reexec_argv_parses_with_in_tmux(self):
        # The inner command must be a valid zoo invocation: --in-tmux is a known (hidden) flag.
        args = zoo.build_parser().parse_args(["--in-tmux", "-i", "5"])
        self.assertTrue(args.in_tmux)


class TmuxClientTest(unittest.TestCase):
    def test_open_a_new_window_when_the_name_is_absent(self):
        fake = FakeTmuxRun(windows=[("0", "zoo")])
        tm = zoo.Tmux("/usr/bin/tmux", runner=fake)
        self.assertEqual(tm.open_or_focus("shell-evoc", ["docker", "exec", "-it", "x", "sh"]), "opened")
        # The command is wrapped by hold_command (T-F2), so it runs under `sh -c <hold> zoo-window`.
        self.assertIn(["new-window", "-t", "zoo:", "-n", "shell-evoc", "--",
                       *zoo.hold_command(["docker", "exec", "-it", "x", "sh"])], fake.calls)
        self.assertNotIn("select-window", fake.subcommands())

    def test_hold_command_holds_only_on_a_non_zero_exit(self):
        # sh -c SCRIPT name arg... : $0=name, $@=argv, so "$@" runs the real command.
        cmd = zoo.hold_command(["docker", "exec", "x"])
        self.assertEqual(cmd[:2], ["sh", "-c"])
        self.assertEqual(cmd[3:], ["zoo-window", "docker", "exec", "x"])
        import subprocess as _sp
        ok = _sp.run(zoo.hold_command(["true"]), stdin=_sp.DEVNULL, capture_output=True, text=True, timeout=5)
        self.assertEqual((ok.returncode, ok.stdout), (0, ""))        # clean exit: no hold, closes
        bad = _sp.run(zoo.hold_command(["sh", "-c", "exit 3"]), stdin=_sp.DEVNULL,
                      capture_output=True, text=True, timeout=5)
        self.assertEqual(bad.returncode, 3)                          # exit code preserved
        self.assertIn("press Enter to close", bad.stdout)            # and the window is held

    def test_client_targets_its_own_session(self):
        fake = FakeTmuxRun(windows=[("0", "zoo")])
        tm = zoo.Tmux("/usr/bin/tmux", session="zoo-99", runner=fake)
        tm.open_or_focus("shell-x", ["docker", "exec", "y", "sh"])
        nw = next(c for c in fake.calls if c and c[0] == "new-window")
        self.assertIn("zoo-99:", nw)                  # this instance's session, not the constant
        self.assertNotIn("zoo:", " ".join(nw))

    def test_current_session_from_display_message(self):
        def runner(argv, **kw):
            import subprocess as _sp
            if "display-message" in argv:
                return _sp.CompletedProcess(argv, 0, "zoo-4242\n", "")
            return _sp.CompletedProcess(argv, 1, "", "no")
        self.assertEqual(zoo.current_session("/usr/bin/tmux", runner=runner), "zoo-4242")

        def broken(argv, **kw):
            raise OSError("no tmux")
        self.assertEqual(zoo.current_session("/usr/bin/tmux", runner=broken), "zoo")   # fallback

    def test_focus_an_existing_window_by_index_not_name(self):
        fake = FakeTmuxRun(windows=[("0", "zoo"), ("3", "shell-evoc")])
        tm = zoo.Tmux("/usr/bin/tmux", runner=fake)
        self.assertEqual(tm.open_or_focus("shell-evoc", ["ignored"]), "focused")
        # By index, and session-qualified — never `-t shell-evoc`, which tmux would fnmatch/misparse.
        self.assertIn(["select-window", "-t", "zoo:3"], fake.calls)
        self.assertNotIn("new-window", fake.subcommands())

    def test_windows_empty_when_the_session_is_absent(self):
        fake = FakeTmuxRun(fail={"list-windows"})
        tm = zoo.Tmux("/usr/bin/tmux", runner=fake)
        self.assertEqual(tm.windows(), [])
        # With no window list, open_or_focus opens rather than raising.
        self.assertEqual(tm.open_or_focus("n-claude", ["x"]), "opened")

    def test_a_failing_command_raises_tmuxerror(self):
        fake = FakeTmuxRun(windows=[("0", "zoo")], fail={"new-window"})
        tm = zoo.Tmux("/usr/bin/tmux", runner=fake)
        with self.assertRaises(zoo.TmuxError):
            tm.open_or_focus("shell-evoc", ["x"])


# --------------------------------------------------------------------------- samples


class SampleTest(unittest.TestCase):
    def test_parse_subtracts_inactive_file_like_docker_does(self):
        s = zoo.parse_stats(stats_doc(10, 100, usage=2_000_000, inactive_file=500_000))
        self.assertEqual(s.mem_used, 1_500_000)
        self.assertEqual((s.cpu_total, s.system_cpu, s.online_cpus, s.mem_limit, s.pids),
                         (10, 100, 4, 8_000_000, 7))

    def test_parse_accepts_cgroup_v1_field_name(self):
        doc = stats_doc(1, 2)
        doc["memory_stats"]["stats"] = {"total_inactive_file": 1_000_000}
        self.assertEqual(zoo.parse_stats(doc).mem_used, 1_000_000)

    def test_parse_tolerates_an_empty_document(self):
        s = zoo.parse_stats({})
        self.assertEqual((s.cpu_total, s.mem_used, s.pids, s.online_cpus), (0, 0, 0, 1))

    def test_cpu_percent_is_none_without_a_previous_sample(self):
        self.assertIsNone(zoo.cpu_percent(None, zoo.parse_stats(stats_doc(5, 10))))

    def test_cpu_percent_is_the_delta_scaled_by_cpus(self):
        prev = zoo.parse_stats(stats_doc(1_000_000_000, 10_000_000_000))
        cur = zoo.parse_stats(stats_doc(1_500_000_000, 14_000_000_000))  # 0.5s of 4s, 4 cpus
        self.assertAlmostEqual(zoo.cpu_percent(prev, cur), 50.0)

    def test_cpu_percent_zero_is_zero_not_none(self):
        prev = zoo.parse_stats(stats_doc(100, 1_000))
        cur = zoo.parse_stats(stats_doc(100, 2_000))
        self.assertEqual(zoo.cpu_percent(prev, cur), 0.0)

    def test_cpu_percent_refuses_a_reset_or_frozen_counter(self):
        prev = zoo.parse_stats(stats_doc(100, 1_000))
        self.assertIsNone(zoo.cpu_percent(prev, zoo.parse_stats(stats_doc(50, 2_000))))   # reset
        self.assertIsNone(zoo.cpu_percent(prev, zoo.parse_stats(stats_doc(200, 1_000))))  # no host time


# --------------------------------------------------------------------------- monitor


def moving(cpu_step=100, sys_step=1_000):
    """Counters that advance on every reading, like a live daemon's. A frozen document would
    give a zero host-time delta, which the maths (correctly) refuses to turn into a percentage."""
    reads = {"n": 0}

    def read():
        reads["n"] += 1
        return stats_doc(cpu_step * reads["n"], sys_step * reads["n"])
    return read


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeDaemon(stats={
            SESSION_OLD: moving(),
            SESSION_NEW: moving(),
            FOREGROUND: moving(),
        })
        self.clock = [100.0]
        self.mon = zoo.Monitor(zoo.Docker(self.fake), clock=lambda: self.clock[0])

    def test_first_tick_is_pending_second_is_live(self):
        self.mon.tick()
        fig = self.mon.figures[SESSION_OLD]
        self.assertEqual(fig.state, zoo.PENDING)
        self.assertIsNone(fig.cpu)
        self.assertEqual((fig.mem_used, fig.pids, fig.ok_at), (1_500_000, 7, 100.0))
        self.fake.stats[SESSION_OLD] = stats_doc(600, 2_000)   # after (100, 1000): 500 of 1000 on 4 cpus
        self.clock[0] = 102.0
        self.mon.tick()
        fig = self.mon.figures[SESSION_OLD]
        self.assertEqual(fig.state, zoo.LIVE)
        self.assertAlmostEqual(fig.cpu, 200.0)
        self.assertEqual(fig.ok_at, 102.0)

    def test_stats_are_requested_for_running_rows_only(self):
        self.mon.tick()
        asked = self.fake.stats_requested_for()
        self.assertEqual(sorted(asked), sorted([SESSION_OLD, SESSION_NEW, FOREGROUND]))
        self.assertEqual(self.mon.figures[SESSION_STOPPED].state, zoo.STOPPED)
        self.assertEqual(len(self.fake.requests), 4)   # one listing + three stats, nothing else

    def test_a_failed_reading_is_stale_and_keeps_the_last_numbers(self):
        self.mon.tick()
        self.fake.stats[SESSION_NEW] = 500
        self.clock[0] = 102.0
        self.mon.tick()
        fig = self.mon.figures[SESSION_NEW]
        self.assertEqual(fig.state, zoo.STALE)
        self.assertEqual((fig.mem_used, fig.pids, fig.ok_at), (1_500_000, 7, 100.0))
        self.assertIn("HTTP 500", fig.error)
        # The others were unaffected.
        self.assertEqual(self.mon.figures[SESSION_OLD].state, zoo.LIVE)

    def test_a_vanished_container_is_gone_and_a_stopped_one_has_no_stats(self):
        self.mon.tick()
        self.fake.stats[SESSION_NEW] = 404
        self.clock[0] = 102.0
        self.mon.tick()
        self.assertEqual(self.mon.figures[SESSION_NEW].state, zoo.STALE)   # listed, unreadable
        self.fake.containers = [c for c in self.fake.containers if c["Id"] != SESSION_NEW]
        self.mon.tick()
        self.assertNotIn(SESSION_NEW, self.mon.figures)
        self.assertNotIn(SESSION_NEW, [r.id for r in self.mon.rows])

    def test_a_restarted_container_starts_pending_again(self):
        self.mon.tick()
        self.mon.tick()
        self.assertEqual(self.mon.figures[FOREGROUND].state, zoo.LIVE)
        for c in self.fake.containers:
            if c["Id"] == FOREGROUND:
                c["State"] = "exited"
        self.mon.tick()
        self.assertEqual(self.mon.figures[FOREGROUND].state, zoo.STOPPED)
        for c in self.fake.containers:
            if c["Id"] == FOREGROUND:
                c["State"] = "running"
        self.mon.tick()
        self.assertEqual(self.mon.figures[FOREGROUND].state, zoo.PENDING)

    def test_one_timeout_ends_the_ticks_sampling_and_the_next_tick_retries(self):
        self.mon.tick()
        self.fake.slow_stats = True
        before = len(self.fake.stats_requested_for())
        self.mon.tick()
        self.assertEqual(len(self.fake.stats_requested_for()) - before, 1)   # not one per row
        states = {cid: f.state for cid, f in self.mon.figures.items()}
        self.assertEqual(states[SESSION_OLD], zoo.STALE)
        self.assertEqual(states[SESSION_NEW], zoo.STALE)
        self.assertEqual(states[FOREGROUND], zoo.STALE)
        self.assertEqual(states[SESSION_STOPPED], zoo.STOPPED)
        skipped = [f for f in self.mon.figures.values() if f.error.startswith("skipped:")]
        self.assertEqual(len(skipped), 2)
        self.assertEqual(self.mon.figures[SESSION_OLD].mem_used, 1_500_000)   # last numbers kept
        self.fake.slow_stats = False
        before = len(self.fake.stats_requested_for())
        self.mon.tick()
        self.assertEqual(len(self.fake.stats_requested_for()) - before, 3)
        # The counters are cumulative, so a delta across the gap is still a delta: live, not pending.
        self.assertEqual(self.mon.figures[SESSION_NEW].state, zoo.LIVE)

    def test_a_listing_failure_keeps_rows_and_marks_them_stale(self):
        self.mon.tick()
        self.fake.down = True
        rows = self.mon.tick()
        self.assertEqual([r.id for r in rows], [r.id for r in self.mon.rows])
        self.assertEqual(len(rows), 4)
        self.assertIn("connection refused", self.mon.error)
        self.assertEqual(self.mon.figures[SESSION_OLD].state, zoo.STALE)
        self.assertEqual(self.mon.figures[SESSION_STOPPED].state, zoo.STOPPED)
        self.fake.down = False
        self.mon.tick()
        self.assertEqual(self.mon.error, "")
        self.assertEqual(self.mon.figures[SESSION_OLD].state, zoo.LIVE)


# --------------------------------------------------------------------------- layout


class HostStatsTest(unittest.TestCase):
    def test_host_facts_from_info_or_none(self):
        self.assertEqual(zoo.host_facts(zoo.Docker(FakeDaemon())), (18, 33596223488))

        class Down:
            def __call__(self, *a, **k):
                raise zoo.DockerError("no daemon")
        self.assertIsNone(zoo.host_facts(zoo.Docker(Down())))

        class Empty:
            def __call__(self, *a, **k):
                return 200, b"{}"
        self.assertIsNone(zoo.host_facts(zoo.Docker(Empty())))

    def test_aggregate_sums_running_figures(self):
        figs = {
            "a": zoo.Figures(zoo.LIVE, cpu=12.5, mem_used=1000),
            "b": zoo.Figures(zoo.STALE, cpu=None, mem_used=500),   # stale mem still counts
            "c": zoo.Figures(zoo.PENDING, cpu=None, mem_used=None),
            "d": zoo.Figures(zoo.STOPPED),
        }
        self.assertEqual(zoo.aggregate(figs), (12.5, 1500))
        self.assertEqual(zoo.aggregate({}), (0.0, 0))

    def test_title_shows_host_and_sum_and_trims_them_first(self):
        full = zoo.title_text(2, 0, 21, 2.0, 3.0, 200, host=(18, 33596223488), agg=(12.5, 1500))
        self.assertIn("host 18 cpu", full)
        self.assertIn("31.3G", full)
        self.assertIn("\u03a3 12.5%", full)
        # No host / no running aggregate: those segments are absent.
        self.assertNotIn("host ", zoo.title_text(2, 0, 21, 2.0, 3.0, 200))
        self.assertNotIn("\u03a3", zoo.title_text(2, 0, 21, 2.0, 3.0, 200, host=(18, 1), agg=(0.0, 0)))
        # Narrow: stats-age drops before refresh, refresh before the sum, the sum before host.
        narrow = zoo.title_text(40, 0, 21, 2.0, 3.0, 44, host=(18, 33596223488), agg=(12.5, 1500))
        self.assertIn("rows 1-21 of 40", narrow)      # the indicator is always kept
        self.assertLessEqual(len(narrow), 44)


class PlatformTest(unittest.TestCase):
    def caps(self, arch, osname, gpu):
        return {"arch": arch, "os": osname, "gpu": gpu}

    def test_host_capabilities_override_and_detection(self):
        # Test override (seam) is parsed verbatim.
        self.assertEqual(zoo.host_capabilities({"ZOO_HOST_CAPS": "arch=amd64,os=linux,gpu=nvidia"}),
                         {"arch": "amd64", "os": "linux", "gpu": "nvidia"})

        class U:  # fake uname()
            machine, sysname = "aarch64", "Darwin"
        caps = zoo.host_capabilities({}, uname=lambda: U(), gpu_probe=lambda: False)
        self.assertEqual(caps, {"arch": "arm64", "os": "darwin", "gpu": ""})   # aarch64 -> arm64

        class X:
            machine, sysname = "x86_64", "Linux"
        caps = zoo.host_capabilities({}, uname=lambda: X(), gpu_probe=lambda: True)
        self.assertEqual(caps, {"arch": "amd64", "os": "linux", "gpu": "nvidia"})

    def test_runnable_matrix(self):
        mac = self.caps("arm64", "darwin", "")
        gpu_box = self.caps("amd64", "linux", "nvidia")
        arm_linux = self.caps("arm64", "linux", "")
        # cuda-* need a GPU.
        self.assertEqual(zoo.runnable("cuda-vllm", mac), (False, "needs an NVIDIA GPU"))
        self.assertEqual(zoo.runnable("cuda-comfy", gpu_box), (True, ""))
        # spark-bench is amd64-only.
        self.assertEqual(zoo.runnable("spark-bench", arm_linux), (False, "amd64 only"))
        self.assertEqual(zoo.runnable("spark-bench", gpu_box), (True, ""))
        # everything else runs anywhere.
        self.assertEqual(zoo.runnable("minion", mac), (True, ""))
        self.assertEqual(zoo.runnable("claude", arm_linux), (True, ""))
        # a cuda image on a gpu box but wrong arch still gates on the gpu it declares (no arch req).
        self.assertEqual(zoo.runnable("cuda-llama-cpp", self.caps("arm64", "linux", "nvidia")), (True, ""))


class HostRetryTest(unittest.TestCase):
    def test_host_facts_are_retried_until_info_answers(self):
        class Flaky:
            def __init__(self):
                self.info_ok = False
            def __call__(self, method, url, timeout=None):
                if url == "/info":
                    if not self.info_ok:
                        raise zoo.DockerError("info unavailable")
                    return 200, __import__("json").dumps({"NCPU": 4, "MemTotal": 8000000000}).encode()
                if url == "/containers/json?all=true":
                    return 200, b"[]"
                return 404, b"{}"
        flaky = Flaky()
        view = zoo.View(scr=None, mon=zoo.Monitor(zoo.Docker(flaky)), interval=1.0, clock=lambda: 0.0)
        view.host = zoo.host_facts(view.mon._docker)   # start: /info fails -> None (as interactive() would)
        self.assertIsNone(view.host)
        view.tick(1.0)                                  # still failing
        self.assertIsNone(view.host)
        flaky.info_ok = True
        view.tick(2.0)                                  # now /info answers: host facts appear
        self.assertEqual(view.host, (4, 8000000000))


class FirstMatchTest(unittest.TestCase):
    NAMES = ["codemonkey", "claude", "minion", "kiro", "cuda-comfy"]

    def test_prefix_match_first_or_minus_one(self):
        fm = zoo.first_match
        self.assertEqual(fm(self.NAMES, "k"), 3)      # kiro (not the 'k' inside codemonkey)
        self.assertEqual(fm(self.NAMES, "cu"), 4)     # cuda-comfy
        self.assertEqual(fm(self.NAMES, "co"), 0)     # codemonkey
        self.assertEqual(fm(self.NAMES, "cl"), 1)     # claude
        self.assertEqual(fm(self.NAMES, "m"), 2)      # minion
        self.assertEqual(fm(self.NAMES, "K"), 3)      # case-insensitive
        self.assertEqual(fm(self.NAMES, ""), 0)       # empty: the first
        self.assertEqual(fm(self.NAMES, "z"), -1)     # no match
        self.assertEqual(fm([], "x"), -1)


class QuitAndReapTest(unittest.TestCase):
    def test_detach_on_quit_only_with_other_windows(self):
        self.assertFalse(zoo.detach_on_quit(1))   # only the list: exit cleanly
        self.assertFalse(zoo.detach_on_quit(0))
        self.assertTrue(zoo.detach_on_quit(2))    # other windows: detach first
        self.assertTrue(zoo.detach_on_quit(5))

    def test_stale_sessions_needs_the_marker_not_just_the_name(self):
        out = ("zoo-100 0 1 1\n"    # marked, detached, only the list -> stale
               "zoo-200 1 1 1\n"    # attached -> not stale
               "zoo-300 0 3 1\n"    # has launched windows -> not stale
               "zoo-me 0 1 1\n"     # this instance -> never
               "zoo-user 0 1\n"     # zoo-named but UNMARKED (empty field dropped) -> not zoo's
               "work 0 1 1\n")      # marked?! but not this run's concern; name still eligible only via marker
        self.assertEqual(zoo.stale_sessions(out, "zoo-me"), ["zoo-100", "work"])
        # The point: an unmarked zoo-<...> session is never reaped.
        self.assertNotIn("zoo-user", zoo.stale_sessions(out, "zoo-me"))
        self.assertEqual(zoo.stale_sessions("", "zoo-me"), [])

    def test_tmux_reap_kills_only_marked_stale_sessions(self):
        calls = []
        def runner(argv, **kw):
            import subprocess as _sp
            calls.append(argv[1:])
            if argv[1] == "list-sessions":
                return _sp.CompletedProcess(argv, 0,
                    "zoo-1 0 1 1\nzoo-2 1 1 1\nzoo-user 0 1\nzoo-me 0 1 1\n", "")
            return _sp.CompletedProcess(argv, 0, "", "")
        zoo.Tmux("/usr/bin/tmux", session="zoo-me", runner=runner).reap()
        kills = [c for c in calls if c and c[0] == "kill-session"]
        self.assertEqual(kills, [["kill-session", "-t", "zoo-1"]])   # marked+stale only; not zoo-user (unmarked)

    def test_tmux_mark_sets_the_ownership_option(self):
        calls = []
        def runner(argv, **kw):
            import subprocess as _sp
            calls.append(argv[1:]); return _sp.CompletedProcess(argv, 0, "", "")
        zoo.Tmux("/usr/bin/tmux", session="zoo-me", runner=runner).mark()
        self.assertIn(["set-option", "-t", "zoo-me", "@zoo", "1"], calls)

    def test_view_quit_detaches_only_with_other_windows(self):
        class FakeTmux:
            def __init__(self, wins):
                self._wins = wins
                self.detached = False
            def windows(self):
                return self._wins
            def detach(self):
                self.detached = True
        one = FakeTmux([("0", "zoo")])
        v = zoo.View(scr=None, mon=zoo.Monitor(zoo.Docker(FakeDaemon())), interval=1.0, clock=lambda: 0.0, tmux=one)
        self.assertEqual(v._quit(), "quit")
        self.assertFalse(one.detached)                 # only the list: no detach
        many = FakeTmux([("0", "zoo"), ("1", "attach-evoc")])
        v2 = zoo.View(scr=None, mon=zoo.Monitor(zoo.Docker(FakeDaemon())), interval=1.0, clock=lambda: 0.0, tmux=many)
        self.assertEqual(v2._quit(), "quit")
        self.assertTrue(many.detached)                 # other windows: detached first


class StyleTokenTest(unittest.TestCase):
    def test_token_by_state_and_selection(self):
        self.assertEqual(zoo.style_token(zoo.Figures(zoo.LIVE), False), "running")
        self.assertEqual(zoo.style_token(zoo.Figures(zoo.STOPPED), False), "stopped")
        self.assertEqual(zoo.style_token(zoo.Figures(zoo.STALE), False), "stale")
        self.assertEqual(zoo.style_token(zoo.Figures(zoo.PENDING), False), "pending")
        self.assertEqual(zoo.style_token(None, False), "stopped")          # no figures yet: dim
        self.assertEqual(zoo.style_token(zoo.Figures(zoo.LIVE), True), "selected")  # selection wins


class LayoutTest(unittest.TestCase):
    def figures(self):
        return {
            SESSION_OLD: zoo.Figures(zoo.LIVE, cpu=12.34, mem_used=1_803_538_432, mem_limit=33_596_223_488, pids=68),
            SESSION_NEW: zoo.Figures(zoo.PENDING, mem_used=1_000, mem_limit=2_048, pids=3),
            SESSION_STOPPED: zoo.Figures(zoo.STOPPED),
            FOREGROUND: zoo.Figures(zoo.STALE, mem_used=1_000, mem_limit=2_048, pids=3, error="x"),
        }

    def test_every_state_reads_differently(self):
        cells = {r.name: zoo._cells(r, self.figures()[r.id]) for r in zoo.rows_from_listing(fixture_listing())}
        self.assertEqual(cells["evoc"][4:], ("12.3", "1.7G/31.3G", "68"))        # live
        self.assertEqual(cells["scratch"][4:], ("...", "1000B/2.0K", "3"))       # pending: not 0.0
        self.assertEqual(cells["build"][4:], ("-", "-", "-"))                    # stopped
        self.assertEqual(cells["wonderful_kirch"][4:], ("stale", "1000B/2.0K?", "3?"))  # stale

    def test_frame_has_a_header_and_one_line_per_row(self):
        lines = zoo.layout(zoo.rows_from_listing(fixture_listing()), self.figures(), 120)
        self.assertEqual(len(lines), 5)
        self.assertEqual(lines[0].split(), list(zoo.COLUMNS))
        self.assertIn("evoc", lines[2])

    def test_frame_never_exceeds_the_width(self):
        rows = zoo.rows_from_listing(fixture_listing())
        for width in (120, 60, 40, 20):
            for line in zoo.layout(rows, self.figures(), width):
                self.assertLessEqual(len(line), width, f"width {width}: {line!r}")
        narrow = zoo.layout(rows, self.figures(), 40)
        self.assertIn("~", "".join(narrow))   # something was visibly truncated, not dropped
        self.assertTrue(any("evoc" in line for line in narrow))

    def test_human_bytes(self):
        self.assertEqual(zoo.human_bytes(0), "0B")
        self.assertEqual(zoo.human_bytes(1023), "1023B")
        self.assertEqual(zoo.human_bytes(1536), "1.5K")
        self.assertEqual(zoo.human_bytes(31_290_000_000), "29.1G")


# --------------------------------------------------------------------------- socket + cli


class NoDaemonTest(unittest.TestCase):
    """With no docker socket, zoo must say so on the user's terminal. The re-exec is what makes
    this subtle: a message printed after the tmux handoff dies with the window that exits."""

    def run_main(self, environ, argv=()):
        calls = []

        class _Stdin(io.StringIO):
            def isatty(self_inner):
                return True
        out, err = io.StringIO(), io.StringIO()
        rc = zoo.main(list(argv), stdin=_Stdin(), stdout=out, stderr=err, environ=environ,
                      sleep=lambda s: None, exec_fn=lambda f, a: calls.append(f), prog="/opt/zoo")
        return rc, out.getvalue(), err.getvalue(), calls

    def test_missing_socket_reports_and_never_hands_off_to_tmux(self):
        rc, out, err, calls = self.run_main({"ZOO_TMUX": "/x/tmux", "TERM": "xterm",
                                             "DOCKER_HOST": "unix:///nonexistent/d.sock"})
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("docker is either not installed or not running", err)
        self.assertEqual(calls, [])   # the fix: no re-exec, so the message reaches the terminal

    def test_a_present_socket_is_not_in_the_way(self):
        # Negative control: with a socket there, the check passes and the normal handoff happens.
        with tempfile.TemporaryDirectory() as tmp:
            sock = pathlib.Path(tmp) / "docker.sock"
            sock.touch()
            rc, out, err, calls = self.run_main({"ZOO_TMUX": "/x/tmux", "TERM": "xterm",
                                                 "DOCKER_HOST": f"unix://{sock}"})
        self.assertEqual(calls, ["/x/tmux"])
        self.assertEqual(err, "")

    def test_a_non_unix_docker_host_still_refuses_with_its_own_reason(self):
        rc, out, err, calls = self.run_main({"ZOO_TMUX": "/x/tmux", "TERM": "xterm",
                                             "DOCKER_HOST": "tcp://1.2.3.4:2375"})
        self.assertEqual(rc, 1)
        self.assertIn("unix socket", err)             # a config mistake, not a missing daemon
        self.assertNotIn("not installed", err)
        self.assertEqual(calls, [])


class SocketPathTest(unittest.TestCase):
    def test_docker_host_unix_wins(self):
        self.assertEqual(zoo.socket_path({"DOCKER_HOST": "unix:///tmp/d.sock"}, exists=lambda p: False),
                         "/tmp/d.sock")

    def test_docker_host_tcp_is_refused(self):
        with self.assertRaises(zoo.DockerError):
            zoo.socket_path({"DOCKER_HOST": "tcp://1.2.3.4:2375"}, exists=lambda p: True)

    def test_first_existing_default_is_used(self):
        env = {"HOME": "/Users/x"}
        self.assertEqual(zoo.socket_path(env, exists=lambda p: p == "/Users/x/.docker/run/docker.sock"),
                         "/Users/x/.docker/run/docker.sock")
        self.assertEqual(zoo.socket_path(env, exists=lambda p: True), "/var/run/docker.sock")

    def test_no_socket_is_an_error(self):
        with self.assertRaises(zoo.DockerError):
            zoo.socket_path({"HOME": "/h"}, exists=lambda p: False)


class OnceTest(unittest.TestCase):
    def run_main(self, argv, fake):
        out, err = io.StringIO(), io.StringIO()
        # exec_fn is a no-op: --once must never auto-wrap, and if a regression made it, the suite
        # should fail here rather than replace the test runner with a real tmux.
        rc = zoo.main(argv, stdout=out, stderr=err, environ={}, transport=fake, sleep=lambda s: None,
                      exec_fn=lambda *a: None)
        return rc, out.getvalue(), err.getvalue()

    def test_once_prints_a_frame_with_real_cpu(self):
        fake = FakeDaemon(stats={SESSION_OLD: moving(), SESSION_NEW: moving(), FOREGROUND: moving()})
        rc, out, err = self.run_main(["--once", "--width", "100"], fake)
        self.assertEqual((rc, err), (0, ""))
        lines = out.splitlines()
        self.assertEqual(lines[0].split(), list(zoo.COLUMNS))
        evoc = next(l for l in lines if "evoc" in l)
        self.assertIn("40.0", evoc)          # 100/1000 * 4 cpus: a delta, not "..."
        self.assertNotIn("...", evoc)
        self.assertEqual(len(fake.stats_requested_for()), 6)   # two readings each

    def test_once_distinguishes_failure_from_nothing(self):
        fake = FakeDaemon(containers=[])
        rc, out, err = self.run_main(["--once"], fake)
        self.assertEqual((rc, out, err), (0, "No primates.\n", ""))
        fake.down = True
        rc, out, err = self.run_main(["--once"], fake)
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("zoo: cannot list containers", err)

    def test_no_socket_is_reported_not_traced(self):
        # Now caught by the startup check rather than by the first listing: same contract, a
        # readable line and a clean exit, never a traceback.
        out, err = io.StringIO(), io.StringIO()
        rc = zoo.main(["--once"], stdout=out, stderr=err, environ={"DOCKER_HOST": "unix:///nonexistent/zoo.sock"},
                      exec_fn=lambda *a: None)
        self.assertEqual((rc, out.getvalue()), (1, ""))
        self.assertIn("docker is either not installed or not running", err.getvalue())
        self.assertIn("/nonexistent/zoo.sock", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def test_interval_has_a_floor(self):
        rc, out, err = self.run_main(["-i", "0.01", "--once"], FakeDaemon())
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("--interval", err)


class InteractiveRefusalTest(unittest.TestCase):
    """The curses view itself is exercised through a pty in test_zoo_tty.py; here only the two
    refusals that must happen before curses is touched (spec req 28: TERM set and unset)."""

    def run_main(self, environ):
        # These test the refusals AFTER auto-wrap, i.e. the re-exec running as window 0: --in-tmux
        # (with TMUX set) reaches interactive without wrapping or refusing (T-F1).
        environ = {"TMUX": "/tmp/tmux-1000/default,1,0", **environ}
        out, err = io.StringIO(), io.StringIO()
        rc = zoo.main(["--in-tmux"], stdin=io.StringIO(), stdout=out, stderr=err, environ=environ,
                      transport=FakeDaemon())
        return rc, out.getvalue(), err.getvalue()

    def test_no_term_is_refused_before_curses(self):
        rc, out, err = self.run_main({})
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("TERM is not set", err)

    def test_no_tty_is_refused_before_curses(self):
        rc, out, err = self.run_main({"TERM": "xterm-256color"})
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("needs a terminal", err)


class AutoWrapTest(unittest.TestCase):
    """main()'s auto-wrap: an interactive run outside tmux re-execs itself inside a tmux session.
    exec_fn is stubbed so the process is not actually replaced."""

    class FakeExec:
        def __init__(self):
            self.calls = []

        def __call__(self, file, argv):
            self.calls.append((file, argv))

    def run_main(self, argv, environ, stdin_tty=False, prog="/opt/zoo"):
        ex = self.FakeExec()

        class _Stdin(io.StringIO):
            def isatty(self_inner):
                return stdin_tty
        out, err = io.StringIO(), io.StringIO()
        rc = zoo.main(argv, stdin=_Stdin(), stdout=out, stderr=err, environ=environ,
                      transport=FakeDaemon(), sleep=lambda s: None, exec_fn=ex, prog=prog)
        return rc, out.getvalue(), err.getvalue(), ex

    def test_interactive_outside_tmux_reexecs_into_tmux(self):
        rc, out, err, ex = self.run_main([], {"ZOO_TMUX": "/x/tmux"})
        self.assertEqual(len(ex.calls), 1)
        file, argv = ex.calls[0]
        self.assertEqual(file, "/x/tmux")
        self.assertEqual(argv[:3], ["/x/tmux", "new-session", "-s"])
        self.assertTrue(argv[3].startswith("zoo-"))   # a unique per-launch session, not shared "zoo"
        self.assertNotIn("-A", argv)
        self.assertIn("--in-tmux", argv[-1])
        self.assertIn("/opt/zoo", argv[-1])   # re-execs THIS zoo (prog), not a bare name

    def test_the_users_args_ride_into_the_reexec(self):
        rc, out, err, ex = self.run_main(["-i", "5"], {"ZOO_TMUX": "/x/tmux"})
        self.assertIn("-i 5", ex.calls[0][1][-1])

    def test_the_reexec_resolves_a_relative_prog_to_absolute(self):
        # main() must resolve_prog() the program before the re-exec, or a `./bin/zoo` launch
        # cannot be found from the new tmux window (T-F5). A relative prog appears absolute here.
        rc, out, err, ex = self.run_main([], {"ZOO_TMUX": "/x/tmux"}, prog="rel/zoo")
        import shlex as _shlex
        first = _shlex.split(ex.calls[0][1][-1])[0]   # argv0 of the re-exec command
        self.assertTrue(os.path.isabs(first), f"re-exec prog not absolute: {first!r}")
        self.assertTrue(first.endswith("/rel/zoo"))

    def test_already_in_tmux_refuses_rather_than_wrapping_or_running(self):
        rc, out, err, ex = self.run_main([], {"ZOO_TMUX": "/x/tmux", "TMUX": "/tmp/t,1,0", "TERM": "xterm"})
        self.assertEqual((rc, ex.calls), (1, []))       # neither wrapped nor ran interactive
        self.assertIn("already inside tmux", err)

    def test_the_in_tmux_reexec_is_exempt_even_with_tmux_set(self):
        # The re-exec runs as window 0 with TMUX set; it must NOT refuse or re-wrap, but proceed.
        rc, out, err, ex = self.run_main(["--in-tmux"], {"ZOO_TMUX": "/x/tmux", "TMUX": "/tmp/t,1,0", "TERM": "xterm"})
        self.assertEqual(ex.calls, [])
        self.assertNotIn("already inside tmux", err)
        self.assertIn("needs a terminal", err)          # fell through to interactive (non-tty stdin)

    def test_once_does_not_wrap(self):
        rc, out, err, ex = self.run_main(["--once", "--width", "80"], {})
        self.assertEqual(ex.calls, [])
        self.assertEqual(rc, 0)

    def test_no_tmux_available_is_a_hard_error_not_a_wrap(self):
        rc, out, err, ex = self.run_main([], {"PATH": "/nonexistent-zoo-dir"})
        self.assertEqual(rc, 1)
        self.assertIn("needs tmux", err)
        self.assertEqual(ex.calls, [])


class RefuseAndProgTest(unittest.TestCase):
    def test_refuse_reason(self):
        # Interactive, inside tmux, not the re-exec: refuse.
        self.assertIn("already inside tmux", zoo.refuse_reason(False, False, {"TMUX": "x"}))
        # Outside tmux: wrap, do not refuse.
        self.assertEqual(zoo.refuse_reason(False, False, {}), "")
        # The re-exec and --once are exempt even inside tmux.
        self.assertEqual(zoo.refuse_reason(False, True, {"TMUX": "x"}), "")
        self.assertEqual(zoo.refuse_reason(True, False, {"TMUX": "x"}), "")

    def test_resolve_prog(self):
        self.assertEqual(zoo.resolve_prog("/usr/local/bin/zoo"), "/usr/local/bin/zoo")   # absolute kept
        self.assertEqual(zoo.resolve_prog("zoo", which=lambda n: "/found/zoo"), "/found/zoo")  # bare -> PATH
        self.assertEqual(zoo.resolve_prog("zoo", which=lambda n: None), "zoo")           # not on PATH: unchanged
        rel = zoo.resolve_prog("./bin/zoo")
        self.assertTrue(os.path.isabs(rel) and rel.endswith("/bin/zoo"))                 # relative -> absolute


class AgedTest(unittest.TestCase):
    def test_an_old_reading_is_shown_stale_even_if_nothing_failed(self):
        figs = {
            "fresh": zoo.Figures(zoo.LIVE, cpu=1.0, mem_used=1, mem_limit=2, pids=3, ok_at=99.0),
            "old": zoo.Figures(zoo.LIVE, cpu=1.0, mem_used=1, mem_limit=2, pids=3, ok_at=90.0),
            "pending-old": zoo.Figures(zoo.PENDING, mem_used=1, mem_limit=2, pids=3, ok_at=90.0),
            "stopped": zoo.Figures(zoo.STOPPED),
        }
        shown = zoo.aged(figs, now=100.0, stale_after=4.0)
        self.assertEqual(shown["fresh"].state, zoo.LIVE)
        self.assertEqual(shown["old"].state, zoo.STALE)
        self.assertEqual((shown["old"].mem_used, shown["old"].pids), (1, 3))   # numbers kept
        self.assertIn("10s ago", shown["old"].error)
        self.assertEqual(shown["pending-old"].state, zoo.STALE)
        self.assertEqual(shown["stopped"].state, zoo.STOPPED)
        self.assertEqual(figs["old"].state, zoo.LIVE)   # the monitor's own record is untouched

    def test_title_drops_optional_parts_before_the_row_indicator(self):
        full = zoo.title_text(40, 0, 21, 0.2, 3.0, 120)
        self.assertEqual(full, "zoo  40 primates  rows 1-21 of 40  refresh 0.2s  stats 3s ago")
        self.assertEqual(zoo.title_text(40, 0, 21, 0.2, 3.0, 50), "zoo  40 primates  rows 1-21 of 40  refresh 0.2s")
        self.assertEqual(zoo.title_text(40, 0, 21, 0.2, 3.0, 40), "zoo  40 primates  rows 1-21 of 40")
        self.assertEqual(zoo.title_text(40, 19, 21, 0.2, 3.0, 20), "zoo  40 primates  rows 20-40 of 40")  # never dropped
        self.assertEqual(zoo.title_text(1, 0, 21, 2.0, None, 80), "zoo  1 primate  refresh 2s")
        self.assertEqual(zoo.title_text(0, 0, 21, 2.0, None, 80), "zoo  0 primates  refresh 2s")

    def test_stats_age_is_the_newest_reading_or_none(self):
        self.assertIsNone(zoo.stats_age({}, 100.0))
        self.assertIsNone(zoo.stats_age({"a": zoo.Figures(zoo.STOPPED)}, 100.0))
        figs = {"a": zoo.Figures(zoo.LIVE, ok_at=90.0), "b": zoo.Figures(zoo.LIVE, ok_at=97.0)}
        self.assertEqual(zoo.stats_age(figs, 100.0), 3.0)
        self.assertEqual(zoo.stats_age(figs, 96.5), 0.0)   # a reading newer than the clock is 0, not -0


class StyleAttrTest(unittest.TestCase):
    def test_names_map_to_distinct_composable_attributes(self):
        import curses
        self.assertEqual(zoo.style_attr("reverse"), curses.A_REVERSE)
        self.assertEqual(zoo.style_attr("bold"), curses.A_BOLD)
        self.assertEqual(zoo.style_attr("underline"), curses.A_UNDERLINE)
        self.assertEqual(zoo.style_attr("bold-underline"), curses.A_BOLD | curses.A_UNDERLINE)

    def test_unknown_name_falls_back_to_reverse(self):
        import curses
        self.assertEqual(zoo.style_attr("nonsense"), curses.A_REVERSE)

    def test_default_header_and_selection_are_distinct(self):
        # The reported bug: header and selected row were both A_REVERSE and looked identical.
        self.assertNotEqual(zoo.style_attr(zoo.Config().header), zoo.style_attr(zoo.Config().selected))

    def test_colour_names_map_to_curses_constants(self):
        import curses
        self.assertEqual(zoo.curses_color("green"), curses.COLOR_GREEN)
        self.assertEqual(zoo.curses_color("magenta"), curses.COLOR_MAGENTA)
        self.assertEqual(zoo.curses_color("default"), -1)
        self.assertEqual(zoo.curses_color("chartreuse"), -1)   # unknown -> terminal default


class _RecordingScr:
    """The minimum of a curses window that View.draw touches, recording each addnstr's (row, attr)
    so a test can assert which attribute a given screen row was drawn with."""
    def __init__(self, h=10, w=80):
        self.h, self.w = h, w
        self.puts = []   # list of (y, text, attr)

    def getmaxyx(self):
        return (self.h, self.w)

    def erase(self):
        self.puts.clear()

    def addnstr(self, y, x, text, n, attr=0):
        self.puts.append((y, text, attr))

    def addch(self, y, x, ch, attr=0):   # borders; content is asserted via addnstr
        pass

    def noutrefresh(self):
        pass


class _StubMon:
    def __init__(self, rows, figures):
        self.rows = rows
        self.figures = figures
        self.error = ""


class DrawAttrTest(unittest.TestCase):
    """Hermetic View.draw: the VT100 Screen in the tty suite strips attributes, so the proof that
    the header and the selected row are drawn with *different* attributes lives here, on a fake
    screen that records them. Colour is forced off so the assertion is on the config-chosen
    attributes alone."""
    def _draw(self, cfg):
        import curses
        import unittest.mock as mock
        rows = [zoo.Row(id=cid("11"), kind=zoo.SESSION, name="alpha", image="claude",
                        running=True, status="Up 1 min"),
                zoo.Row(id=cid("22"), kind=zoo.PRIMATE, name="beta", image="minion",
                        running=True, status="Up 2 min")]
        figures = {rows[0].id: zoo.Figures(zoo.LIVE, ok_at=100.0),
                   rows[1].id: zoo.Figures(zoo.LIVE, ok_at=100.0)}
        scr = _RecordingScr()
        view = zoo.View(scr, _StubMon(rows, figures), 2.0, clock=lambda: 100.0, cfg=cfg)
        with mock.patch.object(curses, "has_colors", return_value=False), \
             mock.patch.object(curses, "doupdate", lambda: None):
            view._init_style()
            view.sel = 0
            view.selected_id = rows[0].id
            view.draw(100.0)
        return view, scr

    def test_header_row_uses_the_configured_header_attr(self):
        cfg = zoo.Config()
        view, scr = self._draw(cfg)
        header = [attr for (y, _t, attr) in scr.puts if y == 1]
        self.assertEqual(header, [zoo.style_attr(cfg.header)])

    def test_selected_row_uses_the_configured_selection_attr_and_differs_from_header(self):
        cfg = zoo.Config()
        view, scr = self._draw(cfg)
        # Rows are drawn starting at screen row 3; sel=0 is the first, so screen row 3.
        selected = [attr for (y, _t, attr) in scr.puts if y == 3]
        self.assertEqual(selected, [zoo.style_attr(cfg.selected)])
        self.assertNotEqual(zoo.style_attr(cfg.header), zoo.style_attr(cfg.selected))

    def test_config_drives_both_styles(self):
        cfg = zoo.Config(header="reverse", selected="bold")
        view, scr = self._draw(cfg)
        header = next(attr for (y, _t, attr) in scr.puts if y == 1)
        selected = next(attr for (y, _t, attr) in scr.puts if y == 3)
        self.assertEqual(header, zoo.style_attr("reverse"))
        self.assertEqual(selected, zoo.style_attr("bold"))


class InitStyleColourTest(unittest.TestCase):
    """The coloured path: with colour available, the config's running/stale/pending names must
    reach init_pair (DrawAttrTest forces colour off, so it cannot cover this). curses colour calls
    are stubbed so no real screen is needed."""
    def _init(self, cfg):
        import curses
        import unittest.mock as mock
        calls = []
        view = zoo.View(_RecordingScr(), _StubMon([], {}), 2.0, clock=lambda: 0.0, cfg=cfg)
        with mock.patch.object(curses, "has_colors", return_value=True), \
             mock.patch.object(curses, "start_color", lambda: None), \
             mock.patch.object(curses, "use_default_colors", lambda: None), \
             mock.patch.object(curses, "init_pair", lambda i, f, b: calls.append((i, f, b))), \
             mock.patch.object(curses, "color_pair", lambda i: 1000 + i):
            view._init_style()
        return view, calls

    def test_config_colour_names_reach_init_pair_in_order(self):
        import curses
        cfg = zoo.Config(running="red", stale="blue", pending="white")
        view, calls = self._init(cfg)
        self.assertEqual(calls, [(1, curses.COLOR_RED, -1),
                                 (2, curses.COLOR_BLUE, -1),
                                 (3, curses.COLOR_WHITE, -1)])
        self.assertEqual((view._style["running"], view._style["stale"], view._style["pending"]),
                         (1001, 1002, 1003))

    def test_running_row_drawn_with_its_colour_pair_when_not_selected(self):
        import curses
        import unittest.mock as mock
        cfg = zoo.Config(running="red")
        rows = [zoo.Row(id=cid("11"), kind=zoo.PRIMATE, name="a", image="minion",
                        running=True, status="Up"),
                zoo.Row(id=cid("22"), kind=zoo.PRIMATE, name="b", image="minion",
                        running=True, status="Up")]
        figures = {rows[0].id: zoo.Figures(zoo.LIVE, ok_at=100.0),
                   rows[1].id: zoo.Figures(zoo.LIVE, ok_at=100.0)}
        scr = _RecordingScr()
        view = zoo.View(scr, _StubMon(rows, figures), 2.0, clock=lambda: 100.0, cfg=cfg)
        with mock.patch.object(curses, "has_colors", return_value=True), \
             mock.patch.object(curses, "start_color", lambda: None), \
             mock.patch.object(curses, "use_default_colors", lambda: None), \
             mock.patch.object(curses, "init_pair", lambda *a: None), \
             mock.patch.object(curses, "color_pair", lambda i: 1000 + i), \
             mock.patch.object(curses, "doupdate", lambda: None):
            view._init_style()
            view.sel, view.selected_id = 0, rows[0].id
            view.draw(100.0)
        # sel=0 is the selected row (screen row 3); the other running row is row 4.
        row4 = next(attr for (y, _t, attr) in scr.puts if y == 4)
        self.assertEqual(row4, 1001)   # color_pair(1) == running


class CycleSettingTest(unittest.TestCase):
    def test_interval_steps_by_half_and_clamps_both_ends(self):
        self.assertEqual(zoo.cycle_setting(zoo.Config(interval=2.0), "interval", 1).interval, 2.5)
        self.assertEqual(zoo.cycle_setting(zoo.Config(interval=2.0), "interval", -1).interval, 1.5)
        self.assertEqual(
            zoo.cycle_setting(zoo.Config(interval=zoo.MAX_INTERVAL), "interval", 1).interval,
            zoo.MAX_INTERVAL)
        self.assertEqual(
            zoo.cycle_setting(zoo.Config(interval=zoo.MIN_INTERVAL), "interval", -1).interval,
            zoo.MIN_INTERVAL)

    def test_enum_fields_wrap_both_directions(self):
        for field, choices in (("header", zoo.HEADER_STYLES),
                               ("selected", zoo.SELECT_STYLES),
                               ("running", zoo.COLOR_NAMES)):
            at_first = zoo.replace(zoo.Config(), **{field: choices[0]})
            self.assertEqual(getattr(zoo.cycle_setting(at_first, field, -1), field), choices[-1])
            at_last = zoo.replace(zoo.Config(), **{field: choices[-1]})
            self.assertEqual(getattr(zoo.cycle_setting(at_last, field, 1), field), choices[0])

    def test_off_list_value_resets_to_first_choice(self):
        cfg = zoo.replace(zoo.Config(), running="octarine")
        self.assertEqual(zoo.cycle_setting(cfg, "running", 1).running, zoo.COLOR_NAMES[0])

    def test_only_the_named_field_changes(self):
        cfg = zoo.Config()
        out = zoo.cycle_setting(cfg, "stale", 1)
        self.assertEqual(zoo.replace(out, stale=cfg.stale), cfg)

    def test_setting_display_gives_interval_a_unit(self):
        self.assertEqual(zoo.setting_display(zoo.Config(interval=2.0), "interval"), "2s")
        self.assertEqual(zoo.setting_display(zoo.Config(running="red"), "running"), "red")

    def test_fields_cover_every_editable_config_field(self):
        # A new Config field must be added to SETTING_FIELDS or the screen silently omits it.
        import dataclasses
        self.assertEqual(set(zoo.SETTING_FIELDS), {f.name for f in dataclasses.fields(zoo.Config)})


class SettingsModalTest(unittest.TestCase):
    def _env(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        return {"ZOO_CONFIG": os.path.join(d, "cfg")}

    def _view(self, env, interval=2.0):
        return zoo.View(_RecordingScr(), _StubMon([], {}), interval, clock=lambda: 0.0,
                        cfg=zoo.Config(), environ=env)

    def test_comma_opens_seeding_from_the_live_interval(self):
        view = self._view(self._env(), interval=7.0)
        view.handle(ord(","), 0.0)
        self.assertIsNotNone(view.settings)
        self.assertEqual(view.settings["cfg"].interval, 7.0)
        self.assertEqual(view.settings["cursor"], 0)

    def test_esc_and_q_close_without_writing(self):
        import curses
        for closer in (27, ord("q")):
            env = self._env()
            view = self._view(env)
            view.handle(ord(","), 0.0)
            view.handle(curses.KEY_RIGHT, 0.0)   # make an edit that must NOT be persisted
            view.handle(closer, 0.0)
            self.assertIsNone(view.settings)
            self.assertFalse(os.path.exists(env["ZOO_CONFIG"]))
            self.assertEqual(view.cfg, zoo.Config())   # live config untouched

    def test_edit_then_save_writes_file_and_applies_live(self):
        import curses
        env = self._env()
        view = self._view(env)
        view.handle(ord(","), 0.0)
        view.handle(curses.KEY_RIGHT, 0.0)               # interval 2.0 -> 2.5
        for _ in range(3):
            view.handle(curses.KEY_DOWN, 0.0)            # cursor -> 'running'
        self.assertEqual(zoo.SETTING_FIELDS[view.settings["cursor"]], "running")
        before = view.settings["cfg"].running
        view.handle(curses.KEY_RIGHT, 0.0)
        after = view.settings["cfg"].running
        self.assertNotEqual(before, after)
        view.handle(ord("w"), 0.0)                       # save
        self.assertIsNone(view.settings)
        self.assertEqual(view.interval, 2.5)             # applied to the running loop
        self.assertEqual(view.cfg.running, after)
        loaded, warnings = zoo.load_config(env)
        self.assertEqual(warnings, [])
        self.assertEqual((loaded.interval, loaded.running), (2.5, after))

    def test_enter_also_saves(self):
        env = self._env()
        view = self._view(env)
        view.handle(ord(","), 0.0)
        view.handle(10, 0.0)                             # Enter
        self.assertIsNone(view.settings)
        self.assertTrue(os.path.exists(env["ZOO_CONFIG"]))

    def test_save_failure_keeps_the_screen_open(self):
        env = {"ZOO_CONFIG": "/nonexistent-dir-xyz/cfg"}
        view = self._view(env)
        view.handle(ord(","), 0.0)
        view.handle(ord("w"), 0.0)
        self.assertIsNotNone(view.settings)             # edits not lost


class ConfigParseTest(unittest.TestCase):
    def test_empty_and_comments_only_are_all_defaults(self):
        for text in ("", "   \n\n", "# just a comment\n#interval = 9\n"):
            cfg, warnings = zoo.parse_config(text)
            self.assertEqual(cfg, zoo.Config())
            self.assertEqual(warnings, [])

    def test_every_field_parses(self):
        text = ("interval = 5\nheader = bold\nselected = standout\n"
                "running = blue\nstale = magenta\npending = white\n")
        cfg, warnings = zoo.parse_config(text)
        self.assertEqual(warnings, [])
        self.assertEqual(cfg, zoo.Config(interval=5.0, header="bold", selected="standout",
                                         running="blue", stale="magenta", pending="white"))

    def test_keys_and_values_are_case_and_space_insensitive(self):
        cfg, warnings = zoo.parse_config("  RUNNING =  Green  \n\tHeader=Bold\n")
        self.assertEqual(warnings, [])
        self.assertEqual(cfg.running, "green")
        self.assertEqual(cfg.header, "bold")

    def test_last_assignment_of_a_key_wins(self):
        cfg, _ = zoo.parse_config("interval = 3\ninterval = 7\n")
        self.assertEqual(cfg.interval, 7.0)

    def test_bad_interval_falls_back_with_a_warning(self):
        cfg, warnings = zoo.parse_config("interval = soon\n")
        self.assertEqual(cfg.interval, zoo.Config().interval)   # default stands
        self.assertEqual(len(warnings), 1)
        self.assertIn("interval", warnings[0])

    def test_out_of_range_interval_both_ends(self):
        cfg_hi, w_hi = zoo.parse_config(f"interval = {zoo.MAX_INTERVAL + 100}\n")
        cfg_lo, w_lo = zoo.parse_config(f"interval = {zoo.MIN_INTERVAL / 2}\n")
        self.assertEqual(cfg_hi.interval, zoo.MAX_INTERVAL)
        self.assertEqual(cfg_lo.interval, zoo.MIN_INTERVAL)
        self.assertTrue(w_hi and w_lo)

    def test_unknown_key_warns_and_is_ignored(self):
        cfg, warnings = zoo.parse_config("colour_scheme = neon\n")
        self.assertEqual(cfg, zoo.Config())
        self.assertEqual(len(warnings), 1)
        self.assertIn("colour_scheme", warnings[0])

    def test_bad_enum_value_keeps_default_and_warns(self):
        cfg, warnings = zoo.parse_config("running = octarine\nselected = blink\n")
        self.assertEqual(cfg.running, zoo.Config().running)
        self.assertEqual(cfg.selected, zoo.Config().selected)
        self.assertEqual(len(warnings), 2)

    def test_line_without_equals_warns(self):
        cfg, warnings = zoo.parse_config("interval\n")
        self.assertEqual(cfg, zoo.Config())
        self.assertEqual(len(warnings), 1)
        self.assertIn("key = value", warnings[0])


class ConfigRoundTripTest(unittest.TestCase):
    def test_render_then_parse_is_identity_with_no_warnings(self):
        for cfg in (zoo.Config(),
                    zoo.Config(interval=0.5, header="reverse", selected="bold",
                               running="red", stale="cyan", pending="default"),
                    zoo.Config(interval=60.0)):
            parsed, warnings = zoo.parse_config(zoo.render_config(cfg))
            self.assertEqual(parsed, cfg)
            self.assertEqual(warnings, [])

    def test_rendered_file_documents_the_ranges(self):
        text = zoo.render_config(zoo.Config())
        self.assertIn("interval =", text)
        for name in zoo.COLOR_NAMES:
            if name == "green":
                self.assertIn(name, text)


class ConfigPathTest(unittest.TestCase):
    def test_zoo_config_seam_overrides_home(self):
        self.assertEqual(zoo.config_path({"ZOO_CONFIG": "/x/y.zoo", "HOME": "/home/me"}), "/x/y.zoo")

    def test_defaults_to_dot_zoo_in_home(self):
        self.assertEqual(zoo.config_path({"HOME": "/home/me"}), "/home/me/.zoo")


class ConfigLoadSaveTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.env = {"ZOO_CONFIG": os.path.join(self.dir, "cfg")}

    def test_missing_file_is_defaults_with_no_warning(self):
        cfg, warnings = zoo.load_config(self.env)
        self.assertEqual(cfg, zoo.Config())
        self.assertEqual(warnings, [])

    def test_save_then_load_round_trips(self):
        cfg = zoo.Config(interval=4.0, header="underline", selected="bold", running="red")
        path = zoo.save_config(cfg, self.env)
        self.assertEqual(path, self.env["ZOO_CONFIG"])
        loaded, warnings = zoo.load_config(self.env)
        self.assertEqual(loaded, cfg)
        self.assertEqual(warnings, [])

    def test_unreadable_file_falls_back_to_defaults_with_a_warning(self):
        def boom(*a, **k):
            raise OSError("nope")
        cfg, warnings = zoo.load_config(self.env, opener=boom)
        self.assertEqual(cfg, zoo.Config())
        self.assertEqual(len(warnings), 1)

    def test_save_is_atomic_a_failed_write_keeps_the_previous_file(self):
        # F2: a write that dies mid-stream must not corrupt the existing ~/.zoo.
        good = zoo.Config(interval=5.0, running="red")
        zoo.save_config(good, self.env)                     # a real, complete write first

        class _Boom:                                        # a file object that fails on write
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def write(self, *a):
                raise OSError("disk full")

        with self.assertRaises(OSError):
            zoo.save_config(zoo.Config(interval=10.0), self.env, opener=lambda *a, **k: _Boom())
        loaded, warnings = zoo.load_config(self.env)
        self.assertEqual(loaded, good)                      # untouched
        self.assertEqual(warnings, [])

    def test_save_is_atomic_a_failed_rename_keeps_the_previous_file(self):
        good = zoo.Config(interval=5.0)
        zoo.save_config(good, self.env)
        def boom_replace(src, dst):
            raise OSError("rename failed")
        with self.assertRaises(OSError):
            zoo.save_config(zoo.Config(interval=10.0), self.env, replacer=boom_replace)
        loaded, _ = zoo.load_config(self.env)
        self.assertEqual(loaded.interval, 5.0)              # untouched


class ResolveIntervalTest(unittest.TestCase):
    def test_cli_flag_wins_over_config(self):
        self.assertEqual(zoo.resolve_interval(5.0, zoo.Config(interval=2.0)), 5.0)

    def test_config_used_when_no_flag(self):
        self.assertEqual(zoo.resolve_interval(None, zoo.Config(interval=3.0)), 3.0)


class _FakeProc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


class UpdatesTest(unittest.TestCase):
    """The image-update check (parsing primate-pull --check), the u decision, and the row mark."""

    def _row(self, kind, image):
        return zoo.Row(id=cid("ee"), kind=kind, name="n", image=image, running=True, status="Up")

    def test_check_updates_parses_status_lines(self):
        calls = []
        def runner(argv, **kw):
            calls.append(argv)
            return _FakeProc(stdout="claude: update\ncodemonkey: current\nkiro: missing\nrust: local\nx: weird\n")
        out = zoo.check_updates(["claude", "codemonkey", "kiro", "rust", "x"], runner=runner, pp="pp")
        self.assertEqual(out, {"claude": "update", "codemonkey": "current", "kiro": "missing",
                               "rust": "local", "x": "unknown"})   # an unknown status word -> unknown
        self.assertEqual(calls, [["pp", "--check", "claude", "codemonkey", "kiro", "rust", "x"]])

    def test_check_updates_dedups_and_drops_placeholder_images(self):
        seen = []
        def runner(argv, **kw):
            seen.append(argv)
            return _FakeProc(stdout="claude: update\n")
        out = zoo.check_updates(["claude", "claude", "?", ""], runner=runner, pp="pp")
        self.assertEqual(out, {"claude": "update"})
        self.assertEqual(seen, [["pp", "--check", "claude"]])     # '?' and '' never reach primate-pull

    def test_check_updates_no_images_never_runs(self):
        def boom(argv, **kw):
            raise AssertionError("primate-pull must not run for no images")
        self.assertEqual(zoo.check_updates([], runner=boom), {})
        self.assertEqual(zoo.check_updates(["?", ""], runner=boom), {})

    def test_check_updates_failure_is_all_unknown(self):
        def oserr(argv, **kw):
            raise OSError("no primate-pull")
        self.assertEqual(zoo.check_updates(["a", "b"], runner=oserr, pp="pp"),
                         {"a": "unknown", "b": "unknown"})
        def tmo(argv, **kw):
            raise subprocess.TimeoutExpired("pp", 1)
        self.assertEqual(zoo.check_updates(["a"], runner=tmo, pp="pp"), {"a": "unknown"})

    def test_check_updates_missing_line_defaults_unknown(self):
        def runner(argv, **kw):
            return _FakeProc(stdout="claude: update\n")       # 'opencode' absent from the output
        out = zoo.check_updates(["claude", "opencode"], runner=runner, pp="pp")
        self.assertEqual(out, {"claude": "update", "opencode": "unknown"})

    def test_update_action_rolls_a_session_but_only_pulls_a_primate(self):
        self.assertEqual(zoo.update_action(self._row(zoo.SESSION, "claude"), {"claude": "update"}),
                         ("roll", "claude"))
        self.assertEqual(zoo.update_action(self._row(zoo.PRIMATE, "claude"), {"claude": "update"}),
                         ("pull", "claude"))

    def test_update_action_does_nothing_without_an_update(self):
        sess = self._row(zoo.SESSION, "claude")
        for st in ("current", "local", "missing", "unknown"):
            self.assertEqual(zoo.update_action(sess, {"claude": st})[0], "none")
        self.assertEqual(zoo.update_action(sess, {})[0], "none")        # no entry -> none
        self.assertEqual(zoo.update_action(None, {})[0], "none")        # nothing selected

    def test_cells_marks_only_an_updatable_image(self):
        sess = self._row(zoo.SESSION, "claude")
        self.assertIn(zoo.UPDATE_MARK, zoo._cells(sess, None, "", {"claude": "update"})[2])
        self.assertNotIn(zoo.UPDATE_MARK, zoo._cells(sess, None, "", {"claude": "current"})[2])
        self.assertNotIn(zoo.UPDATE_MARK, zoo._cells(sess, None, "", {})[2])

    def test_layout_renders_the_mark_in_the_row(self):
        sess = self._row(zoo.SESSION, "claude")
        marked = zoo.layout([sess], {}, 120, "", {"claude": "update"})
        self.assertTrue(any(zoo.UPDATE_MARK.strip() in ln for ln in marked[1:]))
        plain = zoo.layout([sess], {}, 120, "", {"claude": "current"})
        self.assertFalse(any(zoo.UPDATE_MARK.strip() in ln for ln in plain[1:]))

    def test_workspace_mount_finds_the_bound_source(self):
        doc = {"Mounts": [{"Type": "bind", "Source": "/host/aws", "Destination": "/home/codemonkey/.aws"},
                          {"Type": "bind", "Source": "/host/proj", "Destination": "/home/codemonkey/workspace"}]}
        self.assertEqual(zoo.workspace_mount(doc), "/host/proj")   # the workspace bind, not another one
        self.assertIsNone(zoo.workspace_mount({"Mounts": [{"Source": "/x", "Destination": "/other"}]}))
        self.assertIsNone(zoo.workspace_mount({}))                 # --no-workspace: nothing to preserve


if __name__ == "__main__":
    unittest.main()
