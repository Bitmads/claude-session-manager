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


if __name__ == "__main__":
    unittest.main()
