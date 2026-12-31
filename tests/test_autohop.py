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
        self.assertTrue(calls[0].startswith("--bg -n SET-7/2.004: Saves --permission-mode auto ──── hop:"))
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
        self.assertIn("csm attach SET-7", out)
        # the tab's shell (the claude process's parent) gets a marker: its zsh hook runs csm attach
        marker = pathlib.Path(ccs.HOP_PENDING_DIR, str(os.getpid()))
        self.assertEqual(marker.read_text().strip(), "SET-7")

    def test_hop_prompt_starts_with_a_visible_hop_line(self):
        _, calls = self.run_hop()
        self.assertRegex(calls[0], r"--permission-mode auto ──── hop: SET-7/2\.003 → SET-7/2\.004 at \d\d:\d\d ────")

    def test_run_starts_a_chain_and_attaches_to_it(self):
        watched = []
        orig = ccs.cmd_attach
        ccs.cmd_attach = lambda prefix, wait=180: watched.append(prefix)
        try:
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(out):
                ccs.cmd_run(["SET-9/1.001: Long job", "Do the long job"])
        finally:
            ccs.cmd_attach = orig
        calls = self.log.read_text().splitlines()
        self.assertEqual(calls[0], "--bg -n SET-9/1.001: Long job --permission-mode auto Do the long job")
        self.assertEqual(watched, ["SET-9/1"])

    def test_new_session_starts_in_background_and_is_attached(self):
        watched = []
        orig = ccs.cmd_attach
        ccs.cmd_attach = lambda prefix, wait=180: watched.append(prefix)
        try:
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(out):
                ccs._start_new("SET-9/2.001: New thing")
        finally:
            ccs.cmd_attach = orig
        self.assertEqual(self.log.read_text().splitlines()[0], "--bg -n SET-9/2.001: New thing --permission-mode auto")
        self.assertEqual(watched, ["SET-9/2"])

    def test_new_session_in_foreground_when_asked(self):
        seen = []
        orig = ccs.os.execvp
        ccs.os.execvp = lambda f, a: seen.append(a)
        try:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                ccs._start_new("SET-9/2.001: New thing", foreground=True)
        finally:
            ccs.os.execvp = orig
        self.assertEqual(seen, [["claude", "-n", "SET-9/2.001: New thing"]])

    def resume(self, agents):
        self.agents(agents)
        attached = []
        orig_scan, orig_attach = ccs.scan_transcripts, ccs.cmd_attach
        ccs.scan_transcripts = lambda: [self.match]
        ccs.cmd_attach = lambda prefix, wait=180: attached.append(prefix)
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
        self.assertEqual(calls, [f"--bg --resume {self.match['session_id']} -n SET-7/2.003: Saves --permission-mode auto"])
        self.assertEqual(attached, ["SET-7/2"])

    def test_resume_a_stopped_background_session_without_flags(self):
        out, calls, attached = self.resume([{"id": "abcdef12", "kind": "background", "state": "stopped",
                                             "sessionId": self.match["session_id"], "name": self.match["title"]}])
        self.assertEqual(calls, [f"--bg --resume {self.match['session_id']}"])
        self.assertEqual(attached, ["SET-7/2"])

    def test_resume_a_running_background_session_just_attaches(self):
        out, calls, attached = self.resume([{"id": "abcdef12", "kind": "background", "status": "idle",
                                             "sessionId": self.match["session_id"], "name": self.match["title"]}])
        self.assertEqual(calls, [])
        self.assertEqual(attached, ["SET-7/2"])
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

    def test_mode_is_passed_through(self):
        self.agents([])
        _, calls = self.run_hop(mode="default")
        self.assertIn("--permission-mode default", calls[0])

    def test_hopping_another_session_does_not_stop_this_one(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "99999999-0000-0000-0000-000000000000"
        self.agents([])
        _, calls = self.run_hop()
        self.assertEqual(len(calls), 1, calls)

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
        out, calls, _ = self.attach()
        self.assertEqual(calls, ["attach a1", "attach b2"])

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
