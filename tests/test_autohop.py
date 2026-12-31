"""Automatic hop: start the successor as a background session, then stop the current one."""
import importlib.machinery
import importlib.util
import io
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
printf '%s\\n' "$*" >> "$FAKE_LOG"
if [ "$1" = "--bg" ]; then echo "backgrounded · beef1234 · $3"; fi
if [ "$1" = "stop" ]; then echo "stopped $2"; fi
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
        out, calls = self.run_hop(handoff=None)
        self.assertEqual(len(calls), 2, calls)
        self.assertTrue(calls[0].startswith("--bg -n SET-7/2.004: Saves --permission-mode auto Read the previous"))
        self.assertIn("/x/abcdef12.jsonl", calls[0])
        self.assertEqual(calls[1], "stop abcdef12")
        self.assertIn("beef1234", out)

    def test_mode_is_passed_through(self):
        _, calls = self.run_hop(mode="default")
        self.assertIn("--permission-mode default", calls[0])

    def test_hopping_another_session_does_not_stop_this_one(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = "99999999-0000-0000-0000-000000000000"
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
