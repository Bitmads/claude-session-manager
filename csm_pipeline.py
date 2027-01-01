"""csm pipeline: a chain of background Claude sessions, one per stage.

plan -> plan-check -> develop -> review -> qa -> handoff

Each stage session writes a report file whose first line is `VERDICT: done|blocked|redo`, then
runs `csm pipeline next` as its last action. `next` decides the following stage only from files
(the report exists, its first line, its required sections) and from state.json, which only this
code writes; what the agent says in chat never counts. It starts the next stage session, then
ends the current one. A blocked stage, an unreadable report or a guard stops the chain with
STOPPED.md in the state folder.

State: <pipelines root>/<repo folder name>/<TICKET>/ (state.json, goal.md, NN-<stage>.md
reports, NN-<stage>.prompt.md prompts). Root: $CSM_PIPELINES_DIR or ~/.claude/csm/pipelines.
"""
import importlib.machinery
import importlib.util
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime

HERE = pathlib.Path(os.path.realpath(__file__)).parent
STAGES_DIR = HERE / "pipeline" / "stages"

# One home for the stage graph and the guards.
PIPELINE = {
    "order": ["plan", "plan-check", "develop", "review", "qa", "handoff"],
    # A stage that may answer `VERDICT: redo`, and the stage it sends the work back to.
    "redo_to": {"plan-check": "plan", "review": "develop", "qa": "develop"},
    # Most sessions of one stage per pipeline (a redo past this stops the chain).
    "max_rounds": {"plan": 3, "develop": 3},
    # Most stage sessions per pipeline.
    "max_sessions": 12,
    # Headings (any level) every report of a stage must have.
    "sections": {
        "plan": ["Plan", "Files", "Tests"],
        "plan-check": ["Findings"],
        "develop": ["Changes", "Tests", "Commands run"],
        "review": ["Findings"],
        "qa": ["Results", "Coverage", "Goal check"],
        "handoff": ["What changed", "Proof", "Tests", "Risks", "Deploy and verify", "Open items"],
    },
    "permission_mode": "auto",
    # A report `next` cannot accept (missing, no verdict line, a missing heading, QA without
    # proof) goes back to its stage this many times to be fixed before the chain stops.
    "report_fixes": 2,
}
VERDICT_RE = re.compile(r"^VERDICT:\s*(done|blocked|redo)\s*$")

ccs = None  # the cc-sessions module; the csm router sets it, else it is loaded from HERE


def _ccs():
    global ccs
    if ccs is None:
        loader = importlib.machinery.SourceFileLoader("cc_sessions", str(HERE / "cc-sessions"))
        spec = importlib.util.spec_from_loader("cc_sessions", loader)
        ccs = importlib.util.module_from_spec(spec)
        loader.exec_module(ccs)
    return ccs


# ── State ────────────────────────────────────────────────────────────

def _root():
    return pathlib.Path(os.environ.get("CSM_PIPELINES_DIR")
                        or _ccs().CLAUDE_DIR / "csm" / "pipelines")


def _repo_name(cwd):
    """The main checkout's folder name, also from inside a linked worktree."""
    wt = _ccs().worktree_info(cwd)
    if wt:
        return os.path.basename(wt["main"])
    top = _ccs()._git(cwd, "rev-parse", "--show-toplevel").stdout.strip()
    return os.path.basename(top or os.path.abspath(cwd))


def _namespace(cwd, ticket):
    branch = _ccs()._git(cwd, "branch", "--show-current").stdout.strip()
    m = re.match(rf"^{re.escape(ticket)}/(\d+)$", branch)
    return int(m.group(1)) if m else 1


def state_dir(ticket, cwd):
    return _root() / _repo_name(cwd) / ticket


def _load(sdir):
    return json.loads((sdir / "state.json").read_text())


def _save(sdir, st):
    tmp = sdir / "state.json.tmp"
    tmp.write_text(json.dumps(st, indent=2) + "\n")
    os.replace(tmp, sdir / "state.json")


def _short(goal, width=40):
    line = " ".join(goal.split())
    if len(line) <= width:
        return line
    cut = line[:width].rsplit(" ", 1)[0]
    return cut or line[:width]


# ── Prompts ──────────────────────────────────────────────────────────

def stage_prompt_template(stage):
    return (STAGES_DIR / f"{stage}.md").read_text()


def _fill(text, values):
    """Replace {name} for known names only, so braces in code samples survive."""
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m.group(1), m.group(0))), text)


def _next_command(sdir):
    return (f"{shlex.quote(sys.executable)} {shlex.quote(str(_ccs().SCRIPT_DIR / 'cc-sessions'))} "
            f"pipeline next --state {shlex.quote(str(sdir))}")


def _previous(st, sdir):
    rows = [f"- {s['n']:02d} {s['stage']} ({s.get('verdict', 'no verdict')}): {sdir / s['report']}"
            for s in st["stages"][:-1]]
    return "\n".join(rows) or "- none, this is the first stage"


def _prompt(st, sdir, entry, feedback):
    values = {
        "ticket": st["ticket"], "goal": st["goal"], "state_dir": sdir, "worktree": st["cwd"],
        "stage": entry["stage"], "round": entry["round"], "report_path": sdir / entry["report"],
        "previous_reports": _previous(st, sdir), "goal_path": sdir / "goal.md",
        "feedback": feedback or "none", "next_command": _next_command(sdir),
        "sections": "\n".join(f"## {s}" for s in PIPELINE["sections"][entry["stage"]]),
    }
    body = stage_prompt_template(entry["stage"]) + "\n" + stage_prompt_template("_common")
    return _fill(body, values)


# ── Sessions ─────────────────────────────────────────────────────────

def _name(st, n, stage):
    nm = _ccs()._naming()
    groups = {"ticket": st["ticket"], "phase": str(st["namespace"]), "session": str(n),
              "title": f"{st['short']} [{stage}]"}
    return _ccs()._render_title(nm.get("full_template", ""), groups, nm.get("bump_field"))


def _launch(st, sdir, stage, feedback=None):
    """Append the next stage entry and start its background session. Returns an error or None."""
    n = len(st["stages"]) + 1
    entry = {"n": n, "stage": stage, "report": f"{n:02d}-{stage}.md",
             "round": sum(s["stage"] == stage for s in st["stages"]) + 1,
             "name": _name(st, n, stage), "started": datetime.now().isoformat(timespec="seconds")}
    st["stages"].append(entry)
    prompt = _prompt(st, sdir, entry, feedback)
    (sdir / f"{n:02d}-{stage}.prompt.md").write_text(prompt)
    r = subprocess.run(["claude", "--bg", "-n", entry["name"], "--permission-mode",
                        PIPELINE["permission_mode"]] + _ccs()._task_flags(entry["name"], "-pipeline") + [prompt],
                       cwd=st["cwd"], capture_output=True, text=True)
    if r.returncode != 0:
        st["stages"].pop()
        return f"could not start {entry['name']}: {(r.stderr or r.stdout).strip()}"
    parts = [p.strip() for p in (r.stdout.strip().splitlines() or [""])[0].split("·")]
    entry["id"] = parts[1] if len(parts) > 2 else ""
    print(f"started {entry['name']}" + (f" ({entry['id']})" if entry["id"] else ""))
    return None


def _notify(message):
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "csm pipeline", message], capture_output=True)


def _stop(st, sdir, reason):
    st["status"] = "stopped"
    cur = st["stages"][-1] if st["stages"] else {}
    _save(sdir, st)
    (sdir / "STOPPED.md").write_text(
        f"# Pipeline {st['ticket']} stopped\n\n{reason}\n\n"
        f"Last stage: {cur.get('name', 'none')}\n"
        f"Its session is still running: claude attach {cur.get('id', '?')}\n")
    print(f"csm pipeline: {st['ticket']} stopped: {reason}", file=sys.stderr)
    _notify(f"{st['ticket']} stopped: {reason}")


# ── Commands ─────────────────────────────────────────────────────────

def _stage_folder(ticket, cwd):
    """The folder every stage session works in. From a main checkout that is the ticket's
    worktree (made when missing): Claude Code moves a background session in a main checkout into
    a worktree before its first edit, so stages started there would not share one folder and
    review and qa would read code without the developer's changes. Unchanged inside a worktree,
    outside git, or where the repo lets background sessions edit in place (worktree.bgIsolation
    "none")."""
    c = _ccs()
    repo = c._main_checkout(cwd)
    if not repo or c.worktree_info(cwd) or c._claude_setting(repo, "worktree", "bgIsolation") == "none":
        return cwd
    branch = c._git(repo, "branch", "--show-current").stdout.strip()
    m = re.match(rf"^{re.escape(ticket)}/(\d+)$", branch)
    held = c._main_holds_branch(repo, ticket, m.group(1)) if m else ''
    if held:
        print(f"csm pipeline: {held}", file=sys.stderr)
        sys.exit(1)
    wt, err = c._ticket_worktree(repo, ticket)
    if err:
        print(f"csm pipeline: {err}", file=sys.stderr)
        sys.exit(1)
    print(f"worktree: {wt['path']} (branch {wt['branch']}); every stage works there")
    return str(wt["path"])


def start(ticket, goal, cwd):
    if not _ccs()._TICKET_RE.match(ticket or ""):
        print(f"csm pipeline: {ticket!r} is not a ticket (like SET-123)", file=sys.stderr)
        sys.exit(1)
    cwd = _stage_folder(ticket, os.path.abspath(cwd))
    sdir = state_dir(ticket, cwd)
    if (sdir / "state.json").exists():
        old = _load(sdir)
        if old.get("status") != "stopped" or old.get("stages"):
            print(f"csm pipeline: {ticket} already has a pipeline in {sdir}", file=sys.stderr)
            sys.exit(1)
        (sdir / "STOPPED.md").unlink(missing_ok=True)  # its first stage never started: start again
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "goal.md").write_text(goal.strip() + "\n")
    st = {"ticket": ticket, "goal": goal.strip(), "short": _short(goal), "cwd": cwd,
          "namespace": _namespace(cwd, ticket), "status": "running", "stages": [],
          "created": datetime.now().isoformat(timespec="seconds")}
    err = _launch(st, sdir, PIPELINE["order"][0])
    if err:
        _stop(st, sdir, err)
        sys.exit(1)
    _save(sdir, st)
    print(f"state: {sdir}")


def _missing_sections(text, stage):
    heads = {m.group(1).strip().lower() for m in re.finditer(r"^#{1,6}\s+(.+?)\s*#*\s*$", text, re.M)}
    return [s for s in PIPELINE["sections"][stage] if s.lower() not in heads]


def _section(text, name):
    """The body under the heading `name` (any level), up to the next heading of that level or
    higher; '' when missing. Lines inside ``` blocks are never headings (`# tests 12`)."""
    lines, out, level, fenced = text.split("\n"), [], None, False
    for line in lines:
        if line.lstrip().startswith("```"):
            fenced = not fenced
        m = None if fenced or line.lstrip().startswith("```") else re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if m and level is not None and len(m.group(1)) <= level:
            break
        if level is not None:
            out.append(line)
        elif m and m.group(2).strip().lower() == name.lower():
            level = len(m.group(1))
    return "\n".join(out)


COMMAND_BLOCK_RE = re.compile(r"```[^\n]*\n(.*?)```", re.S)


def _command_blocks(body):
    """[(commands, exit codes, expected exit)] of the fenced blocks in body that hold a `$ command`
    line. expected: the N of an `expected: exit N` line (a RED proof: the new test failing on the
    old code), else 0."""
    out = []
    for block in COMMAND_BLOCK_RE.findall(body):
        cmds = [ln[2:].strip() for ln in block.splitlines() if ln.startswith("$ ")]
        codes = [int(c) for c in re.findall(r"(?mi)^exit\s+(\d+)\s*$", block)]
        want = re.search(r"(?mi)^expected:\s*exit\s+(\d+)\s*$", block)
        if cmds:
            out.append((cmds, codes, int(want.group(1)) if want else 0))
    return out


def qa_proof_problems(text, verdict):
    """Why a QA report does not prove its verdict ([] = it does). Every verdict needs the
    commands with their output and exit codes under Results; `done` also needs every exit 0
    and real coverage percentages under Coverage."""
    problems = []
    blocks = _command_blocks(_section(text, "Results"))
    if not blocks:
        problems.append("Results has no command block (```, a `$ command` line, its output, `exit N`)")
    elif any(not codes for _, codes, _ in blocks):
        problems.append("a command block under Results has no `exit N` line")
    elif verdict == "done":
        failed = [c[0] for c, codes, want in blocks if any(x != want for x in codes)]
        if failed:
            problems.append(f"VERDICT: done, but these commands did not exit as expected: {', '.join(failed)} "
                            f"(a RED proof that should fail carries the line `expected: exit N`)")
        if len({c for cmds, _, want in blocks if want == 0 for c in cmds}) < 2:
            problems.append("Results shows fewer than two commands (the full test suite and the real build)")
    if verdict == "done" and not re.search(r"\d+(?:\.\d+)?\s*%", _section(text, "Coverage")):
        problems.append("Coverage has no coverage percentage (run the project's coverage tool)")
    return problems


def read_verdict(sdir, entry):
    """(verdict, reason, fixable): verdict is done|redo from a valid report, else blocked with
    why; fixable when the report itself is at fault (the stage can correct it and try again)."""
    path = sdir / entry["report"]
    if not path.is_file():
        return "blocked", f"report missing: {path}", True
    text = path.read_text()
    m = VERDICT_RE.match(text.split("\n", 1)[0].strip())
    if not m:
        return "blocked", f"first line of {path} is not `VERDICT: done|blocked|redo`", True
    missing = _missing_sections(text, entry["stage"])
    if missing:
        return "blocked", f"{path} lacks the section(s): {', '.join(missing)}", True
    if m.group(1) == "blocked":
        return "blocked", f"the {entry['stage']} stage is blocked: see {path}", False
    if m.group(1) == "redo" and entry["stage"] not in PIPELINE["redo_to"]:
        return "blocked", f"the {entry['stage']} stage cannot answer redo: see {path}", True
    if entry["stage"] == "qa":
        problems = qa_proof_problems(text, m.group(1))
        if problems:
            return "blocked", f"{path} does not prove `VERDICT: {m.group(1)}`: {'; '.join(problems)}", True
    return m.group(1), "", False


def decide(st, sdir):
    """('next', stage, feedback) | ('finish', None, None) | ('stop', None, reason)."""
    cur = st["stages"][-1]
    verdict, reason, _ = read_verdict(sdir, cur)
    cur["verdict"] = verdict
    if verdict == "blocked":
        return "stop", None, reason
    if verdict == "redo":
        stage, feedback = PIPELINE["redo_to"][cur["stage"]], str(sdir / cur["report"])
    else:
        order = PIPELINE["order"]
        i = order.index(cur["stage"])
        if i + 1 == len(order):
            return "finish", None, None
        stage, feedback = order[i + 1], None
    rounds = sum(s["stage"] == stage for s in st["stages"])
    limit = PIPELINE["max_rounds"].get(stage)
    if limit and rounds >= limit:
        return "stop", None, f"{cur['stage']} asked for another {stage} round after {limit} rounds"
    if len(st["stages"]) >= PIPELINE["max_sessions"]:
        return "stop", None, f"reached the limit of {PIPELINE['max_sessions']} stage sessions"
    return "next", stage, feedback


def _agent(session_id):
    """This session's row in `claude agents`, or None."""
    for a in _ccs()._agents():
        if a.get("sessionId") == session_id:
            return a
    return None


def _find_state(session_id, explicit=None):
    """The state folder of the pipeline whose current stage this session is."""
    if explicit:
        return pathlib.Path(explicit)
    name = (_agent(session_id) or {}).get("name")
    for f in _root().glob("*/*/state.json"):
        st = json.loads(f.read_text())
        if st.get("status") == "running" and st["stages"] and (
                st["stages"][-1]["name"] == name or (not name and st["cwd"] == os.getcwd())):
            return f.parent
    return None


def _caller_ok(st, session_id):
    """False when `claude agents` shows the caller under another name than the current stage."""
    me = _agent(session_id)
    return not (me and me.get("name") and me["name"] != st["stages"][-1]["name"])


def next(session_id, state=None):
    sdir = _find_state(session_id, state)
    if not sdir or not (sdir / "state.json").exists():
        print("csm pipeline next: no running pipeline has this session as its current stage",
              file=sys.stderr)
        sys.exit(1)
    st = _load(sdir)
    if st["status"] != "running" or "verdict" in st["stages"][-1] or not _caller_ok(st, session_id):
        msg = (f"{st['ticket']}: `pipeline next` from a session that is not the current stage "
               f"({st['stages'][-1]['name'] if st['stages'] else 'none'}, {st['status']}); nothing done")
        print(f"csm pipeline next: {msg}", file=sys.stderr)
        _notify(msg)
        sys.exit(1)
    cur = st["stages"][-1]
    _, reason, fixable = read_verdict(sdir, cur)
    if fixable and cur.get("fixes", 0) < PIPELINE["report_fixes"]:
        cur["fixes"] = cur.get("fixes", 0) + 1
        _save(sdir, st)
        print(f"csm pipeline next: report not accepted ({cur['fixes']} of {PIPELINE['report_fixes']}): {reason}. "
              f"Fix {sdir / cur['report']} and run this same command again.", file=sys.stderr)
        sys.exit(1)
    action, stage, extra = decide(st, sdir)
    if action == "stop":
        _stop(st, sdir, extra)
        return
    if action == "next":
        err = _launch(st, sdir, stage, extra)
        if err:
            _stop(st, sdir, err)
            return
    else:
        st["status"] = "finished"
        _notify(f"{st['ticket']} finished: {sdir / st['stages'][-1]['report']}")
        print(f"csm pipeline: {st['ticket']} finished; handoff: {sdir / st['stages'][-1]['report']}")
    _save(sdir, st)
    _ccs()._end_session(session_id, f"{st['ticket']}/{st['namespace']}")


def status(ticket=None, cwd=None):
    cwd = os.path.abspath(cwd or os.getcwd())
    base = _root() / _repo_name(cwd)
    dirs = [base / ticket] if ticket else sorted(p.parent for p in base.glob("*/state.json"))
    dirs = [d for d in dirs if (d / "state.json").exists()]
    if ticket and not dirs:
        # by ticket from any folder: look in every project's pipelines
        dirs = sorted(p.parent for p in _root().glob(f"*/{ticket}/state.json"))
    if not dirs:
        print(f"no pipeline{' for ' + ticket if ticket else ''} in {base}")
        return
    for sdir in dirs:
        st = _load(sdir)
        print(f"{st['ticket']}: {st['status']}  ({st['goal']})")
        for s in st["stages"]:
            print(f"  {s['n']:02d} {s['stage']:<10} {s.get('verdict', '...'):<8} {s['name']}")
        if (sdir / "STOPPED.md").exists():
            print("  " + (sdir / "STOPPED.md").read_text().split("\n\n")[1].strip())
        print(f"  state: {sdir}")
