"""Round-end hop: in a grind chain (csm run), a finished round (new Timeline line) makes the session hop."""
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = pathlib.Path(__file__).resolve().parent
_loader = importlib.machinery.SourceFileLoader("ccs_round", str(HERE.parent / "cc-sessions"))
_spec = importlib.util.spec_from_loader("ccs_round", _loader)
ccs = importlib.util.module_from_spec(_spec)
_loader.exec_module(ccs)

LOG = "# SET-7 Saves\n\n## Timeline\n- 2026-12-31 01:00 started\n{extra}\n## Problems and fixes\n- 2026 not a timeline line\n"


class RoundHop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = pathlib.Path(self.tmp.name)
        self.repo = t / "app"
        (self.repo / "changelog" / "tasks").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.log = self.repo / "changelog" / "tasks" / "SET-7-saves.md"
        self.log.write_text(LOG.format(extra=""))
        ccs.GRIND_DIR = str(t / "grind")
        ccs._mark_grind("abcdef12", "SET-7", str(self.repo), hops=0)

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, sid="abcdef12-0000", busy=None):
        out = io.StringIO()
        with redirect_stdout(out):
            ccs.round_check({"session_id": sid, "cwd": str(self.repo), "background_tasks": busy or []})
        return out.getvalue().strip()

    def test_nothing_new_says_nothing(self):
        self.assertEqual(self.check(), "")

    def test_round_written_before_the_first_stop_still_hops(self):
        # the baseline is counted when the chain starts, not at the first stop (live bug 02:21)
        self.log.write_text(LOG.format(extra="- 2026-12-31 01:30 step 1 done"))
        self.assertEqual(json.loads(self.check())["decision"], "block")

    def test_new_timeline_line_asks_for_the_hop_once(self):
        self.check()
        self.log.write_text(LOG.format(extra="- 2026-12-31 01:30 step 1 done"))
        out = json.loads(self.check())
        self.assertEqual(out["decision"], "block")
        self.assertIn("hop", out["reason"])
        self.assertEqual(self.check(), "")  # same count again: no second nudge

    def test_no_hop_while_subagents_run(self):
        self.check()
        self.log.write_text(LOG.format(extra="- 2026-12-31 01:30 step 1 done"))
        self.assertEqual(self.check(busy=[{"id": "x", "type": "subagent", "status": "running"}]), "")
        self.assertEqual(self.check(busy=[{"id": "w", "type": "workflow", "status": "running"}]), "")

    def test_background_shells_and_monitors_do_not_block_the_hop(self):
        # a dev server, a watcher or a Monitor runs all session long: only subagents and
        # workflows (their results would be lost) hold the hop back, as in context-hop.sh
        self.check()
        self.log.write_text(LOG.format(extra="- 2026-12-31 01:30 step 1 done"))
        busy = [{"id": "s", "type": "shell", "status": "running"},
                {"id": "m", "type": "monitor", "status": "running"},
                {"id": "a", "type": "subagent", "status": "completed"}]
        self.assertEqual(json.loads(self.check(busy=busy))["decision"], "block")

    def test_sessions_outside_a_grind_chain_are_left_alone(self):
        self.log.write_text(LOG.format(extra="- 2026-12-31 01:30 step 1 done"))
        self.assertEqual(self.check(sid="99999999-0000"), "")

    def test_hop_limit_stops_the_chain(self):
        ccs._mark_grind("abcdef12", "SET-7", str(self.repo), hops=ccs.MAX_GRIND_HOPS)
        self.check()
        self.log.write_text(LOG.format(extra="- 2026-12-31 01:30 step 1 done"))
        out = json.loads(self.check())
        self.assertIn("limit", out["reason"])

    def test_marker_follows_the_chain(self):
        ccs._pass_grind("abcdef12", "beef1234")
        m = json.loads(pathlib.Path(ccs.GRIND_DIR, "beef1234.json").read_text())
        self.assertEqual((m["ticket"], m["hops"]), ("SET-7", 1))


if __name__ == "__main__":
    unittest.main()
