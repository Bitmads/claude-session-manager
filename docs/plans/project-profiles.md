# Project profiles and port blocks

Status: **built** 2026-12-30 (profiles, `csm profile`, `csm ports`, session-start output,
readers switched); worktree slots and `csm worktree new` / `csm worktrees` 2026-12-31.

## Goal

One place per project for everything tools and agents must know about it:
task tracker, chat platform, notes, ports and git rules. Every tool reads that
place instead of keeping its own copy, and several projects can run at once
without port clashes.

## Where it lives

The `folders` entries of `~/.claude/csm.json` (they already routed folders to
trackers). An entry is the project's **profile**. The longest matching path
wins, the same rule as tracker routing (`folder_for()` serves both).
A per-repo file was rejected again: these are one person's accounts, notes
and port choices, not facts the other developers of a repo need.

```json
{
  "vault": "/path/to/Obsidian/vault",
  "me": { "github": "login", "git_emails": ["me@example.com"] },
  "connections": {
    "linear": { "type": "linear", "token_env": "LINEAR_API_KEY", "prefixes": ["SET"] },
    "slack-acme": { "type": "slack", "via": "mcp", "workspace": "Acme" }
  },
  "folders": [
    { "path": "~/dev/settlemate", "name": "settlemate",
      "connection": "linear", "scope": "SET",
      "chat":  { "connection": "slack-acme", "channels": ["#dev"] },
      "notes": { "meetings": "Projects/Meetings.md", "bugs": "Projects/Bugs.md" },
      "ports": { "block": 1, "extra": { "otel_grpc": 46 } },
      "git":   { "push": false, "changelogs_in_git": false } }
  ]
}
```

| Key | Meaning | Default |
|---|---|---|
| `path` | project folder (required) | |
| `name` | short name used in reports | folder name |
| `connection`, `scope` | task tracker, see task-integrations.md | none |
| `chat` | chat connection + channels | none |
| `notes` | named notes, relative to the top-level `vault` (or absolute) | none |
| `ports.block` | port block number, 1 to 126 | none |
| `ports.extra` | project services beyond the standard ones: name -> offset 40-99 | none |
| `git.push` | the push guard lets this repo push | `false` |
| `git.changelogs_in_git` | CHANGELOG.md and changelog/ are committed | `true` |

Chat connections with `"via": "mcp"` are used inside Claude sessions through
that service's official MCP server (Slack: the `slack` plugin). csm never
calls them and stores no token for them; `csm connections` lists them as such.

## Port blocks

A TCP port is 16 bits (max 65535), so "1114200" style prefixes cannot work.
Each project gets block N and owns `base + N*size` to `+size-1`; every service
has the same offset in every project, so a port tells you project and service.

| Service | Offset | Mnemonic | Block 1 | Block 2 |
|---|---|---|---|---|
| web | +00 | | 20100 | 20200 |
| mysql | +06 | 3306 | 20106 | 20206 |
| mail | +25 | SMTP 25 | 20125 | 20225 |
| api | +30 | 3000 | 20130 | 20230 |
| postgres | +32 | 5432 | 20132 | 20232 |
| redis | +33 | next to postgres | 20133 | 20233 |
| extras | +40 to +49 | per project | | |
| worktree slots | +50 to +99 | 5 slots of 10 | 20150-20199 | 20250-20299 |

Defaults (`"ports"` in csm.json): base 20000, size 100, limit 32768. Linux hands
out ports from 32768 upward on its own (`/proc/sys/net/ipv4/ip_local_port_range`
is 32768-60999 on MONOLITH), so the last block must end below it: blocks 1 to 126.
`csm profile --check` enforces unique blocks, offsets in range, no extra on a
standard offset.

The main checkout owns offsets 0-49 (standard services 0-39, extras 40-49).
Offsets 50-99 are five git worktree slots of 10 ports each (slot 1 = +50..+59,
slot 5 = +90..+99), for the servers one worktree starts itself: +0 web, +1 api,
+2 e2e web, +3 test api, +4..+9 the project's other app processes. Docker
services (DB, Redis, MinIO, mail) stay shared on main's ports. Redis moved from
+79 to +33 on 2026-12-31 so the slots are contiguous. `csm ports` lists
the slots.

Rejected for now: one reverse proxy with `*.localhost` names (Docker's Traefik
guide). Good for web apps, but databases and Redis are not HTTP, and host tools
(DataGrip, psql) still need ports. It can be added later for web apps only.
Random ports (`ports: ["5432"]`) change on every start; bad for bookmarks and agents.

## Commands

```bash
csm profile [DIR]           # the profile of DIR (default: here), ports listed
csm profile --json [DIR]    # resolved profile for scripts (paths absolute, ports computed)
csm profile --all [--json]  # every profile, plus "vault" and "me"
csm profile --check         # schema and port-block check, exit 1 on problems
csm ports [DIR]             # the port block
csm ports [DIR] --env       # PORT_WEB=20100 ... lines
csm ports [DIR] --save      # write DIR/.env.ports (refuses while --check fails)
csm ports --free            # next free block
csm tasks --json            # tracker tasks with status and assignee (for scripts)
```

## Readers (one home: nobody keeps a copy)

| Reader | Reads | Was |
|---|---|---|
| SessionStart hook (`csm hook`) | prints tracker, chat, notes, ports, git of the project | nothing |
| `~/.claude/hooks/command-guard.py` | `git.push` of the repo's own profile (`csm profile --json <toplevel>`; any error = no push) | env `CLAUDE_ALLOW_GIT_PUSH` in the repo's `.claude/settings.local.json` |
| `~/.local/bin/changelog` (report, weekly) | project list and names, `me.github`, `me.git_emails` | a glob of DEV folders, hardcoded login and emails |
| `~/.claude/skills/meeting-prep/SKILL.md` | `notes.meetings`, `notes.bugs`, `tracker`, `chat`, `me.github` | hardcoded paths and login |

## Applying a block to a project

`.env.ports` in a project means "this project uses its block". The session
start shows the ports only then; before that it says "assigned, not applied
yet", so agents never use ports the project does not listen on.

Per project: `csm ports --save`, then point compose and the dev servers at the
`PORT_*` variables (compose: `${PORT_POSTGRES:-5432}:5432` plus
`--env-file .env.ports` or an `env_file`; app `.env` DB/Redis ports), restart
its containers and dev servers, run its tests. Running containers and other
sessions' dev servers are only restarted with the owner's go. Team repos
get the change in an untracked local override, never in the
shared compose file.

## Tests

`tests/test_profiles.py` (28 tests): port math and limits, env and save,
`--check` rules, longest-match, JSON output, session-start output (also with a
broken profile), MCP connections never called, `tasks --json`.
