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


class WorktreeCase(unittest.TestCase):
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

    def test_discard_drops_uncommitted_files_but_keeps_the_commit_check(self):
        wt = self.wt()
        (wt / "work.txt").write_text("x\n")
        code, out = self.run_cmd(ccs.cmd_worktree_remove, ["SET-12/1", str(self.repo), "--discard"])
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


if __name__ == "__main__":
    unittest.main()
