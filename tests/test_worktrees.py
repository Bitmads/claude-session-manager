"""Worktrees: one folder per branch under the worktree root, found back through git."""
import importlib.machinery
import importlib.util
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr

HERE = pathlib.Path(__file__).resolve().parent
_loader = importlib.machinery.SourceFileLoader("ccs_wt", str(HERE.parent / "cc-sessions"))
_spec = importlib.util.spec_from_loader("ccs_wt", _loader)
ccs = importlib.util.module_from_spec(_spec)
_loader.exec_module(ccs)


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


class RepoBase(unittest.TestCase):
    """A repo with an origin, env files and a csm profile (block 7); no tests of its own."""

    def setUp(self):
        ccs._CONFIG = None
        self.tmp = tempfile.TemporaryDirectory()
        t = pathlib.Path(self.tmp.name)
        self.origin = t / "origin.git"
        self.repo = t / "app"
        self.root = t / "worktrees"
        git(t, "init", "-q", "--bare", "-b", "main", str(self.origin))
        git(t, "clone", "-q", str(self.origin), str(self.repo))
        git(self.repo, "config", "user.email", "t@example.com")
        git(self.repo, "config", "user.name", "t")
        (self.repo / ".gitignore").write_text(".env\nbackend/.env.test\nnode_modules/\n")
        (self.repo / "backend").mkdir()
        (self.repo / "README.md").write_text("x\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "init")
        git(self.repo, "push", "-q", "origin", "main")
        (self.repo / ".env").write_text("PORT=1\n")
        (self.repo / "backend" / ".env.test").write_text("PORT=2\n")
        (self.repo / "node_modules" / "pkg").mkdir(parents=True)
        (self.repo / "node_modules" / "pkg" / ".env").write_text("not ours\n")
        self.cfg = t / "csm.json"
        self.cfg.write_text(json.dumps({
            "worktrees": {"root": str(self.root)},
            "folders": [{"path": str(self.repo), "ports": {"block": 7}}],
        }))
        os.environ["CSM_CONFIG"] = str(self.cfg)
        from unittest import mock
        self.claude_dir = t / "claude"
        self.claude_dir.mkdir()
        for name, value in (("CLAUDE_DIR", self.claude_dir),
                            ("SLOTS_FILE", self.claude_dir / "csm" / "slots.json"),
                            ("AGENT_WORKTREES_FILE", self.claude_dir / "csm" / "agent-worktrees.jsonl")):
            p = mock.patch.object(ccs, name, value)
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        ccs._CONFIG = None
        self.tmp.cleanup()

    def run_cmd(self, fn, *args):
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with redirect_stdout(out), redirect_stderr(err):
            try:
                fn(*args)
            except SystemExit as e:
                code = e.code or 0
        return code, out.getvalue() + err.getvalue()


class WorktreeCase(RepoBase):
    def test_new_makes_branch_folder_from_origin_and_copies_env_files(self):
        code, out = self.run_cmd(ccs.cmd_worktree_new, ["SET-12", str(self.repo)])
        self.assertEqual(code, 0, out)
        wt = self.root / "app" / "SET-12" / "1"
        self.assertTrue((wt / "README.md").is_file())
        self.assertEqual(git(wt, "branch", "--show-current"), "SET-12/1")
        self.assertEqual((wt / ".env").read_text(), "PORT=1\n")
        self.assertEqual((wt / "backend" / ".env.test").read_text(), "PORT=2\n")
        self.assertFalse((wt / "node_modules").exists())
        # no upstream: a push must name its branch, never land on main by accident
        self.assertNotEqual(subprocess.run(["git", "-C", str(wt), "rev-parse", "@{u}"],
                                           capture_output=True).returncode, 0)
        self.assertIn(str(wt), out)
        self.assertIn("SET-12/1.001", out)

    def test_next_namespace_follows_existing_branches(self):
        git(self.repo, "branch", "SET-12/1")
        git(self.repo, "push", "-q", "origin", "SET-12/1")
        git(self.repo, "branch", "-D", "SET-12/1")
        code, out = self.run_cmd(ccs.cmd_worktree_new, ["SET-12", str(self.repo)])
        self.assertEqual(code, 0, out)
        self.assertEqual(git(self.root / "app" / "SET-12" / "2", "branch", "--show-current"), "SET-12/2")

    def test_existing_branch_is_checked_out_not_recreated(self):
        git(self.repo, "branch", "SET-12/3")
        code, out = self.run_cmd(ccs.cmd_worktree_new, ["SET-12/3", str(self.repo)])
        self.assertEqual(code, 0, out)
        self.assertEqual(git(self.root / "app" / "SET-12" / "3", "branch", "--show-current"), "SET-12/3")

    def test_same_ticket_again_reuses_the_folder(self):
        self.run_cmd(ccs.cmd_worktree_new, ["SET-12", str(self.repo)])
        code, out = self.run_cmd(ccs.cmd_worktree_new, ["SET-12", str(self.repo)])
        self.assertEqual(code, 0, out)
        self.assertIn("already there", out)
        self.assertFalse((self.root / "app" / "SET-12" / "2").exists())

    def test_bare_ticket_branch_stops_with_its_name(self):
        git(self.repo, "branch", "SET-12")
        code, out = self.run_cmd(ccs.cmd_worktree_new, ["SET-12", str(self.repo)])
        self.assertEqual(code, 1)
        self.assertIn("branch SET-12 exists", out)

    def test_profile_and_ports_found_from_inside_a_worktree(self):
        self.run_cmd(ccs.cmd_worktree_new, ["SET-12", str(self.repo)])
        wt = self.root / "app" / "SET-12" / "1"
        ccs._CONFIG = None
        entry = ccs.folder_for(str(wt / "backend"))
        self.assertIsNotNone(entry)
        self.assertEqual(os.path.realpath(entry["path"]), os.path.realpath(self.repo))
        info = ccs.worktree_info(str(wt))
        self.assertEqual(info["branch"], "SET-12/1")
        self.assertEqual(os.path.realpath(info["main"]), os.path.realpath(self.repo))

    def test_list_shows_branch_and_uncommitted_work(self):
        self.run_cmd(ccs.cmd_worktree_new, ["SET-12", str(self.repo)])
        (self.root / "app" / "SET-12" / "1" / "new.txt").write_text("x\n")
        code, out = self.run_cmd(ccs.cmd_worktrees, [str(self.repo)])
        self.assertEqual(code, 0, out)
        self.assertIn("SET-12/1", out)
        self.assertIn("1 uncommitted", out)

    def test_list_shows_the_plan_columns(self):
        # plan v4 item 6: ticket, branch, slot, uncommitted / unpushed, PR and tracker state,
        # last session, disk use
        from unittest import mock
        self.run_cmd(ccs.cmd_worktree_new, ["SET-12", str(self.repo)])
        wt = self.root / "app" / "SET-12" / "1"
        (wt / ".env").write_text("PORT=20761\n")   # block 7: slot 2 is 20760-20769
        with open(self.repo / ".git" / "info" / "exclude", "a") as f:
            f.write(".env.ports\n")
        (wt / ".env.ports").write_text("WORKTREE_SLOT_1=20750\n")  # csm's block file never counts as a slot
        bin_dir = pathlib.Path(self.tmp.name) / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text('#!/bin/sh\necho \'[{"number": 5, "state": "OPEN"}]\'\n')
        gh.chmod(0o755)
        sessions = [{"title": "SET-12/1.003: Saves", "start_cwd": str(wt), "cwd": str(wt),
                     "last_ts": "2026-12-31T10:00:00Z"},
                    {"title": "SET-12/1.001: Saves", "start_cwd": str(wt), "cwd": str(wt),
                     "last_ts": "2026-12-30T10:00:00Z"}]
        with mock.patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}), \
                mock.patch.object(ccs, "scan_transcripts", return_value=sessions), \
                mock.patch.object(ccs, "_cached_task", return_value={"key": "SET-12", "status": "In Progress"}):
            code, out = self.run_cmd(ccs.cmd_worktrees, [str(self.repo)])
        self.assertEqual(code, 0, out)
        for part in ("SET-12", "SET-12/1", "slot 2", "0 uncommitted", "never pushed", "PR #5 open",
                     "In Progress", "SET-12/1.003", "KB"):
            self.assertIn(part, out)

    def wt(self, spec="SET-12"):
        self.run_cmd(ccs.cmd_worktree_new, [spec, str(self.repo)])
        return self.root / "app" / "SET-12" / "1"

    def branches(self):
        return git(self.repo, "branch", "--list", "SET-12/*")

    def test_remove_clean_worktree_and_its_branch(self):
        wt = self.wt()
        (wt / "node_modules").mkdir()  # git-ignored files go with the folder
        code, out = self.run_cmd(ccs.cmd_worktree_remove, ["SET-12/1", str(self.repo)])
        self.assertEqual(code, 0, out)
        self.assertFalse(wt.exists())
        self.assertEqual(self.branches(), "")
        self.assertFalse((self.root / "app").exists())

    def test_remove_refuses_uncommitted_files_and_names_them(self):
        wt = self.wt()
        (wt / "work.txt").write_text("x\n")
        code, out = self.run_cmd(ccs.cmd_worktree_remove, ["SET-12/1", str(self.repo)])
        self.assertEqual(code, 1)
        self.assertIn("work.txt", out)
        self.assertTrue(wt.exists())

    def test_discard_drops_uncommitted_files(self):
        # (that --discard keeps the commit check: test_remove_refuses_commits_that_exist_only_on_the_branch)
        wt = self.wt()
        (wt / "work.txt").write_text("x\n")
        code, out = self.run_cmd(ccs.cmd_worktree_remove, ["SET-12/1", str(self.repo), "--discard"])
        self.assertEqual(code, 0, out)
        self.assertFalse(wt.exists())

    def test_remove_refuses_commits_on_a_detached_head(self):
        wt = self.wt()
        git(wt, "switch", "-q", "--detach")
        (wt / "f.txt").write_text("x\n")
        git(wt, "add", "f.txt")
        git(wt, "commit", "-q", "-m", "on no branch")
        code, out = self.run_cmd(ccs.cmd_worktree_remove, ["SET-12/1", str(self.repo), "--discard"])
        self.assertEqual(code, 1, out)
        self.assertIn("1 commit", out)
        self.assertTrue(wt.exists())

    def test_remove_refuses_ignored_files_that_exist_only_in_the_worktree(self):
        # git worktree remove deletes ignored files too: a file made only here is work
        with open(self.repo / ".git" / "info" / "exclude", "a") as f:
            f.write("*.local\n")
        wt = self.wt()
        (wt / ".env.local").write_text("SECRET_ONLY_HERE=1\n")
        code, out = self.run_cmd(ccs.cmd_worktree_remove, ["SET-12/1", str(self.repo)])
        self.assertEqual(code, 1, out)
        self.assertIn(".env.local", out)
        code, out = self.run_cmd(ccs.cmd_worktree_remove, ["SET-12/1", str(self.repo), "--discard"])
        self.assertEqual(code, 0, out)

    def test_remove_allows_copied_env_files_with_slot_ports_and_ignored_folders(self):
        # the rules have agents write their slot ports into the copied env files; build
        # folders like node_modules are made again with one install
        wt = self.wt()
        (wt / ".env").write_text("PORT=20250\n")
        (wt / "node_modules" / "pkg").mkdir(parents=True)
        code, out = self.run_cmd(ccs.cmd_worktree_remove, ["SET-12/1", str(self.repo)])
        self.assertEqual(code, 0, out)
        self.assertFalse(wt.exists())

    def test_remove_refuses_commits_that_exist_only_on_the_branch(self):
        wt = self.wt()
        (wt / "f.txt").write_text("x\n")
        git(wt, "add", "f.txt")
        git(wt, "commit", "-q", "-m", "only here")
        code, out = self.run_cmd(ccs.cmd_worktree_remove, ["SET-12/1", str(self.repo), "--discard"])
        self.assertEqual(code, 1)
        self.assertIn("1 commit", out)
        self.assertIn("SET-12/1", self.branches())

    def test_remove_allows_commits_that_are_pushed(self):
        wt = self.wt()
        (wt / "f.txt").write_text("x\n")
        git(wt, "add", "f.txt")
        git(wt, "commit", "-q", "-m", "pushed")
        git(wt, "push", "-q", "origin", "SET-12/1")
        code, out = self.run_cmd(ccs.cmd_worktree_remove, ["SET-12/1", str(self.repo)])
        self.assertEqual(code, 0, out)
        self.assertEqual(self.branches(), "")

    def test_main_checkout_is_not_a_worktree(self):
        self.assertIsNone(ccs.worktree_info(str(self.repo)))


class CleanupOfferCase(RepoBase):
    """Plan v4 item 7: `csm worktrees` offers a worktree for removal only when its ticket is
    closed, its work merged, nothing unsaved and no session ran there for 14 days."""

    def listing(self, status="Done", sessions=(), days_later=15):
        from unittest import mock
        later = ccs.time.time() + days_later * 86400
        with mock.patch.object(ccs, "scan_transcripts", return_value=list(sessions)), \
                mock.patch.object(ccs, "_cached_task", return_value={"key": "SET-12", "status": status}), \
                mock.patch.object(ccs, "_pr_state", return_value="no PR"), \
                mock.patch.object(ccs.time, "time", return_value=later):
            return self.run_cmd(ccs.cmd_worktrees, [str(self.repo)])[1]

    def setUp(self):
        super().setUp()
        self.run_cmd(ccs.cmd_worktree_new, ["SET-12", str(self.repo)])
        self.wt = self.root / "app" / "SET-12" / "1"

    def test_closed_merged_idle_worktree_is_offered(self):
        self.assertIn("csm worktree remove SET-12/1", self.listing())

    def test_open_ticket_is_not_offered(self):
        self.assertNotIn("Ready to remove", self.listing(status="In Progress"))

    def test_recent_session_or_commit_is_not_offered(self):
        recent = [{"title": "SET-12/1.002: x", "start_cwd": str(self.wt), "cwd": str(self.wt),
                   "last_ts": datetime_now_iso()}]
        self.assertNotIn("Ready to remove", self.listing(sessions=recent, days_later=1))
        self.assertNotIn("Ready to remove", self.listing(days_later=3))

    def test_unsaved_or_unmerged_work_is_not_offered(self):
        (self.wt / "work.txt").write_text("x\n")
        self.assertNotIn("Ready to remove", self.listing())
        git(self.wt, "add", "work.txt")
        git(self.wt, "commit", "-q", "-m", "not merged")
        self.assertNotIn("Ready to remove", self.listing())


def datetime_now_iso():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class HookCase(RepoBase):
    """`csm worktree hook`: Claude Code's WorktreeCreate / WorktreeRemove / SubagentStop."""

    def hook(self, payload):
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with redirect_stdout(out), redirect_stderr(err), \
                __import__("unittest").mock.patch.object(sys, "stdin", io.StringIO(json.dumps(payload))):
            try:
                ccs.cmd_worktree_hook()
            except SystemExit as e:
                code = e.code or 0
        return code, out.getvalue(), err.getvalue()

    def create(self, name="bold-oak", cwd=None, **extra):
        return self.hook({"hook_event_name": "WorktreeCreate", "session_id": "s1", "cwd": str(cwd or self.repo),
                          "name": name, **extra})

    def agent_wt(self, name="bold-oak"):
        return self.root / "app" / "_agents" / name

    def test_create_puts_an_agent_worktree_outside_the_repo_and_prints_only_the_path(self):
        code, out, err = self.create()
        self.assertEqual(code, 0, err)
        wt = self.agent_wt()
        self.assertEqual(out.strip().splitlines()[-1], str(wt))
        self.assertEqual(git(wt, "branch", "--show-current"), "worktree-bold-oak")
        self.assertEqual((wt / ".env").read_text(), "PORT=1\n")
        self.assertEqual(git(wt, "rev-parse", "HEAD"), git(self.repo, "rev-parse", "origin/main"))
        rec = json.loads(ccs.AGENT_WORKTREES_FILE.read_text().splitlines()[-1])
        self.assertEqual((rec["path"], rec["session_id"]), (str(wt), "s1"))

    def test_create_from_inside_a_worktree_still_uses_the_main_checkouts_repo(self):
        self.run_cmd(ccs.cmd_worktree_new, ["SET-12", str(self.repo)])
        code, out, err = self.create(cwd=self.root / "app" / "SET-12" / "1")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), str(self.agent_wt()))

    def test_create_outside_git_fails_so_claude_edits_in_place(self):
        plain = pathlib.Path(self.tmp.name) / "notes"
        plain.mkdir()
        code, out, err = self.create(cwd=plain)
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("not in a git repository", err)

    def test_create_refuses_dot_segments(self):
        code, out, _ = self.create(name="../escape")
        self.assertEqual((code, out), (1, ""))

    def test_ticket_name_gets_the_tickets_own_worktree(self):
        code, out, err = self.create(name="SET-12")
        self.assertEqual(code, 0, err)
        wt = self.root / "app" / "SET-12" / "1"
        self.assertEqual(out.strip(), str(wt))
        self.assertEqual(git(wt, "branch", "--show-current"), "SET-12/1")

    def titled_transcript(self, title, name="session.jsonl"):
        p = pathlib.Path(self.tmp.name) / name
        p.write_text(json.dumps({"type": "custom-title", "customTitle": title, "sessionId": "s1"}) + "\n")
        return str(p)

    def test_a_named_session_gets_its_tickets_worktree_so_every_hop_lands_in_one_folder(self):
        # a background session in a main checkout isolates itself with a name it picks; each
        # session of the chain SET-12/1.001, .002, ... must get the same folder SET-12/1
        wt = self.root / "app" / "SET-12" / "1"
        code, out, err = self.create(name="notes-file", transcript_path=self.titled_transcript("SET-12/1.001: Saves"))
        self.assertEqual((code, out.strip()), (0, str(wt)), err)
        self.assertEqual(git(wt, "branch", "--show-current"), "SET-12/1")
        (wt / "work.txt").write_text("from 1.001\n")
        code, out, _ = self.create(name="other-name",
                                   transcript_path=self.titled_transcript("SET-12/1.002: Saves", "s2.jsonl"))
        self.assertEqual(out.strip(), str(wt))
        self.assertTrue((wt / "work.txt").exists())

    def test_a_session_whose_branch_the_main_checkout_holds_is_refused(self):
        # isolating onto fresh origin/main would miss the branch's work
        git(self.repo, "switch", "-q", "-c", "SET-12/1")
        code, out, err = self.create(name="notes-file", transcript_path=self.titled_transcript("SET-12/1.001: Saves"))
        self.assertEqual((code, out), (1, ""))
        self.assertIn("is on SET-12/1", err)

    def test_a_subagent_of_a_named_session_still_gets_its_own_folder(self):
        code, out, _ = self.create(name="agent-a39e0aaf1d74de5c7",
                                   transcript_path=self.titled_transcript("SET-12/1.001: Saves"))
        self.assertEqual(out.strip(), str(self.agent_wt("agent-a39e0aaf1d74de5c7")))

    def test_a_session_without_a_ticket_name_gets_an_agents_folder(self):
        code, out, _ = self.create(name="notes-file", transcript_path=self.titled_transcript("Fix the login page"))
        self.assertEqual(out.strip(), str(self.agent_wt("notes-file")))

    def test_a_ticket_worktree_that_cannot_be_made_falls_back_to_an_agents_folder(self):
        git(self.repo, "branch", "SET-12")  # a bare ticket branch blocks SET-12/N
        code, out, _ = self.create(name="notes-file", transcript_path=self.titled_transcript("SET-12/1.001: Saves"))
        self.assertEqual((code, out.strip()), (0, str(self.agent_wt("notes-file"))))

    def test_same_name_again_returns_the_same_folder(self):
        self.create()
        (self.agent_wt() / "keep.txt").write_text("x\n")
        code, out, _ = self.create()
        self.assertEqual((code, out.strip()), (0, str(self.agent_wt())))
        self.assertTrue((self.agent_wt() / "keep.txt").exists())

    def test_base_ref_head_setting_starts_from_local_head(self):
        (self.repo / "local.txt").write_text("x\n")
        git(self.repo, "add", "local.txt")
        git(self.repo, "commit", "-q", "-m", "not pushed")
        self.create(name="fresh-one")
        self.assertFalse((self.agent_wt("fresh-one") / "local.txt").exists())  # default: fresh origin/main
        (self.claude_dir / "settings.json").write_text(json.dumps({"worktree": {"baseRef": "head"}}))
        self.create(name="head-one")
        self.assertTrue((self.agent_wt("head-one") / "local.txt").exists())

    def test_remove_drops_a_clean_agent_worktree_and_its_branch(self):
        self.create()
        code, _, err = self.hook({"hook_event_name": "WorktreeRemove", "worktree_path": str(self.agent_wt())})
        self.assertEqual(code, 0, err)
        self.assertFalse(self.agent_wt().exists())
        self.assertEqual(git(self.repo, "branch", "--list", "worktree-*"), "")
        self.assertFalse((self.root / "app").exists())

    def test_remove_keeps_an_agent_worktree_with_work_and_exits_1(self):
        self.create()
        (self.agent_wt() / "work.txt").write_text("x\n")
        code, _, err = self.hook({"hook_event_name": "WorktreeRemove", "worktree_path": str(self.agent_wt())})
        self.assertEqual(code, 1)
        self.assertIn("work.txt", err)
        self.assertTrue(self.agent_wt().exists())

    def test_csm_removes_a_leftover_agents_folder_by_name_only_without_lost_work(self):
        # Claude Code refuses `claude rm` for a session in a hook-made worktree: remove it here
        self.create(name="notes-file")
        (self.agent_wt("notes-file") / "work.txt").write_text("x\n")
        code, out = self.run_cmd(ccs.cmd_worktree_remove, ["_agents/notes-file", str(self.repo)])
        self.assertEqual(code, 1)
        self.assertIn("work.txt", out)
        code, out = self.run_cmd(ccs.cmd_worktree_remove, ["_agents/notes-file", str(self.repo), "--discard"])
        self.assertEqual(code, 0, out)
        self.assertFalse(self.agent_wt("notes-file").exists())
        self.assertEqual(git(self.repo, "branch", "--list", "worktree-*"), "")
        code, _ = self.run_cmd(ccs.cmd_worktree_remove, ["_agents/..", str(self.repo)])
        self.assertEqual(code, 1)

    def test_idle_clean_agents_folder_is_offered_for_removal(self):
        from unittest import mock
        self.create(name="notes-file")
        with mock.patch.object(ccs, "scan_transcripts", return_value=[]), \
                mock.patch.object(ccs, "_pr_state", return_value="no PR"), \
                mock.patch.object(ccs.time, "time", return_value=ccs.time.time() + 15 * 86400):
            code, out = self.run_cmd(ccs.cmd_worktrees, [str(self.repo)])
        self.assertIn("csm worktree remove _agents/notes-file", out)

    def test_remove_never_drops_a_tickets_worktree(self):
        self.create(name="SET-12")
        wt = self.root / "app" / "SET-12" / "1"
        code, _, err = self.hook({"hook_event_name": "WorktreeRemove", "worktree_path": str(wt)})
        self.assertEqual(code, 1)  # Claude Code shows this reason only for a non-zero exit
        self.assertIn("csm worktree remove SET-12/1", err)
        self.assertTrue(wt.exists())

    def transcript(self, name, cwds):
        p = pathlib.Path(self.tmp.name) / name
        p.write_text("".join(json.dumps({"type": "user", "cwd": str(c)}) + "\n" for c in cwds))
        return str(p)

    def test_subagent_stop_removes_its_clean_worktree(self):
        self.create()
        code, _, err = self.hook({"hook_event_name": "SubagentStop", "cwd": str(self.repo),
                                  "transcript_path": self.transcript("main.jsonl", [self.repo]),
                                  "agent_transcript_path": self.transcript("agent.jsonl", [self.agent_wt()])})
        self.assertEqual(code, 0, err)
        self.assertFalse(self.agent_wt().exists())

    def test_subagent_stop_keeps_a_worktree_with_work(self):
        self.create()
        (self.agent_wt() / "work.txt").write_text("x\n")
        code, _, err = self.hook({"hook_event_name": "SubagentStop", "cwd": str(self.repo),
                                  "transcript_path": self.transcript("main.jsonl", [self.repo]),
                                  "agent_transcript_path": self.transcript("agent.jsonl", [self.agent_wt()])})
        self.assertEqual(code, 0)
        self.assertIn("kept", err)
        self.assertTrue(self.agent_wt().exists())

    def test_subagent_stop_keeps_files_in_a_new_ignored_folder(self):
        # git status shows only "!! out/": a folder the main checkout does not have is work
        with open(self.repo / ".git" / "info" / "exclude", "a") as f:
            f.write("out/\n")
        self.create()
        (self.agent_wt() / "out").mkdir()
        (self.agent_wt() / "out" / "report.md").write_text("only copy\n")
        code, _, err = self.hook({"hook_event_name": "SubagentStop", "cwd": str(self.repo),
                                  "transcript_path": self.transcript("main.jsonl", [self.repo]),
                                  "agent_transcript_path": self.transcript("agent.jsonl", [self.agent_wt()])})
        self.assertIn("out/", err)
        self.assertTrue((self.agent_wt() / "out" / "report.md").exists())

    def test_subagent_stop_never_removes_the_main_sessions_own_worktree(self):
        # a plain subagent inherits the session's cwd: the session's EnterWorktree folder
        self.create()
        code, _, _ = self.hook({"hook_event_name": "SubagentStop", "cwd": str(self.agent_wt()),
                                "transcript_path": self.transcript("main.jsonl", [self.repo, self.agent_wt()]),
                                "agent_transcript_path": self.transcript("agent.jsonl", [self.agent_wt()])})
        self.assertEqual(code, 0)
        self.assertTrue(self.agent_wt().exists())


class SlotCase(RepoBase):
    """`csm worktree up/down`: port slots lent while a worktree runs servers. Block 7: web 20700,
    api 20730, slots 20750-20799."""

    def setUp(self):
        super().setUp()
        (self.repo / ".env").write_text("PORT=20700\nAPI_URL=http://localhost:20730/v1\nDB_PORT=20732\n")

    def wt(self, spec):
        self.run_cmd(ccs.cmd_worktree_new, [spec, str(self.repo)])
        t, n = spec.split("/")
        return self.root / "app" / t / n

    def up(self, wt, listening=()):
        from unittest import mock
        with mock.patch.object(ccs, "_listening_ports", return_value=set(listening)):
            return self.run_cmd(ccs.cmd_worktree_up, [str(wt)])

    def test_up_lends_the_first_slot_and_rewrites_the_env_ports(self):
        a = self.wt("SET-12/1")
        code, out = self.up(a)
        self.assertEqual(code, 0, out)
        self.assertIn("Slot 1 (20750-20759)", out)
        self.assertEqual((a / ".env").read_text(),
                         "PORT=20750\nAPI_URL=http://localhost:20751/v1\nDB_PORT=20732\n")  # postgres stays shared
        self.assertEqual(ccs._lent_slot(os.path.realpath(self.repo), a), 1)

    def test_second_worktree_gets_the_next_slot_and_up_again_keeps_it(self):
        a, b = self.wt("SET-12/1"), self.wt("SET-13/1")
        self.up(a)
        code, out = self.up(b)
        self.assertIn("Slot 2 (20760-20769)", out)
        self.assertIn("PORT=20760", (b / ".env").read_text())
        code, out = self.up(a)
        self.assertIn("Slot 1", out)

    def test_busy_ports_and_hand_picked_slots_are_skipped(self):
        a, b = self.wt("SET-12/1"), self.wt("SET-13/1")
        (a / ".env").write_text("PORT=20750\n")  # picked by hand before csm lent slots
        code, out = self.up(b, listening=[20765])
        self.assertEqual(code, 0, out)
        self.assertIn("Slot 3", out)

    def test_no_free_slot_says_why(self):
        a = self.wt("SET-12/1")
        code, out = self.up(a, listening=[20750, 20760, 20770, 20780, 20790])
        self.assertEqual(code, 1)
        self.assertIn("ports in use 20790", out)

    def test_down_releases_the_slot_for_the_next_worktree(self):
        a, b = self.wt("SET-12/1"), self.wt("SET-13/1")
        self.up(a)
        code, out = self.run_cmd(ccs.cmd_worktree_down, [str(a)])
        self.assertIn("Slot 1 released", out)
        code, out = self.up(b)
        self.assertIn("Slot 1", out)  # a's env still names slot 1, but a gave it back

    def test_remove_releases_the_slot(self):
        a = self.wt("SET-12/1")
        self.up(a)
        self.run_cmd(ccs.cmd_worktree_remove, ["SET-12/1", str(self.repo)])
        self.assertIsNone(ccs._lent_slot(os.path.realpath(self.repo), a))
        self.assertEqual(json.loads(ccs.SLOTS_FILE.read_text()), {})  # an emptied repo entry is dropped

    def test_list_shows_the_lent_slot(self):
        from unittest import mock
        a = self.wt("SET-12/1")
        self.up(a)
        with mock.patch.object(ccs, "scan_transcripts", return_value=[]), \
                mock.patch.object(ccs, "_cached_task", return_value=None), \
                mock.patch.object(ccs, "_pr_state", return_value="no PR"):
            code, out = self.run_cmd(ccs.cmd_worktrees, [str(self.repo)])
        self.assertIn("slot 1 ", out)
        self.assertNotIn("not lent", out)

    def session_start(self, cwd):
        from unittest import mock
        payload = json.dumps({"hook_event_name": "SessionStart", "session_id": "t", "cwd": str(cwd),
                              "transcript_path": ""})
        with mock.patch.object(ccs, "INDEX_FILE", pathlib.Path(self.tmp.name, "index.jsonl")), \
                mock.patch("sys.stdin", io.StringIO(payload)):
            return self.run_cmd(ccs.cmd_hook)[1]

    def test_session_start_in_a_worktree_names_its_slot_or_says_to_lend_one(self):
        a = self.wt("SET-12/1")
        self.assertIn("no port slot lent; run `csm worktree up`", self.session_start(a))
        self.up(a)
        self.assertIn("worktree slot 1 lent: web 20750, api 20751", self.session_start(a))
        self.assertNotIn("worktree", self.session_start(self.repo).split("git:")[0].split("\n", 1)[1])

    def test_profile_check_validates_the_worktree_recipe(self):
        cfg = json.loads(self.cfg.read_text())
        cfg["folders"][0]["worktree"] = {"ports": {"web": 0, "nope": 1}, "database": "yes"}
        self.cfg.write_text(json.dumps(cfg))
        ccs._CONFIG = None
        problems = " ".join(ccs.check_profiles())
        self.assertIn("worktree.database must be true or false", problems)
        self.assertIn("worktree.ports names nope", problems)


class DataCase(RepoBase):
    """`csm worktree db`: own database names and Redis DB number in the worktree's env files."""

    ENV = ("PORT=20700\nDB_HOST=localhost\nDB_PORT=20732\nDB_USER=app\nDB_PASS=pw1\nDB_NAME=visited\n"
           "DATABASE_URL=postgresql://app:pw2@localhost:20732/visited_test?sslmode=disable\n"
           "PROD_DB_URL=postgresql://u:p@db.example.com:5432/prod\n"
           "OTHER_URL=postgresql://u:p@db.example.com:5432/remote\n"
           "REDIS_URL=redis://localhost:20733\nREDIS_DB=0\n")

    def setUp(self):
        super().setUp()
        (self.repo / ".env").write_text(self.ENV)
        self.run_cmd(ccs.cmd_worktree_new, ["SET-12", str(self.repo)])
        self.wt = self.root / "app" / "SET-12" / "1"

    def test_db_renames_local_databases_and_sets_a_redis_number(self):
        code, out = self.run_cmd(ccs.cmd_worktree_db, [str(self.wt)])
        self.assertEqual(code, 0, out)
        env = (self.wt / ".env").read_text()
        self.assertIn("DB_NAME=visited_set_12_1\n", env)
        self.assertIn("@localhost:20732/visited_test_set_12_1?sslmode=disable", env)
        self.assertIn("PROD_DB_URL=postgresql://u:p@db.example.com:5432/prod\n", env)
        self.assertIn("OTHER_URL=postgresql://u:p@db.example.com:5432/remote\n", env)
        self.assertIn("REDIS_URL=redis://localhost:20733/1\n", env)
        self.assertIn("REDIS_DB=1\n", env)
        self.assertIn("visited_set_12_1", out)
        self.assertEqual((self.repo / ".env").read_text(), self.ENV)  # the main checkout is untouched

    def test_db_again_changes_nothing(self):
        self.run_cmd(ccs.cmd_worktree_db, [str(self.wt)])
        first = (self.wt / ".env").read_text()
        self.run_cmd(ccs.cmd_worktree_db, [str(self.wt)])
        self.assertEqual((self.wt / ".env").read_text(), first)

    def test_two_worktrees_get_different_redis_numbers(self):
        self.run_cmd(ccs.cmd_worktree_new, ["SET-13", str(self.repo)])
        other = self.root / "app" / "SET-13" / "1"
        self.run_cmd(ccs.cmd_worktree_db, [str(self.wt)])
        self.run_cmd(ccs.cmd_worktree_db, [str(other)])
        self.assertIn("REDIS_DB=2\n", (other / ".env").read_text())

    def test_create_runs_inside_the_container_and_keeps_the_password_out_of_argv(self):
        from unittest import mock
        bin_dir = pathlib.Path(self.tmp.name) / "bin"
        bin_dir.mkdir()
        log = pathlib.Path(self.tmp.name) / "docker.log"
        docker = bin_dir / "docker"
        docker.write_text(f'#!/bin/sh\necho "$* PGPASSWORD=${{PGPASSWORD:-unset}}" >> {log}\n'
                          'case "$1" in ps) echo abc123;; esac\n')
        docker.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ['PATH']}"}):
            code, out = self.run_cmd(ccs.cmd_worktree_db, [str(self.wt), "--create"])
        self.assertEqual(code, 0, out)
        calls = log.read_text().splitlines()
        creates = [c for c in calls if "CREATE DATABASE" in c]
        self.assertEqual(len(creates), 2, calls)
        self.assertTrue(all("publish=20732" in c for c in calls if c.startswith("ps ")), calls)  # DB_PORT, not PORT
        self.assertTrue(any('"visited_set_12_1"' in c and "PGPASSWORD=pw1" in c for c in creates), creates)
        self.assertTrue(any('"visited_test_set_12_1"' in c and "PGPASSWORD=pw2" in c for c in creates), creates)
        for c in calls:
            argv = c.rsplit(" PGPASSWORD=", 1)[0]
            self.assertNotIn("pw1", argv)
            self.assertNotIn("pw2", argv)

    def test_a_laravel_mysql_database_is_created_with_mysql(self):
        from unittest import mock
        (self.wt / ".env").write_text("DB_CONNECTION=mysql\nDB_HOST=127.0.0.1\nDB_PORT=3306\n"
                                      "DB_DATABASE=laravel\nDB_USERNAME=root\nDB_PASSWORD=pw3\n")
        with mock.patch.object(ccs, "_create_database", return_value="ok") as create:
            self.run_cmd(ccs.cmd_worktree_db, [str(self.wt), "--create"])
        db = create.call_args.args[0]
        self.assertEqual((db["kind"], db["name"], db["port"], db["user"]), ("mysql", "laravel_set_12_1", 3306, "root"))
        self.assertEqual(create.call_args.args[1], "pw3")

    def set_recipe(self, recipe):
        cfg = json.loads(self.cfg.read_text())
        cfg["folders"][0]["worktree"] = recipe
        self.cfg.write_text(json.dumps(cfg))
        ccs._CONFIG = None

    def test_env_recipe_sets_per_worktree_keys_in_the_named_files(self):
        # visited.to: REDIS_NAMESPACE keeps two stacks on one Redis apart (queues included)
        self.set_recipe({"env": {".env": {"REDIS_NAMESPACE": "vto:development-{ticket}-{n}"},
                                 "backend/.env.test": {"REDIS_NAMESPACE": "vto:test-{ticket}-{n}"}}})
        code, out = self.run_cmd(ccs.cmd_worktree_new, ["SET-14", str(self.repo)])
        self.assertEqual(code, 0, out)
        wt = self.root / "app" / "SET-14" / "1"
        self.assertTrue((wt / ".env").read_text().endswith("REDIS_NAMESPACE=vto:development-SET-14-1\n"))
        self.assertEqual((wt / "backend" / ".env.test").read_text(), "PORT=2\nREDIS_NAMESPACE=vto:test-SET-14-1\n")
        (wt / ".env").write_text("REDIS_NAMESPACE=old\nX=1\nDB_NAME=visited\nREDIS_DB=0\n")
        self.run_cmd(ccs.cmd_worktree_db, [str(wt)])
        # the key is replaced in place; a recipe without database/redis leaves those alone
        # (live 2026-12-31: VIS-36's `csm worktree db` renamed DB_NAME it never asked for)
        self.assertEqual((wt / ".env").read_text(),
                         "REDIS_NAMESPACE=vto:development-SET-14-1\nX=1\nDB_NAME=visited\nREDIS_DB=0\n")
        self.assertNotIn("REDIS_NAMESPACE", (self.repo / ".env").read_text())  # main checkout untouched

    def test_profile_check_validates_the_env_recipe(self):
        self.set_recipe({"env": {"../escape/.env": {"K": "v"}, "ok/.env": {"bad key": "v", "K": "{nope}"}}})
        problems = " ".join(ccs.check_profiles())
        self.assertIn("../escape/.env", problems)
        self.assertIn("bad key", problems)
        self.assertIn("{nope}", problems)

    def test_new_applies_the_recipe(self):
        cfg = json.loads(self.cfg.read_text())
        cfg["folders"][0]["worktree"] = {"database": True, "redis": True}
        self.cfg.write_text(json.dumps(cfg))
        ccs._CONFIG = None
        code, out = self.run_cmd(ccs.cmd_worktree_new, ["SET-14", str(self.repo)])
        self.assertEqual(code, 0, out)
        self.assertIn("DB_NAME=visited_set_14_1\n", (self.root / "app" / "SET-14" / "1" / ".env").read_text())


class NextRoundCase(RepoBase):
    """`csm worktree next`: the next round moves the folder and starts TICKET/N+1."""

    def setUp(self):
        super().setUp()
        self.run_cmd(ccs.cmd_worktree_new, ["SET-12", str(self.repo)])
        self.wt1 = self.root / "app" / "SET-12" / "1"
        self.wt2 = self.root / "app" / "SET-12" / "2"

    def commit(self, wt, name, push=True):
        (wt / name).write_text("x\n")
        git(wt, "add", name)
        git(wt, "commit", "-q", "-m", name)
        if push:
            git(wt, "push", "-q", "origin", git(wt, "branch", "--show-current"))

    def test_next_moves_the_folder_and_starts_the_next_branch_from_origin_main(self):
        self.commit(self.wt1, "round1.txt")
        (self.wt1 / "node_modules").mkdir()
        (self.wt1 / "node_modules" / "kept").write_text("x\n")
        self.commit(self.repo, "on-main.txt")
        code, out = self.run_cmd(ccs.cmd_worktree_next, ["SET-12/1", str(self.repo)])
        self.assertEqual(code, 0, out)
        self.assertFalse(self.wt1.exists())
        self.assertEqual(git(self.wt2, "branch", "--show-current"), "SET-12/2")
        self.assertTrue((self.wt2 / "on-main.txt").exists())        # fresh origin/main
        self.assertFalse((self.wt2 / "round1.txt").exists())
        self.assertTrue((self.wt2 / "node_modules" / "kept").exists())  # installs survive
        self.assertEqual((self.wt2 / ".env").read_text(), "PORT=1\n")
        self.assertEqual(git(self.repo, "branch", "--list", "SET-12/1"), "")  # pushed: safe to drop
        self.assertIn("SET-12/2.001", out)

    def test_next_refuses_uncommitted_files(self):
        (self.wt1 / "work.txt").write_text("x\n")
        code, out = self.run_cmd(ccs.cmd_worktree_next, ["SET-12/1", str(self.repo)])
        self.assertEqual(code, 1)
        self.assertIn("work.txt", out)
        self.assertTrue(self.wt1.exists())

    def test_next_refuses_commits_that_are_not_pushed(self):
        self.commit(self.wt1, "local.txt", push=False)
        code, out = self.run_cmd(ccs.cmd_worktree_next, ["SET-12/1", str(self.repo)])
        self.assertEqual(code, 1)
        self.assertIn("1 commit", out)
        self.assertTrue(self.wt1.exists())

    def test_next_refuses_while_another_process_works_in_the_folder(self):
        p = subprocess.Popen(["sleep", "30"], cwd=self.wt1)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        code, out = self.run_cmd(ccs.cmd_worktree_next, ["SET-12/1", str(self.repo)])
        self.assertEqual(code, 1)
        self.assertIn(f"sleep (pid {p.pid})", out)

    def test_next_moves_the_slot_lease(self):
        from unittest import mock
        with mock.patch.object(ccs, "_listening_ports", return_value=set()):
            self.run_cmd(ccs.cmd_worktree_up, [str(self.wt1)])
        self.run_cmd(ccs.cmd_worktree_next, ["SET-12/1", str(self.repo)])
        self.assertEqual(ccs._lent_slot(os.path.realpath(self.repo), self.wt2), 1)


if __name__ == "__main__":
    unittest.main()
