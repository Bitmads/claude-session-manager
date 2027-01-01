"""Automatic hop: start the successor as a background session, then stop the current one."""
import importlib.machinery
import importlib.util
import io
import json
import signal
import subprocess
import os
import pathlib
import stat
import tempfile
import threading
import unittest
from contextlib import redirect_stdout, redirect_stderr

HERE = pathlib.Path(__file__).resolve().parent
_loader = importlib.machinery.SourceFileLoader("ccs_hop", str(HERE.parent / "cc-sessions"))
_spec = importlib.util.spec_from_loader("ccs_hop", _loader)
ccs = importlib.util.module_from_spec(_spec)
_loader.exec_module(ccs)

FAKE = """#!/bin/sh
printf '%s' "$*" | tr '\\n' '|' >> "$FAKE_LOG"; echo >> "$FAKE_LOG"
if [ "$1" = "--bg" ]; then echo "backgrounded · beef1234 · $3"; fi
if [ "$1" = "stop" ]; then echo "stopped $2"; fi
if [ "$1" = "agents" ]; then cat "$FAKE_AGENTS"; fi
"""


TASKS_FLAG = '--settings {"env": {"CLAUDE_CODE_TASK_LIST_ID": "csm-SET-7-2"}}'


class AutoHop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = pathlib.Path(self.tmp.name)
        bin_dir = t / "bin"
        bin_dir.mkdir()
        fake = bin_dir / "claude"
        fake.write_text(FAKE)
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        self.log = t / "calls.log"
        self.old_env = dict(os.environ)
        os.environ["PATH"] = f"{bin_dir}:{os.environ['PATH']}"
        os.environ["FAKE_LOG"] = str(self.log)
        os.environ["CLAUDE_CODE_SESSION_ID"] = "abcdef12-0000-0000-0000-000000000000"
        ccs.HOP_PENDING_DIR = str(t / "hop-pending")
        ccs.GRIND_DIR = str(t / "grind")
        self.match = {"title": "SET-7/2.003: Saves", "session_id": "abcdef12-0000-0000-0000-000000000000",
                      "transcript": "/x/abcdef12.jsonl", "cwd": str(t)}

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old_env)
        self.tmp.cleanup()

    def run_hop(self, **kw):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            ccs._hop_session(self.match, background=True, **kw)
        return out.getvalue(), self.log.read_text().splitlines()

    def test_starts_successor_in_background_then_stops_itself(self):
        self.agents([{"id": "abcdef12", "kind": "background", "sessionId": self.match["session_id"],
                      "name": self.match["title"], "status": "idle"}])
        out, calls = self.run_hop(handoff=None)
        self.assertTrue(calls[0].startswith("--bg -n SET-7/2.004: Saves --permission-mode auto "
                                            + TASKS_FLAG + " ──── hop:"), calls[0])
        self.assertIn("Read the previous session transcript at /x/abcdef12.jsonl", calls[0])
        self.assertEqual(calls[-1], "stop abcdef12")
        self.assertIn("beef1234", out)

    def agents(self, rows):
        p = pathlib.Path(self.tmp.name) / "agents.json"
        p.write_text(json.dumps(rows))
        os.environ["FAKE_AGENTS"] = str(p)

    def test_background_session_ends_with_claude_stop(self):
        self.agents([{"id": "abcdef12", "kind": "background", "sessionId": self.match["session_id"],
                      "name": self.match["title"], "status": "idle"}])
        out, calls = self.run_hop()
        self.assertEqual(calls[-1], "stop abcdef12")

    def test_interactive_session_ends_with_sigterm(self):
        proc = subprocess.Popen(["sleep", "30"])
        self.agents([{"kind": "interactive", "sessionId": self.match["session_id"], "pid": proc.pid,
                      "name": self.match["title"], "status": "idle"}])
        out, calls = self.run_hop()
        self.assertEqual(proc.wait(timeout=5), -signal.SIGTERM)
        self.assertNotIn("stop abcdef12", calls)
        self.assertIn("csm attach SET-7/2", out)
        # the tab's shell (the claude process's parent) gets a marker: its zsh hook runs csm attach
        marker = pathlib.Path(ccs.HOP_PENDING_DIR, str(os.getpid()))
        self.assertEqual(marker.read_text().strip(), "SET-7/2")

    def test_hop_prompt_starts_with_a_visible_hop_line(self):
        _, calls = self.run_hop()
        self.assertRegex(calls[0], r"--permission-mode auto --settings \{.*\} ──── hop: SET-7/2\.003 → SET-7/2\.004 at \d\d:\d\d ────")

    def test_run_starts_a_chain_and_attaches_to_it(self):
        watched = []
        orig = ccs.cmd_attach
        ccs.cmd_attach = lambda prefix, wait=180, first=None: watched.append((prefix, first))
        try:
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(out):
                ccs.cmd_run(["SET-9/1.001: Long job", "Do the long job"])
        finally:
            ccs.cmd_attach = orig
        calls = self.log.read_text().splitlines()
        self.assertEqual(calls[0], '--bg -n SET-9/1.001: Long job --permission-mode auto '
                                   '--settings {"env": {"CLAUDE_CODE_TASK_LIST_ID": "csm-SET-9-1"}} Do the long job')
        self.assertEqual(watched, [("SET-9/1", "beef1234")])  # the started session, not the newest of SET-9/1

    def test_new_session_starts_in_background_and_is_attached(self):
        watched = []
        orig = ccs.cmd_attach
        ccs.cmd_attach = lambda prefix, wait=180, first=None: watched.append((prefix, first))
        try:
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(out):
                ccs._start_new("SET-9/2.001: New thing")
        finally:
            ccs.cmd_attach = orig
        self.assertEqual(self.log.read_text().splitlines()[0],
                         "--bg -n SET-9/2.001: New thing --permission-mode auto --settings {\"env\": {\"CLAUDE_CODE_TASK_LIST_ID\": \"csm-SET-9-2\"}}")
        self.assertEqual(watched, [("SET-9/2", "beef1234")])

    def test_new_session_in_foreground_when_asked(self):
        seen = []
        orig = ccs.os.execvp
        ccs.os.execvp = lambda f, a: seen.append(a)
        try:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                ccs._start_new("SET-9/2.001: New thing", foreground=True)
        finally:
            ccs.os.execvp = orig
        self.assertEqual(seen, [["claude", "-n", "SET-9/2.001: New thing", "--settings", '{"env": {"CLAUDE_CODE_TASK_LIST_ID": "csm-SET-9-2"}}']])

    def resume(self, agents):
        self.agents(agents)
        attached = []
        orig_scan, orig_attach = ccs.scan_transcripts, ccs.cmd_attach
        ccs.scan_transcripts = lambda: [self.match]
        ccs.cmd_attach = lambda prefix, wait=180, first=None: attached.append((prefix, first))
        out = io.StringIO()
        try:
            with redirect_stdout(out), redirect_stderr(out):
                try:
                    ccs.cmd_resume("SET-7")
                except SystemExit:
                    pass
        finally:
            ccs.scan_transcripts, ccs.cmd_attach = orig_scan, orig_attach
        calls = self.log.read_text().splitlines() if self.log.exists() else []
        return out.getvalue(), [c for c in calls if not c.startswith("agents")], attached

    def test_resume_an_ended_terminal_session_in_the_background_with_its_name(self):
        out, calls, attached = self.resume([])
        self.assertEqual(calls, [f"--bg --resume {self.match['session_id']} -n SET-7/2.003: Saves --permission-mode auto "
                                 + TASKS_FLAG])
        self.assertEqual(attached, [("SET-7/2", "beef1234")])

    def test_resume_a_stopped_background_session_without_flags(self):
        out, calls, attached = self.resume([{"id": "abcdef12", "kind": "background", "state": "stopped",
                                             "sessionId": self.match["session_id"], "name": self.match["title"]}])
        self.assertEqual(calls, [f"--bg --resume {self.match['session_id']}"])
        self.assertEqual(attached, [("SET-7/2", "beef1234")])  # the id `claude --bg` printed

    def test_resume_a_running_background_session_just_attaches(self):
        out, calls, attached = self.resume([{"id": "abcdef12", "kind": "background", "status": "idle",
                                             "sessionId": self.match["session_id"], "name": self.match["title"]}])
        self.assertEqual(calls, [])
        self.assertEqual(attached, [("SET-7/2", "abcdef12")])
        self.assertIn("→ finding SET-7", out)  # said at once: the transcript scan takes seconds

    def test_resume_refuses_a_session_still_open_in_a_terminal(self):
        out, calls, attached = self.resume([{"kind": "interactive", "status": "idle", "pid": 1,
                                             "sessionId": self.match["session_id"], "name": self.match["title"]}])
        self.assertEqual((calls, attached), ([], []))
        self.assertIn("/exit", out)

    def test_ticket_query_picks_the_newest_session_of_that_ticket(self):
        sessions = [
            {"session_id": "a", "title": "LAB-17/1.009: Monolith", "last_ts": "2026-12-30T10:00"},
            {"session_id": "b", "title": "LAB-170/1.020: Other", "last_ts": "2026-12-31T09:00"},
            {"session_id": "c", "title": "LAB-17/1.013: Monolith", "last_ts": "2026-12-31T03:00"},
            {"session_id": "d", "title": "LAB-17/1.012: Monolith", "last_ts": "2026-12-31T08:00"},
        ]
        self.assertEqual(ccs._find_hop_session(sessions, "LAB-17")["session_id"], "c")
        self.assertEqual(ccs._find_hop_session(sessions, "lab-17/1")["session_id"], "c")
        self.assertEqual(ccs._find_hop_session(sessions, "Monolith")["session_id"], "d")  # text: newest activity

    def test_hop_starts_in_the_folder_the_session_started_in(self):
        # a session that later worked in a subfolder must not move its successor there
        sub = pathlib.Path(self.match["cwd"], "apps", "mobile")
        sub.mkdir(parents=True)
        self.match.update(start_cwd=self.match["cwd"], cwd=str(sub))
        seen = []
        orig = ccs.subprocess.run
        ccs.subprocess.run = lambda cmd, **kw: (seen.append(kw.get("cwd")), orig(cmd, **kw))[1]
        try:
            self.run_hop()
        finally:
            ccs.subprocess.run = orig
        self.assertEqual(seen[0], self.match["start_cwd"])

    def test_hop_starts_in_the_worktree_the_session_isolated_into(self):
        # a background session in a main checkout moves into its ticket's worktree before its
        # first edit; its successor must start there (entering it by path stops at a prompt)
        t = pathlib.Path(self.tmp.name)
        repo, wt = t / "repo", t / "worktrees" / "repo" / "SET-7" / "2"
        run = lambda *a: subprocess.run(["git", *a], check=True, capture_output=True)
        run("init", "-q", "-b", "main", str(repo))
        run("-C", str(repo), "-c", "user.email=t@e", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "i")
        run("-C", str(repo), "worktree", "add", "-q", "-b", "SET-7/2", str(wt))
        self.match.update(start_cwd=str(repo), cwd=str(wt / "src"))
        (wt / "src").mkdir()
        seen = []
        orig = ccs.subprocess.run
        ccs.subprocess.run = lambda cmd, **kw: (seen.append((cmd[:2], kw.get("cwd"))), orig(cmd, **kw))[1]
        try:
            self.run_hop()
        finally:
            ccs.subprocess.run = orig
        self.assertIn((["claude", "--bg"], str(wt)), seen)
        # another repo's worktree, or none: the start folder as before
        self.assertEqual(ccs._hop_folder({"start_cwd": str(t), "cwd": str(wt)}), str(t))
        self.assertEqual(ccs._hop_folder({"start_cwd": str(repo), "cwd": str(repo / "x")}), str(repo))

    def test_a_chain_shares_one_task_list_and_the_first_hop_carries_the_old_one(self):
        # Peter 2026-12-31 17:02: the task list (Ctrl+T) got lost at every hop. Claude Code shares a
        # list through CLAUDE_CODE_TASK_LIST_ID; a background session ignores the caller's
        # environment (live test), so it goes in --settings
        tasks = pathlib.Path(self.tmp.name) / "tasks"
        old = tasks / "session-abcdef12"
        old.mkdir(parents=True)
        (old / "1.json").write_text('{"id": "1", "subject": "alpha", "status": "in_progress"}')
        orig = ccs.TASKS_DIR
        ccs.TASKS_DIR = tasks
        try:
            self.agents([])
            out, calls = self.run_hop()
            self.assertIn(TASKS_FLAG, calls[0])
            self.assertIn("TaskList", calls[0])  # the successor is told to pick the list up
            self.assertEqual(json.loads((tasks / "csm-SET-7-2" / "1.json").read_text())["subject"], "alpha")
            (old / "1.json").write_text('{"id": "1", "subject": "stale", "status": "pending"}')
            self.run_hop()  # the chain's own list is never overwritten
            self.assertEqual(json.loads((tasks / "csm-SET-7-2" / "1.json").read_text())["subject"], "alpha")
        finally:
            ccs.TASKS_DIR = orig
        self.assertEqual(ccs._task_flags("Fix the login page"), [])
        self.assertIn("csm-SET-7-2-pipeline", " ".join(ccs._task_flags("SET-7/2.003: x [qa]", "-pipeline")))

    def test_hop_and_resume_stop_clearly_when_the_folder_is_gone(self):
        self.match["start_cwd"] = self.match["cwd"] = "/nonexistent/worktrees/SET-7/2"
        with self.assertRaises(SystemExit):
            self.run_hop()
        self.assertFalse(self.log.exists())  # claude was never called
        out, calls, attached = self.resume([])
        self.assertIn("/nonexistent/worktrees/SET-7/2", out)
        self.assertEqual((calls, attached), ([], []))

    def test_run_refuses_a_title_without_ticket_phase_and_session(self):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            with self.assertRaises(SystemExit):
                ccs.cmd_run(["SET-9 Long job", "Do it"])
        self.assertFalse(self.log.exists())
        self.assertIn("TICKET/N.S: Title", out.getvalue())

    def test_mode_is_passed_through(self):
        self.agents([])
        _, calls = self.run_hop(mode="default")
        self.assertIn("--permission-mode default", calls[0])

    def test_hopping_another_session_does_not_stop_this_one(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "99999999-0000-0000-0000-000000000000"
        ccs._mark_grind("99999999", "SET-1", self.match["cwd"])
        self.agents([])
        _, calls = self.run_hop()
        self.assertEqual(len(calls), 1, calls)
        self.assertTrue(pathlib.Path(ccs.GRIND_DIR, "99999999.json").is_file())  # its own chain keeps grinding
        self.assertFalse(pathlib.Path(ccs.GRIND_DIR, "beef1234.json").exists())

    def test_newest_session_of_a_chain(self):
        agents = [
            {"id": "a1", "name": "SET-7/2.003: Saves", "state": "stopped"},
            {"id": "b2", "name": "SET-7/2.004: Saves", "status": "idle", "state": "done"},
            {"id": "c3", "name": "SET-8/1.001: Other", "status": "idle", "state": "done"},
        ]
        self.assertEqual(ccs._chain_head(agents, "SET-7")["id"], "b2")
        self.assertEqual(ccs._chain_head(agents, "SET-7/2")["id"], "b2")
        self.assertIsNone(ccs._chain_head(agents[:1], "SET-7"))

    def test_chain_head_skips_terminal_sessions(self):
        # an interactive session has no id: `claude attach` cannot open it
        agents = [{"id": "a1", "name": "SET-7/2.003: Saves", "status": "idle", "kind": "background"},
                  {"id": None, "name": "SET-7/2.004: Saves", "status": "idle", "kind": "interactive"}]
        self.assertEqual(ccs._chain_head(agents, "SET-7")["id"], "a1")


EXIT_LINE = json.dumps({"type": "user", "message": {"role": "user", "content":
                        "<command-name>/exit</command-name>\n  <command-message>exit</command-message>"}})

ATTACH_FAKE = """#!/bin/sh
printf '%s' "$*" | tr '\\n' '|' >> "$FAKE_LOG"; echo >> "$FAKE_LOG"
if [ "$1" = "agents" ]; then cat "$FAKE_AGENTS"; fi
if [ "$1" = "attach" ]; then
  if [ -n "$FAKE_NEXT_AGENTS" ] && [ "$2" = "a1" ]; then cp "$FAKE_NEXT_AGENTS" "$FAKE_AGENTS"; fi
  if [ -n "$FAKE_TYPE_EXIT" ]; then printf '%s\\n' "$FAKE_TYPE_EXIT" >> "$FAKE_TRANSCRIPT"; exec sleep 30; fi
fi
"""


class AttachExit(unittest.TestCase):
    """csm attach: /exit in the attached session ends it; detaching or a hop keep the old behavior."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = pathlib.Path(self.tmp.name)
        (t / "bin").mkdir()
        fake = t / "bin" / "claude"
        fake.write_text(ATTACH_FAKE)
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        self.log = t / "calls.log"
        self.old_env = dict(os.environ)
        self.old = (ccs.PROJECTS_DIR, ccs.SUCCESSOR_WAIT, ccs.ATTACH_POLL, ccs.EXIT_POLL, ccs.worktree_info)
        ccs.PROJECTS_DIR = t / "projects"
        ccs.SUCCESSOR_WAIT, ccs.ATTACH_POLL, ccs.EXIT_POLL = 0.3, 0.05, 0.05
        self.worktree = None
        ccs.worktree_info = lambda path: self.worktree
        self.transcript = ccs.PROJECTS_DIR / "-some-project" / "sid-a1.jsonl"
        self.transcript.parent.mkdir(parents=True)
        self.transcript.write_text(EXIT_LINE + "\n")  # an /exit from before this attach never counts
        os.environ.update(PATH=f"{t / 'bin'}:{os.environ['PATH']}", FAKE_LOG=str(self.log),
                          FAKE_TRANSCRIPT=str(self.transcript), FAKE_AGENTS=str(t / "agents.json"))
        self.agents(t / "agents.json", [self.row("a1", "SET-7/2.003: Saves")])

    def tearDown(self):
        (ccs.PROJECTS_DIR, ccs.SUCCESSOR_WAIT, ccs.ATTACH_POLL, ccs.EXIT_POLL, ccs.worktree_info) = self.old
        os.environ.clear()
        os.environ.update(self.old_env)
        self.tmp.cleanup()

    @staticmethod
    def row(short, name):
        return {"id": short, "sessionId": f"sid-{short}", "kind": "background", "status": "idle",
                "state": "done", "name": name, "cwd": "/somewhere"}

    @staticmethod
    def agents(path, rows):
        pathlib.Path(path).write_text(json.dumps(rows))

    def attach(self):
        out = io.StringIO()
        start = ccs.time.time()
        with redirect_stdout(out), redirect_stderr(out):
            ccs.cmd_attach("SET-7/2", wait=2)
        calls = [c for c in self.log.read_text().splitlines() if not c.startswith("agents")]
        return out.getvalue(), calls, ccs.time.time() - start

    def test_exit_stops_and_removes_the_session_and_returns_to_the_shell(self):
        os.environ["FAKE_TYPE_EXIT"] = EXIT_LINE
        out, calls, took = self.attach()
        self.assertEqual(calls, ["attach a1", "stop a1", "rm a1"])
        self.assertLess(took, 5)  # the agent view (sleep 30 here) was closed, not waited for
        self.assertIn("csm resume", out)

    def test_exit_in_a_worktree_session_only_stops_it(self):
        # `claude rm` deletes a session's worktree: never for a session that runs in one
        self.worktree = {"path": "/w", "main": "/m", "branch": "SET-7/2"}
        os.environ["FAKE_TYPE_EXIT"] = EXIT_LINE
        out, calls, _ = self.attach()
        self.assertEqual(calls, ["attach a1", "stop a1"])

    def test_exit_after_the_session_moved_into_a_worktree_only_stops_it(self):
        # the row still names the launch folder; the transcript shows the worktree it moved into
        with self.transcript.open("a") as f:
            f.write(json.dumps({"type": "user", "cwd": "/w/SET-7/2"}) + "\n")
        ccs.worktree_info = lambda path: {"path": "/w/SET-7/2", "main": "/m", "branch": "SET-7/2"} \
            if path == "/w/SET-7/2" else None
        os.environ["FAKE_TYPE_EXIT"] = EXIT_LINE
        out, calls, _ = self.attach()
        self.assertEqual(calls, ["attach a1", "stop a1"])

    def test_a_hop_out_of_a_worktree_the_session_moved_into_keeps_the_predecessor(self):
        with self.transcript.open("a") as f:
            f.write(json.dumps({"type": "user", "cwd": "/w/SET-7/2"}) + "\n")
        ccs.worktree_info = lambda path: {"path": "/w/SET-7/2", "main": "/m", "branch": "SET-7/2"} \
            if path == "/w/SET-7/2" else None
        nxt = pathlib.Path(self.tmp.name) / "next.json"
        self.agents(nxt, [dict(self.row("a1", "SET-7/2.003: Saves"), state="stopped", status=None),
                          self.row("b2", "SET-7/2.004: Saves")])
        os.environ["FAKE_NEXT_AGENTS"] = str(nxt)
        out, calls, _ = self.attach()
        self.assertEqual(calls, ["attach a1", "attach b2"])

    def test_tool_output_that_quotes_exit_does_not_end_the_session(self):
        os.environ["FAKE_TYPE_EXIT"] = json.dumps({"type": "user", "message": {"content": [
            {"type": "tool_result", "content": "<command-name>/exit</command-name>"}]}})
        self.agents(os.environ["FAKE_AGENTS"], [self.row("a1", "SET-7/2.003: Saves")])
        p = subprocess.Popen  # the fake attach sleeps: end it as the user would (leave the session)
        def popen(cmd, *a, **kw):
            proc = p(cmd, *a, **kw)
            threading.Timer(0.5, proc.terminate).start()
            return proc
        ccs.subprocess.Popen = popen
        try:
            out, calls, _ = self.attach()
        finally:
            ccs.subprocess.Popen = p
        self.assertEqual(calls, ["attach a1"])
        self.assertIn("keeps running", out)

    def test_leaving_without_exit_keeps_the_session_running(self):
        out, calls, _ = self.attach()
        self.assertEqual(calls, ["attach a1"])
        self.assertIn("keeps running", out)

    def test_a_hop_attaches_the_successor(self):
        nxt = pathlib.Path(self.tmp.name) / "next.json"
        self.agents(nxt, [dict(self.row("a1", "SET-7/2.003: Saves"), state="stopped", status=None),
                          self.row("b2", "SET-7/2.004: Saves")])
        os.environ["FAKE_NEXT_AGENTS"] = str(nxt)
        titles = []
        orig = ccs._set_tab_title
        ccs._set_tab_title = titles.append
        try:
            out, calls, _ = self.attach()
        finally:
            ccs._set_tab_title = orig
        # the hopped-away session leaves `claude agents` once its successor runs
        self.assertEqual(calls, ["attach a1", "rm a1", "attach b2"])
        # the tab is named after each session as it is attached (claude attach blanks it at a hop)
        self.assertEqual(titles, ["SET-7/2.003: Saves", "SET-7/2.004: Saves"])

    def test_a_hop_in_a_worktree_keeps_the_stopped_predecessor(self):
        # `claude rm` deletes a session's worktree: never for a session that runs in one
        self.worktree = {"path": "/w", "main": "/m", "branch": "SET-7/2"}
        nxt = pathlib.Path(self.tmp.name) / "next.json"
        self.agents(nxt, [dict(self.row("a1", "SET-7/2.003: Saves"), state="stopped", status=None),
                          self.row("b2", "SET-7/2.004: Saves")])
        os.environ["FAKE_NEXT_AGENTS"] = str(nxt)
        out, calls, _ = self.attach()
        self.assertEqual(calls, ["attach a1", "attach b2"])

    def test_attach_opens_the_given_session_not_the_newest_of_the_chain(self):
        # csm resume / new / run pass the session they started: a higher one may run too
        self.agents(os.environ["FAKE_AGENTS"], [self.row("a1", "SET-7/2.003: Saves"),
                                                self.row("c3", "SET-7/2.009: Saves")])
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            ccs.cmd_attach("SET-7/2", wait=2, first="a1")
        calls = [c for c in self.log.read_text().splitlines() if not c.startswith("agents")]
        self.assertEqual(calls, ["attach a1"])
        self.assertIn("keeps running", out.getvalue())

    def test_leaving_while_a_newer_session_runs_does_not_switch_to_it(self):
        self.agents(os.environ["FAKE_AGENTS"], [self.row("a1", "SET-7/2.003: Saves"),
                                                self.row("c3", "SET-7/2.009: Other job")])
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            ccs.cmd_attach("SET-7/2", wait=2, first="a1")
        calls = [c for c in self.log.read_text().splitlines() if not c.startswith("agents")]
        self.assertEqual(calls, ["attach a1"])

    def test_a_hop_follows_its_own_successor_by_name(self):
        nxt = pathlib.Path(self.tmp.name) / "next.json"
        self.agents(nxt, [dict(self.row("a1", "SET-7/2.003: Saves"), state="stopped", status=None),
                          self.row("c3", "SET-7/2.009: Other job"),
                          self.row("b2", "SET-7/2.004: Saves")])
        os.environ["FAKE_NEXT_AGENTS"] = str(nxt)
        out, calls, _ = self.attach()
        self.assertEqual(calls, ["attach a1", "rm a1", "attach b2"])

    def test_a_stopped_session_without_successor_does_not_wait_long(self):
        nxt = pathlib.Path(self.tmp.name) / "next.json"
        self.agents(nxt, [dict(self.row("a1", "SET-7/2.003: Saves"), state="stopped", status=None)])
        os.environ["FAKE_NEXT_AGENTS"] = str(nxt)
        out, calls, took = self.attach()
        self.assertEqual(calls, ["attach a1"])
        self.assertLess(took, 1.5)  # SUCCESSOR_WAIT, not the 2 s start wait
        self.assertIn("SET-7/2", out)


if __name__ == "__main__":
    unittest.main()
