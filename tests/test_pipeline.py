"""csm pipeline: stage sessions that hand over to each other, decided only from report files."""
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

HERE = pathlib.Path(__file__).resolve().parent
_loader = importlib.machinery.SourceFileLoader("ccs_pipe", str(HERE.parent / "cc-sessions"))
_spec = importlib.util.spec_from_loader("ccs_pipe", _loader)
ccs = importlib.util.module_from_spec(_spec)
_loader.exec_module(ccs)
sys.path.insert(0, str(HERE.parent))
import csm_pipeline as pipeline  # noqa: E402

pipeline.ccs = ccs

FAKE = """#!/bin/sh
printf '%s' "$*" | tr '\\n' '|' >> "$FAKE_LOG"; echo >> "$FAKE_LOG"
if [ "$1" = "--bg" ]; then echo "backgrounded · beef1234 · $3"; fi
if [ "$1" = "stop" ]; then echo "stopped $2"; fi
if [ "$1" = "agents" ]; then cat "$FAKE_AGENTS"; fi
"""
FAKE_NOTIFY = """#!/bin/sh
echo "notify-send $*" >> "$FAKE_LOG"
"""
SID = "abcdef12-0000-0000-0000-000000000000"
GOAL = "Add saved searches to the API"


class Pipeline(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = pathlib.Path(self.tmp.name)
        bin_dir = t / "bin"
        bin_dir.mkdir()
        for name, body in (("claude", FAKE), ("notify-send", FAKE_NOTIFY)):
            f = bin_dir / name
            f.write_text(body)
            f.chmod(f.stat().st_mode | stat.S_IEXEC)
        self.log = t / "calls.log"
        self.old_env = dict(os.environ)
        os.environ["PATH"] = f"{bin_dir}:{os.environ['PATH']}"
        os.environ["FAKE_LOG"] = str(self.log)
        os.environ["CSM_PIPELINES_DIR"] = str(t / "pipelines")
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        ccs.HOP_PENDING_DIR = str(t / "hop-pending")
        self.repo = t / "demo-repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "SET-7/2", str(self.repo)], check=True)
        self.state_dir = t / "pipelines" / "demo-repo" / "SET-7"
        self.agents([])
        self.old_cfg = json.loads(json.dumps(pipeline.PIPELINE))

    def tearDown(self):
        pipeline.PIPELINE.clear()
        pipeline.PIPELINE.update(self.old_cfg)
        os.environ.clear()
        os.environ.update(self.old_env)
        self.tmp.cleanup()

    # helpers

    def agents(self, rows):
        p = pathlib.Path(self.tmp.name) / "agents.json"
        p.write_text(json.dumps(rows))
        os.environ["FAKE_AGENTS"] = str(p)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def quiet(self, fn, *a):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            try:
                fn(*a)
            except SystemExit:
                pass
        return out.getvalue()

    def state(self):
        return json.loads((self.state_dir / "state.json").read_text())

    def current(self):
        return self.state()["stages"][-1]

    def report(self, verdict, sections=None, first_line=None):
        cur = self.current()
        names = pipeline.PIPELINE["sections"][cur["stage"]] if sections is None else sections
        body = (first_line or f"VERDICT: {verdict}") + "\n\n"
        body += "".join(f"## {s}\n\nSomething real.\n\n" for s in names)
        (self.state_dir / cur["report"]).write_text(body)

    def as_current_session(self):
        self.agents([{"id": "beef1234", "kind": "background", "sessionId": SID,
                      "name": self.current()["name"], "status": "idle"}])

    def step(self, verdict="done", **kw):
        self.report(verdict, **kw)
        self.as_current_session()
        self.log.write_text("")
        return self.quiet(pipeline.next, SID)

    def started(self):
        self.quiet(pipeline.start, "SET-7", GOAL, str(self.repo))

    def run_to(self, stage):
        self.started()
        while self.current()["stage"] != stage:
            self.step("done")

    # tests

    def test_start_creates_state_and_starts_plan_session(self):
        self.started()
        st = self.state()
        self.assertEqual(st["goal"], GOAL)
        self.assertEqual(st["status"], "running")
        self.assertEqual((self.state_dir / "goal.md").read_text().strip(), GOAL)
        self.assertEqual(self.current()["stage"], "plan")
        name = "SET-7/2.001: Add saved searches to the API [plan]"
        self.assertEqual(self.current()["name"], name)
        self.assertEqual(self.current()["id"], "beef1234")
        call = self.calls()[0]
        self.assertTrue(call.startswith(f"--bg -n {name} --permission-mode auto "), call)
        self.assertIn(str(self.state_dir / self.current()["report"]), call)
        self.assertIn("pipeline next", call)
        prompt = (self.state_dir / "01-plan.prompt.md").read_text()
        self.assertNotRegex(prompt, r"\{[a-z_]+\}")
        self.assertIn(f"pipeline next --state {self.state_dir}", prompt)
        self.assertIn(GOAL, prompt)

    def test_start_outside_a_ticket_branch_uses_namespace_1(self):
        subprocess.run(["git", "-C", str(self.repo), "symbolic-ref", "HEAD", "refs/heads/main"], check=True)
        self.started()
        self.assertTrue(self.current()["name"].startswith("SET-7/1.001: "))

    def test_start_refuses_a_running_pipeline(self):
        self.started()
        self.log.write_text("")
        self.started()
        self.assertEqual(self.calls(), [])

    def test_done_starts_next_stage_then_ends_current_session(self):
        self.started()
        self.step("done")
        calls = self.calls()
        self.assertEqual(self.current()["stage"], "plan-check")
        self.assertEqual(self.current()["name"], "SET-7/2.002: Add saved searches to the API [plan-check]")
        bg = [i for i, c in enumerate(calls) if c.startswith("--bg -n SET-7/2.002: ")]
        stop = [i for i, c in enumerate(calls) if c == "stop beef1234"]
        self.assertTrue(bg and stop, calls)
        self.assertLess(bg[0], stop[0])
        self.assertEqual(self.state()["stages"][0]["verdict"], "done")

    def test_names_follow_ticket_namespace_session(self):
        self.run_to("qa")
        names = [s["name"] for s in self.state()["stages"]]
        self.assertEqual(names, [f"SET-7/2.{i:03d}: Add saved searches to the API [{s}]"
                                 for i, s in enumerate(["plan", "plan-check", "develop", "review", "qa"], 1)])
        for n in names:
            self.assertIsNotNone(ccs._parse_title(n), n)

    def test_review_redo_goes_back_to_develop_with_findings(self):
        self.run_to("review")
        review_report = str(self.state_dir / self.current()["report"])
        self.step("redo")
        self.assertEqual(self.current()["stage"], "develop")
        self.assertEqual(self.current()["round"], 2)
        bg = next(c for c in self.calls() if c.startswith("--bg"))
        self.assertIn(review_report, bg)

    def test_qa_redo_goes_back_to_develop(self):
        self.run_to("qa")
        self.step("redo")
        self.assertEqual(self.current()["stage"], "develop")

    def test_plan_check_redo_goes_back_to_plan(self):
        self.run_to("plan-check")
        self.step("redo")
        self.assertEqual(self.current()["stage"], "plan")

    def test_third_develop_round_is_the_last(self):
        self.run_to("review")
        self.step("redo")   # develop 2
        self.step("done")   # review
        self.step("redo")   # develop 3
        self.step("done")   # review
        self.step("redo")   # would be develop 4
        st = self.state()
        self.assertEqual(st["status"], "stopped")
        self.assertEqual(sum(s["stage"] == "develop" for s in st["stages"]), 3)
        self.assertIn("develop", (self.state_dir / "STOPPED.md").read_text())
        self.assertFalse(any(c.startswith("--bg") for c in self.calls()))

    def test_session_guard_stops_the_chain(self):
        pipeline.PIPELINE["max_sessions"] = 2
        self.started()
        self.step("done")
        self.step("done")
        self.assertEqual(self.state()["status"], "stopped")
        self.assertEqual(len(self.state()["stages"]), 2)
        self.assertIn("2 stage sessions", (self.state_dir / "STOPPED.md").read_text())

    def test_blocked_stops_with_stopped_md_and_notifies(self):
        self.started()
        self.step("blocked")
        self.assertEqual(self.state()["status"], "stopped")
        text = (self.state_dir / "STOPPED.md").read_text()
        self.assertIn("blocked", text)
        self.assertIn(str(self.state_dir / "01-plan.md"), text)
        calls = self.calls()
        self.assertFalse(any(c.startswith("--bg") for c in calls))
        self.assertTrue(any(c.startswith("notify-send") for c in calls), calls)
        self.assertNotIn("stop beef1234", calls)

    def test_missing_report_is_blocked(self):
        self.started()
        self.as_current_session()
        self.quiet(pipeline.next, SID)
        self.assertEqual(self.state()["status"], "stopped")
        self.assertIn("missing", (self.state_dir / "STOPPED.md").read_text())

    def test_verdict_must_be_the_first_line(self):
        self.started()
        self.step("done", first_line="All finished. VERDICT: done")
        self.assertEqual(self.state()["status"], "stopped")
        self.assertEqual(len(self.state()["stages"]), 1)

    def test_missing_section_is_blocked(self):
        self.started()
        self.step("done", sections=["Plan"])
        self.assertEqual(self.state()["status"], "stopped")
        self.assertIn("Files", (self.state_dir / "STOPPED.md").read_text())

    def test_redo_from_a_stage_that_cannot_send_back_is_blocked(self):
        self.run_to("develop")
        self.step("redo")
        self.assertEqual(self.state()["status"], "stopped")

    def test_handoff_done_finishes_and_ends_the_session(self):
        self.run_to("handoff")
        self.step("done")
        self.assertEqual(self.state()["status"], "finished")
        calls = self.calls()
        self.assertFalse(any(c.startswith("--bg") for c in calls))
        self.assertIn("stop beef1234", calls)
        self.assertFalse((self.state_dir / "STOPPED.md").exists())

    def test_another_session_cannot_advance(self):
        self.started()
        self.report("done")
        self.agents([{"id": "beef1234", "kind": "background", "sessionId": SID,
                      "name": "SET-7/2.009: Something else", "status": "idle"}])
        self.log.write_text("")
        self.quiet(pipeline.next, SID)
        self.assertEqual(self.current()["stage"], "plan")
        self.assertNotIn("verdict", self.current())
        self.assertFalse(any(c.startswith("--bg") for c in self.calls()))

    def test_next_twice_advances_once(self):
        self.started()
        self.step("done")
        self.agents([{"id": "beef1234", "kind": "background", "sessionId": SID,
                      "name": self.state()["stages"][0]["name"], "status": "idle"}])
        self.quiet(pipeline.next, SID)
        self.assertEqual(len(self.state()["stages"]), 2)

    def test_status_prints_stages_and_verdicts(self):
        self.run_to("develop")
        out = self.quiet(pipeline.status, "SET-7", str(self.repo))
        self.assertIn("plan", out)
        self.assertIn("done", out)
        self.assertIn("SET-7/2.003: Add saved searches to the API [develop]", out)
        self.assertIn("running", out)

    def test_status_by_ticket_works_from_any_folder(self):
        self.run_to("develop")
        out = self.quiet(pipeline.status, "SET-7", "/")
        self.assertIn("SET-7/2.003: Add saved searches to the API [develop]", out)

    def test_every_stage_has_a_prompt_template(self):
        for stage in pipeline.PIPELINE["order"]:
            text = pipeline.stage_prompt_template(stage)
            self.assertIn("{report_path}", text + pipeline.stage_prompt_template("_common"))


if __name__ == "__main__":
    unittest.main()
