# Fixtures

## `claude_stream_<case>.jsonl`, captured for 0.37.0

Real `claude -p` streams (CLI 2.1.346, `haiku`), one call each, with the command line Lictor 0.37.0
gives the agent: the person's harness in (`--setting-sources user,project,local`, no `--tools` nor
`--strict-mcp-config`), `--include-hook-events`, Lictor's denials plus `Skill(lictor)` and the
tools that outlive the call, and `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`. A case that changes
one of those says so in `CASES` of the script.

| Case | What it shows |
|:--|:--|
| `subagent` | A project subagent on another model, in the foreground: one cycle, its denial with `agent_id`, `modelUsage` with both models |
| `background` | Background tasks back on: the first `result` holds the main loop's denial, the subagent's end opens a second `init` and `result` |
| `hook_rewrite` | A project hook rewrites `ls` into `env ls` (`updatedInput`), and the CLI denies the rewritten command; `tool_use_id` joins the two |
| `denials` | One denial per cause: the person's `deny` and `ask`, a hook by exit code and by `permissionDecision`, Lictor's `.lictor/**`, a read outside the copy, `Read` rules |
| `init_harness` | The project's skills, subagent and `.mcp.json` server with 0.37.0's flags: `lictor` hidden, no `memory_paths` |
| `init_on` | The same with what Lictor turns off left on: `lictor` loaded, `memory_paths`, and `init.tools` with `CronCreate`, `ScheduleWakeup`, `RemoteTrigger` |
| `init_off` | No harness of the project's own |
| `mcp_tool` | A tool of the project's `.mcp.json` server called with no rule: `echo` (declares nothing) and `peek` (`readOnlyHint`) are both denied with `mode` |
| `mcp_tool_allowed` | The same with the person's `allow: mcp__echo__echo` in their user settings: `echo` runs, `peek` is still denied. A project's `allow` wouldn't do: the CLI ignores it in a folder it hasn't trusted, and the copy is a new one at each call |

`tests/unit/test_claude_stream_captures.py` pins the facts of each.

They are rewritten before they are written: the copy is `/copia`, the home `/home/persona`, the
temporary directory `/temporal`, the session id a fixed one; the plugins synced with the account
and its claude.ai connectors keep their shape under generic names (`cuenta1`, `claude.ai
Conector1`, `herramienta1`). The script refuses to write a stream with the machine's home, user or
any of those names left in it.

To regenerate them all (about 0,07 $), or some:

```bash
uv run python scripts/capture_claude_streams.py
uv run python scripts/capture_claude_streams.py --case denials --case init_on
```

The calls run with `HOME` pointed at a temporary home that holds only the CLI's OAuth session
(copied from `~/.claude/.credentials.json`, and only if its token has more than 30 minutes left),
so the person's user settings, hooks and skills stay out; what the CLI leaves under
`~/.claude/projects/` and `$TMPDIR` goes with that directory. The account's synced plugins and
claude.ai connectors still arrive through the session, and not at every call: which ones a capture
holds varies. On macOS the session lives in the keychain, and the script says so.

## The rest

`claude_stream.jsonl`, `claude_stream_2_1_317.jsonl` and `claude_stream_max_turns.jsonl` are
described in `tests/unit/test_claude_cli.py`; the others, in the tests that load them.
