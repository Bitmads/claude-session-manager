#!/usr/bin/env python3
"""Session cache, collapsed groups and picker keys. stdlib only.

Run:  python3 -m unittest discover -s tests -v
"""

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest
import importlib.machinery
import importlib.util

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("ccs_picker", str(_ROOT / "cc-sessions"))
_spec = importlib.util.spec_from_loader("ccs_picker", _loader)
ccs = importlib.util.module_from_spec(_spec)
_loader.exec_module(ccs)


def rec(kind, ts=None, **kw):
    d = {"type": kind, "sessionId": "S1"}
    if ts:
        d["timestamp"] = ts
    d.update(kw)
    return json.dumps(d) + "\n"


def user(text, ts, cwd="/w/a", branch="main"):
    return rec("user", ts, cwd=cwd, gitBranch=branch, message={"role": "user", "content": text})


def assistant(ts, tokens, cwd="/w/a", branch="main"):
    return rec("assistant", ts, cwd=cwd, gitBranch=branch,
               message={"role": "assistant", "usage": {"input_tokens": tokens,
                                                       "cache_read_input_tokens": 0,
                                                       "cache_creation_input_tokens": 0}})


class CacheCase(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.proj = self.tmp / "projects" / "-w-a"
        self.proj.mkdir(parents=True)
        self.orig = ccs.PROJECTS_DIR
        ccs.PROJECTS_DIR = self.tmp / "projects"
        self.cache_file = self.tmp / "sessions.json"
        self.f = self.proj / "S1.jsonl"

    def tearDown(self):
        ccs.PROJECTS_DIR = self.orig
        shutil.rmtree(self.tmp)

    def write(self, text, mode="w"):
        with open(self.f, mode) as fh:
            fh.write(text)

    def rows(self, cache=None, full=True):
        c = cache or ccs.SessionCache.load(self.cache_file)
        c.refresh()
        if full:
            for k in c.pending():
                c.complete_one(k)
        c.save()
        return c, {r["transcript"]: r for r in c.sessions()}

    def full(self):
        return ccs._parse_full(self.f, self.proj.name)


class TestSessionCache(CacheCase):
    def test_incremental_equals_full_parse(self):
        self.write(rec("custom-title", customTitle="SET-1/1.001: A") + user("first question", "2026-12-01T10:00:00Z")
                   + assistant("2026-12-01T10:00:05Z", 5000))
        c, _ = self.rows()
        self.write(user("second", "2026-12-01T11:00:00Z", cwd="/w/b", branch="SET-1/1")
                   + assistant("2026-12-01T11:00:09Z", 3000, cwd="/w/b", branch="SET-1/1")
                   + rec("custom-title", customTitle="SET-1/1.002: A"), "a")
        c2, rows = self.rows(ccs.SessionCache.load(self.cache_file))
        r = rows[str(self.f)]
        self.assertEqual(r, self.full())
        self.assertEqual(r["msg_count"], 4)
        self.assertEqual(r["ctx_tokens"], 5000)          # peak, not the latest 3000
        self.assertEqual(r["title"], "SET-1/1.002: A")
        self.assertEqual((r["cwd"], r["branch"]), ("/w/b", "SET-1/1"))  # where it ended up
        self.assertEqual(r["last_ts"], "2026-12-01T11:00:09Z")
        self.assertEqual(r["last_user_msg"], "second")
        self.assertEqual(r["first_ts"], "2026-12-01T10:00:00Z")

    def test_unchanged_file_is_not_read_again(self):
        self.write(user("hello there", "2026-12-01T10:00:00Z"))
        c, _ = self.rows()
        c2 = ccs.SessionCache.load(self.cache_file)
        orig = ccs._parse_from
        ccs._parse_from = lambda *a: self.fail("unchanged file parsed again")
        try:
            self.assertFalse(c2.refresh())
        finally:
            ccs._parse_from = orig

    def test_partial_last_line_waits_for_its_end(self):
        self.write(user("hello there", "2026-12-01T10:00:00Z") + '{"type":"user","timestamp":"2026-12-01T10:')
        c, rows = self.rows()
        self.assertEqual(rows[str(self.f)]["msg_count"], 1)
        self.write('05:00Z","message":{"content":"finished line"}}\n', "a")
        c, rows = self.rows(c)
        self.assertEqual(rows[str(self.f)]["msg_count"], 2)
        self.assertEqual(rows[str(self.f)], self.full())

    def test_rewritten_or_shrunk_file_is_parsed_again(self):
        self.write(user("one one", "2026-12-01T10:00:00Z") + user("two two", "2026-12-01T10:01:00Z"))
        c, _ = self.rows()
        self.write(user("ONE ONE", "2026-12-01T10:00:00Z") + user("two two", "2026-12-01T10:01:00Z")
                   + user("three", "2026-12-01T10:02:00Z"))  # same prefix length, other bytes
        c, rows = self.rows(c)
        self.assertEqual(rows[str(self.f)], self.full())
        self.write(user("only", "2026-12-01T10:00:00Z"))  # shrank
        c, rows = self.rows(c)
        self.assertEqual(rows[str(self.f)]["msg_count"], 1)

    def test_deleted_file_leaves_the_list(self):
        self.write(user("hello there", "2026-12-01T10:00:00Z"))
        c, rows = self.rows()
        self.assertIn(str(self.f), rows)
        self.f.unlink()
        c, rows = self.rows(c)
        self.assertEqual(rows, {})

    def test_broken_cache_entry_is_rebuilt(self):
        self.write(user("hello there", "2026-12-01T10:00:00Z"))
        c, _ = self.rows()
        data = json.loads(self.cache_file.read_text())
        entry = data["files"][str(self.f)]
        del entry["totals"]
        entry["size"] = -1
        self.cache_file.write_text(json.dumps(data))
        c, rows = self.rows(ccs.SessionCache.load(self.cache_file))
        self.assertEqual(rows[str(self.f)], self.full())

    def test_unreadable_transcript_is_reported_not_hidden(self):
        self.write("not json at all\n")
        c, rows = self.rows()
        self.assertEqual(rows, {})
        self.assertIn(str(self.f), c.errors)

    def test_quick_read_of_a_big_file(self):
        pad = "x" * 70000  # a hook output line longer than the head window
        self.write(rec("custom-title", customTitle="OLD") + rec("attachment", "2026-12-01T09:59:00Z", content=pad)
                   + user("question one", "2026-12-01T10:00:00Z", cwd="/w/first")
                   + "".join(assistant(f"2026-12-01T10:{i:02d}:00Z", 9000) for i in range(1, 50))
                   + rec("attachment", "2026-12-01T10:59:00Z", content=pad + pad)
                   + user("the last question", "2026-12-01T11:00:00Z", cwd="/w/last")
                   + assistant("2026-12-01T11:00:30Z", 4000, cwd="/w/last")
                   + rec("custom-title", customTitle="SET-9/1.004: Big"))
        c = ccs.SessionCache.load(self.cache_file)
        c.refresh()
        lite = c.sessions()[0]
        self.assertFalse(lite["complete"])
        self.assertEqual(c.pending(), [str(self.f)])
        self.assertEqual(lite["title"], "SET-9/1.004: Big")
        self.assertEqual(lite["cwd"], "/w/last")
        self.assertEqual(lite["last_ts"], "2026-12-01T11:00:30Z")
        self.assertEqual(lite["first_ts"], "2026-12-01T09:59:00Z")
        self.assertEqual(lite["last_user_msg"], "the last question")
        self.assertIsNone(lite["msg_count"])
        self.assertEqual(lite["ctx_tokens"], 4000)       # current, until the full pass
        c.complete_one(str(self.f))
        full = c.sessions()[0]
        self.assertEqual(full, self.full())
        self.assertEqual(full["ctx_tokens"], 9000)
        self.assertEqual(full["msg_count"], 52)

    def test_quick_read_last_prompt_fallback(self):
        pad = "y" * 140000
        self.write(user("early question", "2026-12-01T10:00:00Z")
                   + rec("user", "2026-12-01T10:00:01Z", message={"content": [{"type": "tool_result", "content": pad}]})
                   + rec("last-prompt", lastPrompt="early question"))
        c = ccs.SessionCache.load(self.cache_file)
        c.refresh()
        self.assertEqual(c.sessions()[0]["last_user_msg"], "early question")


def S(sid, title, ts, project="-w-a", cwd="/w/a"):
    return {"session_id": sid, "title": title, "renamed": True, "auto_named": False,
            "task_key": ccs.extract_task_key(title), "project": project, "cwd": cwd,
            "last_ts": ts, "ctx_tokens": 1000, "msg_count": 3, "transcript": f"/x/{sid}.jsonl"}


class TestGroups(unittest.TestCase):
    def setUp(self):
        self.notes = ccs.NOTES_DIR
        ccs.NOTES_DIR = pathlib.Path(tempfile.mkdtemp())
        self.sessions = [
            S("a1", "SET-1/1.001: Alpha", "2026-12-01T10:00:00Z"),
            S("a2", "SET-1/1.002: Alpha", "2026-12-02T10:00:00Z"),
            S("a3", "SET-1/1.003: Alpha", "2026-12-03T10:00:00Z"),
            S("b1", "SET-2/1.001: Beta", "2026-12-02T12:00:00Z"),
        ]

    def tearDown(self):
        shutil.rmtree(ccs.NOTES_DIR)
        ccs.NOTES_DIR = self.notes

    def plain(self, rows):
        return [ccs.ANSI_RE.sub("", r["name_str"]).strip() for r in rows if not r["is_header"]]

    def test_closed_group_is_one_row_with_its_newest_session(self):
        rows = [r for r in ccs._build_rows(self.sessions, "all", 0) if not r["is_header"]]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["sid"], "a3")
        self.assertEqual(rows[0]["group"], "SET-1/1: Alpha")
        self.assertIn("▸ SET-1/1.003: Alpha  (3)", self.plain(rows)[0])
        self.assertIsNone(rows[1]["group"])  # one session: no group to open

    def test_open_group_lists_every_session(self):
        rows = [r for r in ccs._build_rows(self.sessions, "all", 0, {"SET-1/1: Alpha"}) if not r["is_header"]]
        self.assertEqual([r["sid"] for r in rows], ["a3", "a3", "a2", "a1", "b1"])
        self.assertTrue(rows[0]["expanded"])
        self.assertEqual([r["parent"] for r in rows[1:4]], ["SET-1/1: Alpha"] * 3)

    def test_search_opens_groups_with_matches_only(self):
        rows = [r for r in ccs._build_rows(self.sessions, "all", 0, (), "1.002") if not r["is_header"]]
        self.assertEqual([r["sid"] for r in rows], ["a2"])  # one match: one row
        rows = [r for r in ccs._build_rows(self.sessions, "all", 0, (), "Alpha") if not r["is_header"]]
        self.assertEqual([r["sid"] for r in rows], ["a3", "a3", "a2", "a1"])
        self.assertTrue(rows[0]["expanded"])
        rows = ccs._build_rows(self.sessions, "all", 0, (), "zzzz")
        self.assertTrue(rows[0]["is_header"])

    def test_flat_view_has_every_session(self):
        rows = [r for r in ccs._build_rows(self.sessions, "all", 2) if not r["is_header"]]
        self.assertEqual([r["sid"] for r in rows], ["a3", "b1", "a2", "a1"])

    def test_all_groups(self):
        self.assertEqual(ccs._all_groups(self.sessions, "all"), {"SET-1/1: Alpha"})


class FakeScreen:
    def __init__(self, keys):
        self.keys = list(keys)

    def timeout(self, ms):
        pass

    def getch(self):
        return self.keys.pop(0) if self.keys else -1


class TestKeys(unittest.TestCase):
    A = ccs._key_action

    def test_letters_digits_and_punctuation_search(self):
        for c in "hnrmsdpukq/?jz09 -":
            self.assertEqual(ccs._key_action(ord(c)), "type", c)

    def test_alt_letters_are_commands(self):
        for c, act in {"h": "hop", "n": "new", "r": "rename", "m": "note", "s": "status",
                       "d": "delete", "p": "panel", "u": "refresh", "k": "help"}.items():
            self.assertEqual(ccs._key_action(ccs.ALT | ord(c)), act)
            self.assertEqual(ccs._key_action(ccs.ALT | ord(c.upper())), act)  # Shift / Caps Lock
        self.assertIsNone(ccs._key_action(ccs.ALT | ord("z")))
        self.assertIsNone(ccs._key_action(ccs.ALT | ord("1")))  # Alt+digits stay free

    def test_old_ctrl_command_keys_are_gone(self):
        for code in (6, 7, 20, 5, 15, 19, 24, 18):  # 4 (Ctrl+D) now pages down
            self.assertIsNone(ccs._key_action(code))

    def test_movement_groups_and_mode_keys(self):
        k = ccs.curses
        for code, act in {k.KEY_UP: "up", k.KEY_DOWN: "down", k.KEY_PPAGE: "pgup", k.KEY_NPAGE: "pgdn",
                          k.KEY_HOME: "home", k.KEY_END: "end", k.KEY_RIGHT: "expand",
                          k.KEY_LEFT: "collapse", k.KEY_SRIGHT: "expand_all",
                          k.KEY_SLEFT: "collapse_all", 10: "open", 9: "scope",
                          k.KEY_BTAB: "view", 27: "esc", 127: "backspace", 3: "quit",
                          21: "pgup", 4: "pgdn"}.items():
            self.assertEqual(ccs._key_action(code), act)

    def test_getkey_reads_esc_prefix_as_alt(self):
        self.assertEqual(ccs._getkey(FakeScreen([27, ord("h")]), 1000), ccs.ALT | ord("h"))
        self.assertEqual(ccs._getkey(FakeScreen([27]), 1000), 27)       # lone Esc
        self.assertEqual(ccs._getkey(FakeScreen([ord("h")]), 1000), ord("h"))

    def test_getkey_raw_key_sequences_never_become_text(self):
        seq = lambda s: [27] + [ord(c) for c in s]
        self.assertEqual(ccs._getkey(FakeScreen(seq("[1~")), 1000), ccs.curses.KEY_HOME)
        self.assertEqual(ccs._getkey(FakeScreen(seq("OF")), 1000), ccs.curses.KEY_END)
        self.assertEqual(ccs._getkey(FakeScreen(seq("[1;2C")), 1000), ccs.curses.KEY_SRIGHT)
        screen = FakeScreen(seq("[15;5~") + [ord("a")])  # unknown (Ctrl+F5): dropped whole
        self.assertEqual(ccs._getkey(screen, 1000), -1)
        self.assertEqual(ccs._getkey(screen, 1000), ord("a"))

    def test_every_command_in_help(self):
        listed = " ".join(k for k, _ in ccs._HELP)
        for c in "HNRMSDPUK":
            self.assertIn(f"Alt+{c}", listed)



class StartFolder(unittest.TestCase):
    """A hop, resume or picker Enter starts where the session started, not where it ended up."""

    def test_full_quick_and_cached_rows_keep_the_start_folder(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        f = pathlib.Path(tmp.name) / "proj" / "S1.jsonl"
        f.parent.mkdir()
        f.write_text(user("first prompt here", "2026-12-31T01:00:00Z", cwd="/w/repo")
                     + assistant("2026-12-31T01:00:05Z", 10, cwd="/w/repo/apps/mobile"))
        row = ccs._parse_full(f, "proj")
        self.assertEqual((row["start_cwd"], row["cwd"]), ("/w/repo", "/w/repo/apps/mobile"))
        lite = ccs._session_row(f, "proj", ccs._parse_lite(f, f.stat().st_size), False)
        self.assertEqual(lite["start_cwd"], "/w/repo")
        tot = ccs._new_totals()
        off = ccs._parse_from(f, tot, 0)
        with open(f, "a") as fh:
            fh.write(user("later prompt", "2026-12-31T02:00:00Z", cwd="/w/repo/backend"))
        ccs._parse_from(f, tot, off)  # incremental: the start folder never moves
        self.assertEqual(tot["start_cwd"], "/w/repo")

    def test_old_cache_version_is_rebuilt(self):
        # entries saved before start_cwd existed have no such total
        self.assertGreaterEqual(ccs._SESSION_CACHE_VERSION, 2)


class PickerExit(unittest.TestCase):
    def test_new_session_from_the_picker_returns_after_its_chain(self):
        # Alt+N: _start_new attaches and returns; cmd_pick must not then look for a session id
        class Cache:
            errors = {}
            @classmethod
            def load(cls): return cls()
            def refresh(self): pass
            def sessions(self): return [{"session_id": "x"}]
            def pending(self): return []
            def save(self): pass
        started = []
        names = ("SessionCache", "_run_curses", "_start_new", "_bg_refresh", "_load_open_groups", "_save_open_groups")
        old = {n: getattr(ccs, n) for n in names}
        ccs.SessionCache, ccs._bg_refresh = Cache, (lambda st, ev: None)
        ccs._run_curses = lambda fn: {"new_title": "SET-9/1.001: New"}
        ccs._start_new = lambda title: started.append(title)
        ccs._load_open_groups, ccs._save_open_groups = (lambda: set()), (lambda g: None)
        try:
            ccs.cmd_pick()
        finally:
            for n, v in old.items():
                setattr(ccs, n, v)
        self.assertEqual(started, ["SET-9/1.001: New"])

    def test_concurrent_saves_use_their_own_temp_files(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cache = ccs.SessionCache(pathlib.Path(tmp.name) / "sessions.json")
        cache.dirty = True
        names, orig = [], ccs.os.replace
        ccs.os.replace = lambda a, b: (names.append(str(a)), orig(a, b))[1]
        try:
            import threading
            t = threading.Thread(target=cache.save)
            t.start(); t.join()
            cache.dirty = True
            cache.save()
        finally:
            ccs.os.replace = orig
        self.assertEqual(len(set(names)), 2, names)


class PickerFlow(unittest.TestCase):
    """The picker starts sessions the csm way: background + attach, so hops stay in the tab."""

    def pick(self, selected, env=None):
        class Cache:
            errors = {}
            @classmethod
            def load(cls): return cls()
            def refresh(self): pass
            def sessions(self): return [{"session_id": "x"}]
            def pending(self): return []
            def save(self): pass
        calls = []
        names = ("SessionCache", "_run_curses", "_bg_refresh", "_load_open_groups", "_save_open_groups",
                 "_resume_session", "_hop_session", "cmd_attach")
        old = {n: getattr(ccs, n) for n in names}
        old_exec, old_env = ccs.os.execvp, dict(os.environ)
        ccs.SessionCache, ccs._bg_refresh = Cache, (lambda st, ev: None)
        ccs._run_curses = lambda fn: selected
        ccs._load_open_groups, ccs._save_open_groups = (lambda: set()), (lambda g: None)
        ccs._resume_session = lambda m, query=None: calls.append(("resume", m["session_id"]))
        ccs._hop_session = lambda m, **kw: (calls.append(("hop", m["session_id"], kw.get("background"))), "beef1234")[1]
        ccs.cmd_attach = lambda prefix, wait=180, first=None: calls.append(("attach", prefix, first))
        ccs.os.execvp = lambda f, a: calls.append(("exec", a))
        os.environ.update(env or {})
        try:
            ccs.cmd_pick()
        finally:
            for n, v in old.items():
                setattr(ccs, n, v)
            ccs.os.execvp = old_exec
            os.environ.clear()
            os.environ.update(old_env)
        return calls

    def test_enter_resumes_in_the_background_and_attaches(self):
        calls = self.pick({"session_id": "S1", "title": "SET-7/2.003: Saves", "cwd": "/tmp"},
                          {"CSM_FOREGROUND": "0"})
        self.assertEqual(calls, [("resume", "S1")])

    def test_enter_in_foreground_mode_is_plain_claude_resume(self):
        calls = self.pick({"session_id": "S1", "title": "SET-7/2.003: Saves", "cwd": "/tmp"},
                          {"CSM_FOREGROUND": "1"})
        self.assertEqual(calls, [("exec", ["claude", "--resume", "S1", "--settings", '{"env": {"CLAUDE_CODE_TASK_LIST_ID": "csm-SET-7-2"}}'])])

    def test_alt_h_hops_in_the_background_and_attaches_the_new_session(self):
        src = {"session_id": "S1", "title": "SET-7/2.003: Saves", "cwd": "/tmp"}
        calls = self.pick({"hop": src, "message": None}, {"CSM_FOREGROUND": "0"})
        self.assertEqual(calls, [("hop", "S1", True), ("attach", "SET-7/2", "beef1234")])


class WorktreeSessions(unittest.TestCase):
    """Sessions that ran in a repo's worktrees belong to that repo in the picker."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = pathlib.Path(self.tmp.name)
        self.repo, self.root = t / "dev" / "visited.to", t / "worktrees"
        (self.repo / "backend").mkdir(parents=True)
        (self.root / "visited.to" / "VIS-35" / "1").mkdir(parents=True)
        old_root, old_cwd = ccs._worktree_root, os.getcwd()
        ccs._worktree_root = lambda: str(self.root)
        self.addCleanup(lambda: (setattr(ccs, "_worktree_root", old_root), os.chdir(old_cwd)))
        self.wt_session = {"title": "VIS-35/1.004: Mobile", "project": "-x-worktrees-visited-to-VIS-35-1",
                           "start_cwd": str(self.root / "visited.to" / "VIS-35" / "1"),
                           "cwd": str(self.root / "visited.to" / "VIS-35" / "1" / "app")}
        self.main_session = {"title": "VIS-36/1.002: Server", "project": "-x-dev-visited-to",
                             "start_cwd": str(self.repo), "cwd": str(self.repo / "backend")}
        self.other = {"title": "CAP-1/1.001: Other", "project": "-x-dev-open-captions",
                      "start_cwd": str(t / "dev" / "open-captions"), "cwd": str(t / "dev" / "open-captions")}

    def test_current_scope_has_the_repos_worktree_sessions(self):
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        os.chdir(self.repo)
        got = ccs._filter_scope([self.wt_session, self.main_session, self.other], "current")
        self.assertEqual([s["title"] for s in got], ["VIS-35/1.004: Mobile", "VIS-36/1.002: Server"])

    def test_worktree_sessions_show_under_their_repo(self):
        self.assertEqual(ccs._session_label(self.wt_session), "visited.to")
        self.assertEqual(ccs._session_label(self.main_session), "visited.to")

if __name__ == "__main__":
    unittest.main()
