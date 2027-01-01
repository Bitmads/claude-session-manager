# Claude Session Manager (csm)

A terminal UI for managing Claude Code sessions. Browse, search, resume, and organize sessions with an interactive curses picker — no external dependencies beyond Python 3 stdlib.

<p align="center">
  <img src="demo/picker.gif" alt="csm — browse, search, and organize Claude Code sessions" width="850">
</p>

## Why

Claude Code has no session grouping. When you run 10+ sessions at 1M tokens each, finding and resuming the right one becomes painful. `csm` fixes that with a full-screen interactive picker, task-based grouping, context usage indicators, and session lifecycle tools.

## Install

```bash
git clone https://github.com/Bitmads/claude-session-manager.git
cd claude-session-manager
./install.sh
```

`install.sh` is idempotent and touches nothing system-wide: it adds the `csm`
alias to your shell rc and installs the `/hop` skill. Then open a new terminal
and run `csm`.

Prefer to do it by hand? Just alias the script — `python3` is the only requirement:

```bash
echo 'alias csm="python3 '$(pwd)'/cc-sessions"' >> ~/.zshrc && source ~/.zshrc
```

For hooks, clipboard copy, and customizing the naming convention, see
**[INSTALLATION.md](INSTALLATION.md)**.

## Usage

### Interactive picker

```bash
csm
```

Full-screen curses UI. Sessions grouped by task, sorted by recency. Each ticket
group is one row showing its newest session (title, time, context, count);
open it to see and pick any of its sessions. Right-side columns (timestamp,
context bar, session ID) fixed at terminal edge. Responsive on resize.

It opens in a fraction of a second: a session cache
(`~/.claude/csm-cache/sessions.json`) remembers every transcript, so only new
or changed files are read, and only their new bytes. A transcript the cache
has not seen yet is listed from its first and last 64 KB (like `claude -r`);
its message count and peak context fill in a few seconds later. An open picker
checks for changes once a second and redraws only when something changed. A
transcript it cannot read is named in the footer, never left out silently.

### Keyboard shortcuts

Typing searches at once. Commands are Alt + the first letter of the word, so
every plain letter stays free for search.

| Key | Action |
|-----|--------|
| type | Search: letters and digits filter at once (groups with matches open); Backspace edits |
| Esc | Clear the search; on an empty search, quit |
| Enter | Resume the selected session (a closed group: its newest session) in the background and attach, like `csm resume`, so its hops stay in this tab (`sessions.background: false` or `CSM_FOREGROUND=1`: plain `claude --resume`) |
| Right / Left | Open / close the selected group (Left on a session closes its group) |
| Shift+Right / Shift+Left | Open / close all groups |
| Up/Down, PgUp/PgDn, Home/End | Move |
| Ctrl+U / Ctrl+D | Page up / down (in the Obsidian terminal plugin PgUp/PgDn/Home/End scroll the terminal instead) |
| Tab | Toggle scope: Current directory (from a main checkout also its worktrees' sessions) / All |
| Shift+Tab | Cycle view: Grouped-Date, Grouped-A-Z, Flat-Date, Flat-A-Z |
| Alt+H | Hop: continue the selected session in a new background session and attach to it (asks for an optional note) |
| Alt+N | New session from a tracker task (search + details) |
| Alt+R | Rename selected session |
| Alt+M | Memo: add a note to the selected task |
| Alt+S | Cycle task status (open/wip/done/blocked) |
| Alt+D | Trash selected session (asks to confirm) |
| Alt+P | Toggle detail panel |
| Alt+U | Update the list now (it also follows changes by itself) |
| Alt+K | Show all keys |
| Ctrl+C | Quit |

Open groups are remembered between runs (`~/.claude/csm-cache/picker.json`).
Left free on purpose, because terminals and the desktop use them: Ctrl+C/Z/S/Q/\,
Ctrl+H/I/J/M/[ (the same codes as Backspace, Tab, Enter, Esc), Alt+digits,
Alt+arrows, F1, F10, F11.

### Start a new session

```bash
csm new "SET-123 Implement settlements"
# → claude -n "SET-123/1.001: Implement settlements"

csm new "SET-123/2 Implement settlements"
# → claude -n "SET-123/2.001: Implement settlements"

csm new "SET-123/2.005: Implement settlements"
# → claude -n "SET-123/2.005: Implement settlements"
```

All input formats normalize to `TICKET/PHASE.SESSION: Title`.

**Leave the title out** and csm fetches it from your task tracker (Linear,
YouTrack, or any adapter you add). The full title is used, never shortened:

```bash
csm new SET-1234          # → claude -n "SET-1234/1.001: <ticket title from Linear>"
csm new VIS-12/2          # → claude -n "VIS-12/2.001: <ticket title from YouTrack>"
```

If the lookup fails (no connection, bad token, not found) it says why and
starts nothing. See [Task trackers](#task-trackers).

**Don't know the ticket number?** Run `csm new` with nothing after it (or press
Alt+N in the picker). It opens a search over the current folder's project: a
task list with a detail pane (status, assignee, link, description). Type to
filter; the tracker is searched live after a short pause. Enter starts the
session (if the ticket already has sessions, it picks the next number). Tab
lets you edit the title first. Esc goes back.

**TAB completion:** add `source <(csm completion zsh)` to `~/.zshrc` (or
`bash` / `~/.bashrc`). Then `csm new SET-1<TAB>` completes ticket keys with
their titles. It reads a local cache, so TAB never waits on the network; a
stale cache refreshes itself in the background.

### Task trackers

```bash
csm connections           # trackers, which folders use them, live auth check
csm tasks                 # open tasks for the current folder's project
csm tasks map tiles       # search them
csm tasks --from linear   # use a specific connection
```

Which tracker a ticket or folder uses is set in `~/.claude/csm.json`:
`connections` (one per tracker account, owning ticket `prefixes`) and
`folders` (folder → connection + project `scope`). Tokens go in `.env`
(see `.env.example`). Setup: [INSTALLATION.md](INSTALLATION.md#7-task-trackers-optional).

Adding a tracker is one file in `adapters/` (or `~/.claude/csm/adapters/`),
no core changes. See [CONTRIBUTING.md](CONTRIBUTING.md#adding-a-tracker-adapter).

### Project profiles and port blocks

```bash
csm profile               # this project's tracker, chat, notes, ports and git rules
csm profile --check       # check every profile and port block
csm ports                 # this project's port block (web, api, postgres, redis, ...)
csm ports --save          # write .env.ports for compose and the dev servers
csm ports --free          # next free block
```

A `folders` entry in `~/.claude/csm.json` is the project's profile. The
session-start hook prints it, so every agent knows the tracker, chat, notes,
ports and whether it may push. Each project owns a block of 100 ports
(block 1 = 20100-20199) with the same offset per service everywhere
(postgres +32, redis +33, ...); offsets 50-99 are five git worktree slots of
10 ports. Design: [docs/plans/project-profiles.md](docs/plans/project-profiles.md).

### Worktrees (one folder per branch)

```bash
csm worktree new SET-123      # next free branch SET-123/N in <root>/<repo>/SET-123/<N>
csm worktree new SET-123/2    # that branch (existing, on origin, or new from origin/main)
csm worktrees                 # ticket, branch, port slot, uncommitted, unpushed, PR, tracker state,
                              # last session, last commit, disk use, folder
csm worktree remove SET-123/2 # remove folder and branch, only when no work is lost
csm worktree remove _agents/NAME  # the same for a folder Claude Code's worktree hook made
csm worktree up [SET-123/2]   # lend a free port slot for its servers, write it into its env files
csm worktree down [SET-123/2] # give the slot back when the servers stop
csm worktree db [SET-123/2] [--create]  # own database names + Redis DB number; --create makes them
csm worktree next [SET-123/2] # next round: move the folder to SET-123/3, new branch from origin/main
```

Without `TICKET/N` these act on the worktree you are in. Below its table,
`csm worktrees` offers the worktrees that are ready to go: ticket closed in the
tracker, work merged (a merged PR, or every commit already on origin's main),
nothing `remove` would lose, and no session or commit for 14 days. It only
prints the `csm worktree remove` lines; removing stays a person's call.

**Port slots.** The five slots of a project's block (`csm ports`) are lent only
while a worktree runs servers, so kept worktrees never block them. `up` takes the
first slot that is not lent, not in use (`ss -ltn`) and not hand-picked by a
worktree that never had a lease, and rewrites the services the worktree runs
itself from main's port (or an older slot's) to the slot's: web +0, api +1,
web_test +2, api_test +3 by default; set `"worktree": {"ports": {...}}` in the
profile for other services (+4..+9). Docker services (postgres, redis, mail, ...)
stay on main's ports. Leases live in `~/.claude/csm/slots.json`; `remove`
releases them and `next` carries them over. The session-start hook tells an agent
in a worktree its slot, or to run `csm worktree up` first.

**Databases.** `csm worktree db` gives the worktree its own database names
(`<name>_<ticket>_<n>`, for local servers only; `PROD_`/`STAGING_` keys and
production/staging files are never touched) and a Redis DB number (1-15, 0 stays
main's) in `REDIS_DB` keys and local `redis://` URLs. `--create` makes the missing
databases, empty, inside the Docker container that publishes their port (no
client on the host; the password goes by variable name, never on a command line).
Set `"worktree": {"database": true, "redis": true}` in the profile to have
`csm worktree new` do the renaming by itself. For apps that keep stacks apart
another way, `"worktree": {"env": {"backend/.env": {"REDIS_NAMESPACE":
"app:development-{ticket}-{n}"}}}` sets those keys in the worktree's own copy of
each file (`{ticket}`, `{n}` from branch `TICKET/N`, `{name}` = folder name), on
`csm worktree new` and again on `csm worktree db`. When a profile has a worktree
recipe, `csm worktree db` does only what it names (without one: database names
and Redis DB).

**Next round.** `csm worktree next` refuses with uncommitted files, commits that
are not pushed or merged, or another process working in the folder; otherwise it
moves the folder to `TICKET/N+1` (node_modules, env files, database names and the
slot stay) and starts branch `TICKET/N+1` from fresh origin/main.

**Claude Code's own worktrees.** With these hooks in `~/.claude/settings.json`,
`claude -w NAME`, the `EnterWorktree` tool, background-session isolation and
subagents with `isolation: worktree` get their folder from csm, outside the repo:

```json
"WorktreeCreate": [{"hooks": [{"type": "command", "command": "python3 ~/.claude/bin/cc-sessions worktree hook", "timeout": 120}]}],
"WorktreeRemove": [{"hooks": [{"type": "command", "command": "python3 ~/.claude/bin/cc-sessions worktree hook", "timeout": 60}]}],
"SubagentStop":   [{"hooks": [{"type": "command", "command": "python3 ~/.claude/bin/cc-sessions worktree hook", "timeout": 60}]}]
```

A name like `SET-123` or `SET-123/2` is the ticket's own worktree. So is any
name a session picks when the session itself is named `SET-123/2.005: ...`
(csm's names): Claude Code moves a background session in a main checkout into a
worktree before its first edit, and this way every session of a chain and every
pipeline stage lands in the one folder `SET-123/2`. If the main checkout itself
is on branch `SET-123/2`, the hook refuses (no worktree can hold that branch) and
says to switch the main checkout back to main. Subagents (`agent-<id>`) and
sessions without a ticket name get `<root>/<repo>/_agents/<name>` on branch
`worktree-<name>`, from fresh origin/main (or local HEAD with Claude Code's
`worktree.baseRef: "head"`). A hop starts its successor in the worktree the
session worked in, so it never has to enter the folder by path (Claude Code
stops that with a permission prompt). Claude Code refuses `claude rm` for a
session in a hook-made worktree until the folder is gone: `csm worktree remove
_agents/NAME` removes one under the same no-lost-work checks.
Outside git the hook refuses, so the session edits in place. Claude Code keeps
hook-made subagent worktrees and never sends WorktreeRemove for them, so
SubagentStop removes the agent's folder when no work would be lost (never the
folder the main session itself works in). WorktreeRemove removes an `_agents`
folder under the same checks (exit 1 keeps it, and Claude Code says why) and
always keeps a ticket's worktree, also with exit 1 and the reason
(`csm worktree remove` is its only way out).

`csm worktree remove` refuses while the worktree holds work that exists nowhere
else: uncommitted or untracked files, git-ignored files made only there (for
example a new `.env.local`), commits that exist only on its branch, and commits
on a detached HEAD. `--discard` drops the files; it never overrides the commit
checks. Not counted: whole ignored folders that the main checkout has too
(`node_modules`, build output) and the `.env*` files copied from the main
checkout (they hold the slot ports); a new ignored folder (say an agent's `out/`)
counts as work.

The root defaults to `~/.claude/worktrees`; set `"worktrees": {"root": "..."}`
in csm.json to keep worktrees outside every IDE project (IDE file watchers
also watch excluded folders). The git-ignored `.env*` files of the main
checkout are copied in. Inside a worktree, `csm profile`, `csm ports` and the
push guard use the main checkout's project.

### Hop to next session (context continuation)

When context runs out, use `/hop` inside Claude Code or run from CLI:

```bash
csm hop                                    # the calling session (inside Claude), else newest in cwd
csm hop "SET-123/1.003: Implement..."      # specific session by title
csm hop 5897ff98                           # by session ID prefix
csm hop --handoff docs/HANDOFF.md          # new session also reads this doc
csm hop --message "don't deploy yet"       # extra message appended to the new session's prompt
csm hop --dry-run                          # print command without executing
```

Inside Claude Code, `csm hop` targets the session that ran it (via
`$CLAUDE_CODE_SESSION_ID`), so parallel sessions in the same directory
don't get mixed up. A title query prefers an exact title match over a partial one.

Bumps the session number: `SET-123/1.003` → `SET-123/1.004` and starts a new
Claude session. Its opening prompt tells Claude to read the previous
transcript and, if `--handoff` is given, also the handoff doc, then continue.
`--message` text is appended under "Message from the user for this session:".

### Automatic hop (sessions that continue by themselves)

```bash
csm run "SET-123/1.001: Long job" "Do the long job"   # start a background session, attach to it here
csm hop --bg --handoff HANDOFF.md                      # inside a session: start the next one, end this one
csm attach SET-123/1                                    # open a chain (TICKET/N) in any terminal
csm resume SET-123                                      # after /exit in an old tab: continue that session
                                                        # in the background (same conversation, id, name), attach
```

**One task list per chain.** Every session csm starts for `SET-123/1.S` (new,
run, hop, resume) gets Claude Code's `CLAUDE_CODE_TASK_LIST_ID=csm-SET-123-1`,
so the task list (Ctrl+T) the last session kept is the next session's list; the
hop prompt tells it to run TaskList first. It goes in `--settings`, because a
`claude --bg` session ignores the caller's environment. A session that still had
its own list (started before this, or without csm) hands it over at its first
hop. Pipeline stages share `csm-SET-123-1-pipeline`. Known Claude Code issues:
completed tasks can disappear from a named list
([#78147](https://claudeissues.com/issue/78147-completed-tasks-are-silently-deleted-from-persistent-claude-code-task-list-id-ta));
interactive `claude` sessions have no Task tools, so this covers background sessions.

`csm hop --bg` starts the next session as a Claude Code background session
(`claude --bg`, the session's worktree or start folder, bumped name, `--permission-mode auto` or `--mode X`)
whose first line reads `──── hop: SET-123/1.003 → SET-123/1.004 at HH:MM ────`,
then ends the session that hops: a background session with `claude stop`, a
terminal session with SIGTERM (both run the SessionEnd hooks). `csm attach`
attaches the terminal (`claude attach`) to the newest live session of the chain
(`csm new`, `csm run` and `csm resume` open exactly the session they started)
and after each hop to that session's own successor (the bumped name), never to
another session of the ticket. A terminal tab where plain `claude` hopped
follows its own `TICKET/N`, so parallel worktree chains of one ticket stay
apart. `csm run` needs a `TICKET/N.S: Title` name. In a grind chain the
round-end hop waits only for running subagents and workflows; background
shells, monitors and teammates don't hold it back. Needs a Claude Code version
with background sessions (`claude --bg`, `claude agents --json`).

Leaving an attached session: `/exit` ends it (`claude stop`, then `claude rm`
so it leaves the agent list; a session in a git worktree is only stopped,
because `claude rm` also deletes a session's worktree) and returns to the
shell. Without csm, `/exit` in a background session only opens Claude's agent
view, and the session keeps running. `Ctrl+Z` gives the tab back to the shell
with the session still running (then `csm attach SET-123/2` follows it again); `←`
only opens Claude's agent list inside the tab. The conversation is always kept:
`csm resume SET-123` brings it back.

The `/hop` skill does three things in the current session before hopping:

1. Updates READMEs, plan files, docs, and comments to reflect the whole session.
2. Writes a detailed handoff doc (goal, state, next steps, required reading,
   files, commands, decisions, user feedback, gotchas, live state).
3. Runs `csm hop --bg --handoff <doc>`: the next session starts by itself and
   this one ends. `/hop manual` runs `csm hop --dry-run` instead and replies
   with only the command line to paste (also copied to the clipboard if
   configured). It waits first while subagents or workflows still run.

**Ask at 88%:** the optional `mods/hop-prompt` plugin asks once per session
whether to hop when context reaches 88%, and lets you type a note for the next
session. Setup: [INSTALLATION.md](INSTALLATION.md#9-ask-to-hop-when-context-fills-up-optional).

In the picker, **Alt+H** hops the selected session: it asks for an optional
message, then starts the next session in that session's folder. It can't write
a handoff or update docs (only the old session itself can, via `/hop`), so use
it for sessions that are already closed.

Text after `/hop` is passed to the next session unchanged as `--message`:
`/hop start with the failing test, don't deploy` ends up in the new session's
first message.

### Pipeline (one background session per stage)

```bash
csm worktree new SET-123 && cd <the printed folder>   # optional: work on branch SET-123/N
csm pipeline start SET-123 "Add saved searches to the API"
csm pipeline status SET-123      # stages, verdicts, current session (no ticket: all of this repo)
csm attach SET-123                # follow the stage sessions in a terminal
```

Started from a main checkout, the pipeline runs every stage in the ticket's
worktree (made when missing; the newest `TICKET/N` when one exists), so review and
QA read the developer's changes. It refuses when the main checkout is on the
ticket's branch, and stays in place where the repo sets Claude Code's
`worktree.bgIsolation: "none"`.

`start` makes the state folder `~/.claude/csm/pipelines/<repo>/<TICKET>/`
(`state.json`, `goal.md`, one report and one prompt file per stage) and starts
the first stage as a background session named `SET-123/2.001: Add saved searches to the API [plan]`
(N comes from the branch `SET-123/N`, else 1). The stages are:

```
plan -> plan-check -> develop -> review -> qa -> handoff
          | redo        ^          | redo   | redo
          v             +----------+--------+
         plan
```

Stage sessions never hop (only the stage's own session can advance the
pipeline); one whose context runs low reports `VERDICT: blocked`. A `next` from
any other session does nothing and sends a desktop notice. A `start` whose first
stage could not launch can simply be run again.

Each stage session writes its report (first line `VERDICT: done|redo|blocked`,
plus the headings its stage requires), then runs `csm pipeline next` as its last
action. `next` decides only from files: the report must exist, start with a valid
verdict and contain the required headings, or the stage counts as blocked. A QA
report must also prove itself: under Results every command as a fenced block
(`$ command`, its real output, `exit N`), and for `VERDICT: done` at least the test
suite and the build, all `exit 0` (a block meant to fail, like a RED proof, says
`expected: exit N`), plus coverage percentages under Coverage. A report `next`
cannot accept goes back to its stage ("report not accepted: ..."; the stage fixes
it and runs `next` again) up to 2 times before the chain stops as blocked. It then
starts the next stage (session number + 1, stage name in brackets) and ends the
current session. A blocked stage, a bad report or a guard (3 plan rounds, 3 develop
rounds, 12 stage sessions; see `PIPELINE` in `csm_pipeline.py`) stops the chain:
`STOPPED.md` in the state folder says why, `notify-send` pops a notice when
available, and the last session keeps running so you can `claude attach` to it.

The stage prompts live in `pipeline/stages/<stage>.md` (plus `_common.md`, added to
every stage) and use `{placeholders}` such as `{goal}`, `{report_path}`,
`{previous_reports}` and `{feedback}`.

### Task status

```bash
csm status "SET-123" wip          # set status
csm status "SET-123"              # get status
```

Statuses: `open`, `wip`, `done`, `blocked`. Stored in task notes frontmatter. Shown as icons in the picker: ● done, ◐ wip, ○ open, ◌ blocked.

### Task notes

```bash
csm note "SET-123" "Left off at migration step"
csm note "SET-123"                # read notes
csm note                          # list all notes
```

Notes are auto-injected into Claude's context on SessionStart via the hook.

### Delete sessions

```bash
csm del 5897ff98                  # by session ID
csm del "old task name"           # by title fragment
```

Moves transcript to `~/.claude/trash/` (recoverable).

## Naming convention

The **default** session-title scheme:

```
TICKET/PHASE.SESSION: Title
```

| Component | Format | Example |
|-----------|--------|---------|
| Ticket | `XXX-NNN` | `SET-123` |
| Phase | integer after `/` | `/1`, `/2` (maps to git branch) |
| Session | 3-digit zero-padded after `.` | `.001`, `.002` (bumped by hop) |
| Title | free text after `: ` | `Implement multi-country settlements` |

Full example: `SET-123/1.003: Implement multi-country settlements`

**This is fully configurable** — you are not locked into it. The parse / bump /
group logic is driven by a named-group regex and templates in
`~/.claude/csm.json`. Bring your own scheme (`JIRA-123 v5`, `name-NNN`, anything).
Legacy titles (e.g. `Session Manager - v003`) work without any config.

See [Configuration](#configuration) below.

## Configuration

Optional JSON config at `~/.claude/csm.json` (or `$CSM_CONFIG`). Zero config =
sensible defaults. Inspect or create it:

```bash
csm config           # show effective config + where it loads from
csm config --init    # write a starter ~/.claude/csm.json
```

### Clipboard copy (off by default)

Have `/hop` copy its command to your clipboard. Set `copy.command` to `"auto"`
(detects pbcopy / wl-copy / xclip / xsel / clip.exe) or an explicit command:

```json
{ "copy": { "command": "auto" } }
```

Or override per-invocation with `$CSM_COPY_CMD`. Empty = disabled.

### Custom naming scheme

```json
{
  "naming": {
    "pattern": "^(?P<key>[A-Z]+-\\d+) v(?P<v>\\d+)$",
    "full_template": "{key} v{v}",
    "group_template": "{key}",
    "bump_field": "v"
  }
}
```

`ABC-42 v5` → hop → `ABC-42 v6`, grouped as `ABC-42`. Full reference and more
examples in **[INSTALLATION.md](INSTALLATION.md#6-customize-the-naming-convention-optional)**.

## Detail panel

The bottom panel (toggle with Alt+P) shows for the selected session:

- Title with status indicator
- Working directory and git branch (where the session ended up, like `claude -r`)
- Message count, peak context usage %, timestamps (last = last message)
- Task notes (if any)
- Last user message from the conversation (from the session cache, no file read)

## Architecture

- Single Python script, stdlib only (`curses`, `json`, `pathlib`, `re`, etc.)
- Tracker adapters as separate stdlib-only files in `adapters/`
- No pip packages, no fzf, no external dependencies
- Reads Claude Code transcripts from `~/.claude/projects/*/`
- Task notes in `~/.claude/task-notes/*.md`
- Event log in `~/.claude/task-index.jsonl`
- Trashed sessions in `~/.claude/trash/`
- Terminal width via `ioctl(TIOCGWINSZ)` on `/dev/tty` for reliable detection

## File layout

```
~/.claude/bin/cc-sessions        → symlink or alias target
~/.claude/task-notes/*.md        → per-task notes with status frontmatter
~/.claude/task-index.jsonl       → hook event log
~/.claude/trash/*.jsonl          → trashed session transcripts
~/.claude/csm-cache/sessions.json → session cache (safe to delete; rebuilt on the next run)
~/.claude/csm-cache/picker.json  → which groups are open in the picker
~/.claude/skills/hop/SKILL.md    → /hop skill for Claude Code
~/.claude/csm/pipelines/<repo>/<TICKET>/ → pipeline state, stage reports and prompts
```

## Roadmap

Task-tracker integrations are done: title lookup, task search in the picker,
and shell completion. Ideas for what's next are in
**[docs/plans/task-integrations.md](docs/plans/task-integrations.md)**.
Project profiles and port blocks: **[docs/plans/project-profiles.md](docs/plans/project-profiles.md)**.

## Contributing

Issues and PRs welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). The golden rule:
keep it a single, stdlib-only Python file.

## License

MIT
