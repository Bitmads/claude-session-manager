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
| Enter | Resume the selected session (a closed group: its newest session) |
| Right / Left | Open / close the selected group (Left on a session closes its group) |
| Shift+Right / Shift+Left | Open / close all groups |
| Up/Down, PgUp/PgDn, Home/End | Move |
| Ctrl+U / Ctrl+D | Page up / down (in the Obsidian terminal plugin PgUp/PgDn/Home/End scroll the terminal instead) |
| Tab | Toggle scope: Current directory / All |
| Shift+Tab | Cycle view: Grouped-Date, Grouped-A-Z, Flat-Date, Flat-A-Z |
| Alt+H | Hop: continue the selected session in a new one (asks for an optional note) |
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
csm worktrees                 # this project's worktrees: branch, uncommitted, unpushed
```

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
csm attach SET-123                                      # open a ticket's chain in any terminal
csm resume SET-123                                      # after /exit in an old tab: continue that session
                                                        # in the background (same conversation, id, name), attach
```

`csm hop --bg` starts the next session as a Claude Code background session
(`claude --bg`, same folder, bumped name, `--permission-mode auto` or `--mode X`)
whose first line reads `──── hop: SET-123/1.003 → SET-123/1.004 at HH:MM ────`,
then ends the session that hops: a background session with `claude stop`, a
terminal session with SIGTERM (both run the SessionEnd hooks). `csm attach`
attaches the terminal (`claude attach`) to the newest live session of the chain
and re-attaches to each successor. Needs a Claude Code version with background
sessions (`claude --bg`, `claude agents --json`).

Leaving an attached session: `/exit` ends it (`claude stop`, then `claude rm`
so it leaves the agent list; a session in a git worktree is only stopped,
because `claude rm` also deletes a session's worktree) and returns to the
shell. Without csm, `/exit` in a background session only opens Claude's agent
view, and the session keeps running. `←` (agent view) or `Ctrl+Z` leave it
running. The conversation is always kept: `csm resume SET-123` brings it back.

The `/hop` skill does three things in the current session before hopping:

1. Updates READMEs, plan files, docs, and comments to reflect the whole session.
2. Writes a detailed handoff doc (goal, state, next steps, required reading,
   files, commands, decisions, user feedback, gotchas, live state).
3. Runs `csm hop --dry-run --handoff <doc>` and replies with only the command
   line to paste (also copied to the clipboard if configured).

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

Each stage session writes its report (first line `VERDICT: done|redo|blocked`,
plus the headings its stage requires), then runs `csm pipeline next` as its last
action. `next` decides only from files: the report must exist, start with a valid
verdict and contain the required headings, or the stage counts as blocked. It then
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
