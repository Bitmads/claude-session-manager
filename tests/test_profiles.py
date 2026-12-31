#!/usr/bin/env python3
"""
Tests for project profiles and port blocks (csm profile / csm ports), stdlib only.

Run:  python3 -m unittest discover -s tests -v
"""

import io
import os
import json
import pathlib
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

from test_csm import ccs, _reset_config


class _ProfileCase(unittest.TestCase):
    """A temp folder with two projects, a vault with two notes, and a csm.json built per test."""

    def setUp(self):
        _reset_config()
        self.tmp = tempfile.TemporaryDirectory()
        t = pathlib.Path(self.tmp.name)
        self.app = t / "app"
        self.other = t / "other"
        self.vault = t / "vault"
        for d in (self.app / "sub", self.other, self.vault / "Projects"):
            d.mkdir(parents=True)
        (self.vault / "Projects" / "Meetings.md").write_text("# Meetings\n")
        (self.vault / "Projects" / "Bugs.md").write_text("# Bugs\n")
        self.cfg_file = t / "csm.json"
        os.environ["CSM_CONFIG"] = str(self.cfg_file)
        self.write(self.base_config())

    def tearDown(self):
        _reset_config()
        self.tmp.cleanup()

    def base_config(self):
        return {
            "vault": str(self.vault),
            "me": {"github": "someone", "git_emails": ["a@example.com"]},
            "connections": {
                "lin": {"type": "linear", "token_env": "X", "prefixes": ["SET"]},
                "chat1": {"type": "slack", "via": "mcp", "workspace": "Acme"},
            },
            "folders": [
                {"path": str(self.app), "name": "app", "connection": "lin", "scope": "SET",
                 "chat": {"connection": "chat1", "channels": ["#dev"]},
                 "notes": {"meetings": "Projects/Meetings.md", "bugs": "Projects/Bugs.md"},
                 "ports": {"block": 1, "extra": {"otel_grpc": 40}},
                 "git": {"push": False, "changelogs_in_git": False}},
                {"path": str(self.other), "ports": {"block": 2}, "git": {"push": True}},
            ],
        }

    def write(self, cfg):
        self.cfg_file.write_text(json.dumps(cfg))
        ccs._CONFIG = None  # not _reset_config(): that also drops CSM_CONFIG
        os.environ["CSM_CONFIG"] = str(self.cfg_file)

    def run_cmd(self, fn, *args):
        buf = io.StringIO()
        code = 0
        with redirect_stdout(buf):
            try:
                fn(*args)
            except SystemExit as e:
                code = e.code or 0
        return code, buf.getvalue()


class TestPorts(_ProfileCase):
    def test_block_offsets_and_extra(self):
        ports = ccs.project_ports(ccs.folder_for(str(self.app)))
        self.assertEqual(ports, {"web": 20100, "mysql": 20106, "mail": 20125, "api": 20130,
                                 "postgres": 20132, "redis": 20133, "otel_grpc": 20140})

    def test_same_offsets_in_every_project(self):
        a = ccs.project_ports(ccs.folder_for(str(self.app)))
        b = ccs.project_ports(ccs.folder_for(str(self.other)))
        self.assertEqual(b["postgres"] - a["postgres"], 100)
        self.assertNotIn("otel_grpc", b)

    def test_worktree_slots(self):
        # main keeps offsets 0-49; five worktree slots of 10 ports fill 50-99
        p = ccs.resolve_profile(ccs.folder_for(str(self.app)))["ports"]
        self.assertEqual(p["worktrees"], [[20150, 20159], [20160, 20169], [20170, 20179],
                                          [20180, 20189], [20190, 20199]])
        self.assertTrue(all(o < 50 for o in ccs._ports_cfg()["offsets"].values()))
        code, out = self.run_cmd(ccs.cmd_ports, [str(self.app)])
        self.assertIn("worktree slots: 1 20150-20159, 2 20160-20169, 3 20170-20179, "
                      "4 20180-20189, 5 20190-20199", out)

    def test_no_block_no_ports(self):
        self.assertEqual(ccs.project_ports({"path": "/x"}), {})

    def test_max_block_stays_below_the_dynamic_range(self):
        c = ccs._ports_cfg()
        last = c["base"] + ccs._max_block() * c["size"] + c["size"] - 1
        self.assertLess(last, c["limit"])
        self.assertGreaterEqual(last + c["size"], c["limit"])
        self.assertEqual(ccs._max_block(), 126)

    def test_env_lines(self):
        prof = ccs.resolve_profile(ccs.folder_for(str(self.app)))
        env = ccs._ports_env(prof)
        self.assertIn("PORT_POSTGRES=20132\n", env)
        self.assertIn("PORT_OTEL_GRPC=20140\n", env)
        self.assertTrue(env.startswith("# Port block 1 (20100-20199) for app."))

    def test_save_writes_env_file_and_marks_applied(self):
        prof = ccs.resolve_profile(ccs.folder_for(str(self.app)))
        self.assertFalse(prof["ports"]["applied"])
        code, out = self.run_cmd(ccs.cmd_ports, [str(self.app), "--save"])
        self.assertEqual(code, 0)
        self.assertIn("PORT_WEB=20100", (self.app / ".env.ports").read_text())
        self.assertTrue(ccs.resolve_profile(ccs.folder_for(str(self.app)))["ports"]["applied"])

    def test_save_refuses_a_broken_config(self):
        cfg = self.base_config()
        cfg["folders"][1]["ports"]["block"] = 1  # clash
        self.write(cfg)
        with mock.patch("sys.stderr", io.StringIO()):
            code, _ = self.run_cmd(ccs.cmd_ports, [str(self.app), "--save"])
        self.assertEqual(code, 1)
        self.assertFalse((self.app / ".env.ports").exists())

    def test_free_blocks(self):
        code, out = self.run_cmd(ccs.cmd_ports_free)
        self.assertIn("Next free block: 3 (124 of 126 free); used: 1, 2", out)


class TestProfile(_ProfileCase):
    def test_longest_folder_match_and_subfolders(self):
        self.assertEqual(ccs.folder_for(str(self.app / "sub"))["name"], "app")
        self.assertIsNone(ccs.folder_for(str(self.app) + "x"))

    def test_route_still_uses_the_folder(self):
        self.assertEqual(ccs.route(None, str(self.app / "sub")), ("lin", "SET"))
        self.assertEqual(ccs.route(None, str(self.other)), (None, None))

    def test_resolve(self):
        p = ccs.resolve_profile(ccs.folder_for(str(self.app)))
        self.assertEqual(p["tracker"], {"connection": "lin", "type": "linear", "scope": "SET"})
        self.assertEqual(p["chat"], {"connection": "chat1", "type": "slack", "via": "mcp",
                                     "workspace": "Acme", "channels": ["#dev"]})
        self.assertEqual(p["notes"]["bugs"], str(self.vault / "Projects" / "Bugs.md"))
        self.assertEqual(p["git"], {"push": False, "changelogs_in_git": False})
        self.assertEqual(p["ports"]["range"], [20100, 20199])

    def test_git_defaults(self):
        p = ccs.resolve_profile(ccs.folder_for(str(self.other)))
        self.assertEqual(p["git"], {"push": True, "changelogs_in_git": True})
        self.assertEqual(p["name"], "other")
        self.assertNotIn("tracker", p)

    def test_summary_text(self):
        s = ccs.profile_summary(ccs.resolve_profile(ccs.folder_for(str(self.app))))
        self.assertIn("tracker: linear SET", s)
        self.assertIn("chat: slack Acme (via MCP): #dev", s)
        self.assertIn("not applied yet", s)
        self.assertIn("git: push blocked; changelogs local only", s)

    def test_json_output(self):
        code, out = self.run_cmd(ccs.cmd_profile, ["--json", str(self.app / "sub")])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["name"], "app")

    def test_all_json_has_me_and_projects(self):
        code, out = self.run_cmd(ccs.cmd_profile, ["--all", "--json"])
        d = json.loads(out)
        self.assertEqual(d["me"]["github"], "someone")
        self.assertEqual([p["name"] for p in d["projects"]], ["app", "other"])

    def test_no_profile_exits_1(self):
        with mock.patch("sys.stderr", io.StringIO()):
            code, _ = self.run_cmd(ccs.cmd_profile, [self.tmp.name])
        self.assertEqual(code, 1)


class TestCheck(_ProfileCase):
    def test_good_config_has_no_problems(self):
        self.assertEqual(ccs.check_profiles(), [])

    def problems_with(self, change):
        cfg = self.base_config()
        change(cfg)
        self.write(cfg)
        return '\n'.join(ccs.check_profiles())

    def test_block_clash_range_and_type(self):
        self.assertIn("already used", self.problems_with(lambda c: c["folders"][1]["ports"].update(block=1)))
        self.assertIn("1 to 126", self.problems_with(lambda c: c["folders"][1]["ports"].update(block=127)))
        self.assertIn("1 to 126", self.problems_with(lambda c: c["folders"][1]["ports"].update(block="2")))
        self.assertIn("1 to 126", self.problems_with(lambda c: c["folders"][1]["ports"].update(block=True)))

    def test_extra_offsets(self):
        self.assertIn("must be 40 to 49", self.problems_with(
            lambda c: c["folders"][0]["ports"]["extra"].update(otel_grpc=32)))
        self.assertIn("share offset 40", self.problems_with(
            lambda c: c["folders"][0]["ports"]["extra"].update(otel_http=40)))
        self.assertIn("standard service", self.problems_with(
            lambda c: c["folders"][0]["ports"]["extra"].update(redis=50)))
        # main's standard services sit below the extras (redis 33), so an extra there is out of range
        self.assertIn("must be 40 to 49", self.problems_with(
            lambda c: c["folders"][0]["ports"]["extra"].update(jaeger=33)))
        # 50-99 belong to the worktree slots, never to main's extras
        self.assertIn("must be 40 to 49", self.problems_with(
            lambda c: c["folders"][0]["ports"]["extra"].update(jaeger=50)))

    def test_scope_is_a_code_or_a_list(self):
        self.assertEqual(self.problems_with(lambda c: c["folders"][0].update(scope=["SET", "LAB"])), "")
        self.assertIn("scope must be", self.problems_with(lambda c: c["folders"][0].update(scope=7)))

    def test_references(self):
        self.assertIn("connection 'nope' does not exist", self.problems_with(
            lambda c: c["folders"][0].update(connection="nope")))
        self.assertIn("chat.connection must name a connection", self.problems_with(
            lambda c: c["folders"][0]["chat"].update(connection="nope")))
        self.assertIn("notes.bugs file not found", self.problems_with(
            lambda c: c["folders"][0]["notes"].update(bugs="Projects/Gone.md")))

    def test_keys_paths_names_and_git(self):
        self.assertIn("unknown keys colour", self.problems_with(lambda c: c["folders"][0].update(colour=1)))
        self.assertIn("folder does not exist", self.problems_with(
            lambda c: c["folders"][1].update(path=self.tmp.name + "/gone")))
        self.assertIn("same path", self.problems_with(
            lambda c: c["folders"][1].update(path=str(self.app), ports={"block": 9})))
        self.assertIn("name 'app' already used", self.problems_with(lambda c: c["folders"][1].update(name="app")))
        self.assertIn("git.push must be true or false", self.problems_with(
            lambda c: c["folders"][1]["git"].update(push="yes")))
        self.assertIn("unknown git key", self.problems_with(lambda c: c["folders"][1]["git"].update(pull=True)))

    def test_mcp_connection_with_token(self):
        self.assertIn("drop token_env", self.problems_with(
            lambda c: c["connections"]["chat1"].update(token_env="SLACK")))

    def test_check_command_exit_code(self):
        code, out = self.run_cmd(ccs.cmd_profile, ["--check"])
        self.assertEqual((code, out.strip().splitlines()[-1].split(" (")[0]), (0, "2 profiles, 0 problems"))


class TestSessionStartHook(_ProfileCase):
    def run_hook(self, cwd):
        payload = json.dumps({"hook_event_name": "SessionStart", "session_id": "t", "cwd": cwd,
                              "transcript_path": ""})
        with mock.patch.object(ccs, "INDEX_FILE", pathlib.Path(self.tmp.name, "index.jsonl")), \
             mock.patch.object(ccs, "shell_quiet", return_value=""), \
             mock.patch("sys.stdin", io.StringIO(payload)):
            return self.run_cmd(ccs.cmd_hook)[1]

    def test_prints_the_profile(self):
        out = self.run_hook(str(self.app / "sub"))
        self.assertIn("Project profile (app", out)
        self.assertIn("notes.meetings:", out)

    def test_silent_without_a_profile(self):
        self.assertNotIn("Project profile", self.run_hook(self.tmp.name))

    def test_broken_profile_does_not_break_the_hook(self):
        cfg = self.base_config()
        cfg["folders"][0]["chat"] = "oops"
        self.write(cfg)
        self.assertIn("unreadable", self.run_hook(str(self.app)))


class TestTasksJson(_ProfileCase):
    def test_json_keeps_the_assignee(self):
        task = {"key": "SET-1", "title": "T", "assignee": "Alex", "status": "Todo"}
        with mock.patch.object(ccs, "list_tasks", return_value=[ccs._norm_task(task)]):
            code, out = self.run_cmd(ccs.cmd_tasks, None, "lin", True)
        self.assertEqual(json.loads(out)[0]["assignee"], "Alex")


class TestConnectionsShowsMcp(_ProfileCase):
    def test_mcp_connection_is_not_called(self):
        with mock.patch.object(ccs, "make_source", side_effect=AssertionError("called")) as ms, \
             mock.patch.object(ccs, "_adapter_registry", return_value={}):
            ms.side_effect = ccs.TaskSourceError("no token")
            code, out = self.run_cmd(ccs.cmd_connections)
        self.assertIn("via MCP inside Claude sessions", out)
        self.assertEqual([c.args[0] for c in ms.call_args_list], ["lin"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
