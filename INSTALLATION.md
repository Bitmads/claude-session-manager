# Installation

`csm` is a single Python 3 script with **zero dependencies** — only the standard library. No pip, no fzf, no Node. Works on Linux, macOS, and WSL.

## Requirements

- Python 3.8+
- Claude Code CLI (`claude`)
- A terminal (curses-capable — any modern terminal works)

## 1. Get the script

```bash
git clone https://github.com/Bitmads/claude-session-manager.git
cd claude-session-manager
chmod +x cc-sessions
```

## 2. Add an alias

Add to `~/.zshrc` (or `~/.bashrc`):

```bash
alias csm='python3 /full/path/to/claude-session-manager/cc-sessions'
```

Reload: `source ~/.zshrc`. Now `csm` launches the picker.

## 3. Hook setup (optional but recommended)

Hooks track sessions and auto-inject task notes when you resume. Add to `~/.claude/settings.json`:

```json
{
  "hooks": {
    "SessionStart": [{
      "matcher": "startup|resume|clear|compact",
      "hooks": [{ "type": "command", "command": "python3 /full/path/to/cc-sessions hook" }]
    }],
    "SessionEnd": [{
      "hooks": [{ "type": "command", "command": "python3 /full/path/to/cc-sessions hook" }]
    }],
    "PreCompact": [{
      "hooks": [{ "type": "command", "command": "python3 /full/path/to/cc-sessions hook" }]
    }]
  }
}
```

## 4. /hop skill (optional)

The `/hop` slash command continues a session in a fresh one when context fills up.
Before hopping it updates the project docs and writes a handoff doc, then prints
the `csm hop ... --handoff <doc>` command to paste in a new terminal.

```bash
cp -r skills/hop ~/.claude/skills/hop
```

Edit the path inside `~/.claude/skills/hop/SKILL.md` to point at your `cc-sessions`.
`install.sh` does both for you, but skips the copy if the skill already exists;
after updating the repo, re-copy it by hand to pick up the new skill text.

To let `/hop` run without a permission prompt, allow it in `~/.claude/settings.json`
(the `--handoff` path changes every time, so use a wildcard):

```json
{ "permissions": { "allow": ["Bash(python3 /full/path/to/cc-sessions hop *)"] } }
```

## 5. Clipboard copy (optional)

`/hop` prints a command to start the continuation session. To have it copied to your clipboard automatically, configure a copy command. **Off by default.**

Create the config:

```bash
csm config --init        # writes ~/.claude/csm.json
```

Then set `copy.command`. Easiest is `"auto"` (detects the right tool for your OS):

```json
{ "copy": { "command": "auto" } }
```

`auto` picks the first available of:

| OS / session | Tool | Install |
|--------------|------|---------|
| macOS | `pbcopy` | built-in |
| Linux (Wayland) | `wl-copy` | `sudo apt install wl-clipboard` |
| Linux (X11) | `xclip` | `sudo apt install xclip` |
| Linux (X11) | `xsel` | `sudo apt install xsel` |
| WSL | `clip.exe` | built-in |
| Windows | `clip` | built-in |

Or set an explicit command:

```json
{ "copy": { "command": "wl-copy" } }
```

You can also override per-invocation with the `$CSM_COPY_CMD` env var. Leave it empty to disable.

## 6. Customize the naming convention (optional)

The default session-title scheme is:

```
TICKET/PHASE.SESSION: Title       e.g.  SET-123/1.001: Implement settlements
```

You are **not** locked into it. The naming logic is fully config-driven via a named-group regex plus templates. Four keys in `~/.claude/csm.json`:

| Key | Meaning |
|-----|---------|
| `pattern` | Regex with named groups `(?P<name>...)` that parses a title |
| `full_template` | Rebuilds the full title — `str.format` with the groups |
| `group_template` | Rebuilds the grouping key (usually omits the bumped field) |
| `bump_field` | Which numeric group `csm hop` increments |

The field named by `bump_field` is coerced to an integer, so `{session:03d}` zero-pads correctly. All other groups keep their captured text.

### Examples

**Default (ticket / phase / session):**

```json
{
  "naming": {
    "pattern": "^(?P<ticket>[A-Za-z]+-\\d+)/(?P<phase>\\d+)\\.(?P<session>\\d{3}):\\s*(?P<title>.+)$",
    "full_template": "{ticket}/{phase}.{session:03d}: {title}",
    "group_template": "{ticket}/{phase}: {title}",
    "bump_field": "session"
  }
}
```
`SET-123/1.001: Title` → hop → `SET-123/1.002: Title`, grouped as `SET-123/1: Title`.

**Simple `JIRA-123 v5` scheme:**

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
`ABC-42 v5` → hop → `ABC-42 v6`, grouped as `ABC-42`.

**Plain `name-NNN` scheme:**

```json
{
  "naming": {
    "pattern": "^(?P<name>.+)-(?P<n>\\d{3})$",
    "full_template": "{name}-{n:03d}",
    "group_template": "{name}",
    "bump_field": "n"
  }
}
```
`refactor-auth-004` → hop → `refactor-auth-005`, grouped as `refactor-auth`.

Titles that don't match your pattern still work — `csm` falls back to a generic bump (`Title - v002`, `(v2)`, `#3`, etc.) and groups by the cleaned title.

Remember: in JSON, backslashes in the regex must be doubled (`\\d`, not `\d`).

## 7. Task trackers (optional)

Lets `csm new SET-1234` fetch the ticket title. Built-in adapters: Linear and
YouTrack.

**Tokens** go in `.env` next to `cc-sessions` (gitignored):

```bash
cp .env.example .env     # then fill in the values
```

- Linear: Settings → Security & access → Personal API keys → New API key.
  Read access is enough.
- YouTrack: avatar → Profile → Account Security → New token, scope "YouTrack".

Real environment variables override `.env`. Use `$CSM_ENV_FILE` to point
somewhere else.

**Connections and folders** go in `~/.claude/csm.json` (see `csm.json.example`):

```json
{
  "connections": {
    "linear":   { "type": "linear", "token_env": "LINEAR_API_KEY", "prefixes": ["SET"] },
    "youtrack": { "type": "youtrack", "url": "https://example.youtrack.cloud",
                  "token_env": "YOUTRACK_TOKEN", "prefixes": ["VIS", "BIT"] }
  },
  "folders": [
    { "path": "~/dev/settlemate", "connection": "linear",   "scope": "SET" },
    { "path": "~/dev/visited",    "connection": "youtrack", "scope": "VIS" }
  ]
}
```

- `prefixes`: ticket keys this connection owns. `csm new SET-12` routes by
  prefix from any folder.
- `folders`: which connection, and which project (`scope`: Linear team key or
  YouTrack project code) the folder uses. The longest matching path wins. This
  drives `csm tasks` and is the fallback when a prefix isn't listed.
  A folder that mixes several projects (e.g. a notes folder with tickets of
  many small projects) takes a list: `"scope": ["LAB", "PT", "CLA"]`; the task
  picker then shows the open tickets of all of them, newest first. A ticket key
  always routes by its prefix, from any folder.

Check it with `csm connections`.

**Project profiles (optional):** the same `folders` entries can also carry
`name`, `chat`, `notes`, `ports` and `git`, plus top-level `vault` and `me`.
See `csm.json.example` and [docs/plans/project-profiles.md](docs/plans/project-profiles.md);
check them with `csm profile --check`.

## 8. Shell completion (optional)

`csm new SET-1<TAB>` completes ticket keys with their titles (needs step 7).

```bash
# zsh, in ~/.zshrc after compinit (and after your csm alias):
source <(csm completion zsh)

# bash, in ~/.bashrc:
source <(csm completion bash)
```

The script replaces the `csm` alias with a shell function of the same name,
because zsh and bash don't complete aliases. Completion reads the local cache
in `~/.claude/csm-cache/`, which `csm tasks`, `csm new` and the picker fill;
a cache older than 10 minutes refreshes in the background.

## 9. Ask to hop when context fills up (optional)

Once per session, when context usage reaches 88%, a dialog asks "Context is at
88%. Hop to a new session now?" at the end of the turn:

- **Hop now** runs `/hop` (docs update, handoff, command).
- **Type something** hops with that text as the note for the next session.
- **Not now** (or Esc) carries on and doesn't ask again in that session.

It's a small Claude Code plugin in `mods/hop-prompt/`. It reads the engine's
own context figure (`$.session.usage()`, the number the status line and
`/context` show), so nothing is estimated and there is no window size to
configure. It doesn't touch your status line or your hooks.

Load it for every session by adding its folder to the `env` block of
`~/.claude/settings.json`:

```json
{ "env": { "CLAUDE_CODE_PLUGIN_DIRS": "/full/path/to/claude-session-manager/mods/hop-prompt" } }
```

Or for one session: `claude --plugin-dir /full/path/to/mods/hop-prompt`.
Needs the `/hop` skill (step 4). To change the threshold, set the plugin's
"Ask at this context %" option in `/config`.

The plugin API is early access in Claude Code and can change between
releases. Check the plugin against your version with:

```bash
claude plugin validate mods/hop-prompt
claude plugin test mods/hop-prompt
```

## 10. Automatic hops in every terminal tab (optional)

`csm new` starts sessions as Claude Code background sessions and attaches the
tab to them (`csm attach`), so a hop (`csm hop --bg`) continues in the same tab.
For tabs where you ran plain `claude`, add this to `~/.zshrc`: when a hop ends
the session in a tab, the tab follows the chain by itself.

```zsh
_csm_hop_follow() {
  local f=~/.claude/csm/hop-pending/$$
  [[ -f $f ]] || return 0
  local t=$(<$f)
  rm -f -- $f
  python3 /path/to/cc-sessions attach "$t"
}
autoload -Uz add-zsh-hook && add-zsh-hook precmd _csm_hop_follow
```

Grind chains (`csm run "TICKET/N.S: Title" "prompt"`) also hop after every
finished round (a new Timeline line in `changelog/tasks/<TICKET>-*.md`) through
the Stop hook below (limit: 30 hops per chain):

```json
{"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "python3 /path/to/cc-sessions round-check", "timeout": 10}]}]}}
```

### Claude Code's worktrees in the csm worktree root (optional)

These hooks make `claude -w NAME`, the `EnterWorktree` tool, background-session
isolation and subagents with `isolation: worktree` put their worktree under the
csm worktree root (`<root>/<repo>/_agents/<name>`, or the ticket's own folder for
a name like `SET-123/2`) instead of `<repo>/.claude/worktrees`, and remove an
agent's clean folder when it finishes (README, "Claude Code's own worktrees"):

```json
{"hooks": {
  "WorktreeCreate": [{"hooks": [{"type": "command", "command": "python3 /path/to/cc-sessions worktree hook", "timeout": 120}]}],
  "WorktreeRemove": [{"hooks": [{"type": "command", "command": "python3 /path/to/cc-sessions worktree hook", "timeout": 60}]}],
  "SubagentStop":   [{"hooks": [{"type": "command", "command": "python3 /path/to/cc-sessions worktree hook", "timeout": 60}]}]
}}
```

Outside a git repository the hook refuses, and Claude Code then edits in place.
Check it once: `claude -w test-csm` in a repo should start in
`<root>/<repo>/_agents/test-csm`.

## Verify

```bash
csm config        # show effective config + where it's read from
csm connections   # tracker connections + auth check (if configured)
csm               # launch the picker
```
