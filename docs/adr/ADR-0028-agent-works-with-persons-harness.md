# ADR-0028: The run's agent works with the person's harness

## Status
Accepted (2026-12-15), for 0.37.0, after Fable review in three rounds: approved with changes
(C1–C15), then refined by the real CLI's captures of packages F and B (D1–D6), all applied here
(`.audits/qa/0.37.0/arnes-revision-fable.md`). Design notes:
`.audits/qa/0.37.0/arnes-diseno.md` (P1, P2, P4) and `.audits/qa/0.37.0/p3-rutas-del-arnes.md`
(P3). The direction is the maintainer's (2026-12-15, `.audits/qa/roadmap.md`, «El agente de `run`
trabaja con el arnés de la persona»). He also decided to retire `conventions` entirely, the same day.

It **supersedes** the mechanism «The agent runs without user or project settings»
(`docs/internals/agent-and-lifecycle.md`) and «The project's code rules go in `lictor.json`, never
read from its files» (F79, which never had an ADR). It **amends**:

- **ADR-0018**, on what Bash admits (point 5 below);
- **ADR-0020**, points 6 and 4: the agent tools' paths leave the profiles' `forbidden_paths` for
  the adapter's harness roots, and `rule_files` leaves the fields only a profile declares, in
  point 4's table (points 7 and 9 here; the review's C13 said «point 2», which is the gaps);
- **ADR-0010**, amendment of 0.31.0, point 4: the project's own rules that reach a refactor are
  `hints` and the harness's instructions, no longer `conventions`. Their order is kept: the
  quality goals stay below the project's instructions (point 9).

ADR-0001 (what `IntegritySnapshot` guards) and ADR-0023 (the budget counts `total_cost_usd`) hold
as they are.

## Context
Until 0.36.0, `ClaudeCLI` called the agent with `--setting-sources ""`, `--strict-mcp-config` and
`--tools` restricted to the tool names of the allowed rules. The agent saw no user or project
settings, hooks, `CLAUDE.md`, MCP servers, skills or subagents. That made the run independent of
the machine. It also meant that a person who had set up a subagent or a skill believed it was
working in the run when it wasn't.

The maintainer's criterion: Lictor and the harness are two layers. Lictor calls the agent, and
the agent runs with the harness as the person configured it. The guarantee is in the gates, not in
controlling the harness.

Checked with the CLI 2.1.346 on 2026-12-15 (`arnes-diseno.md` §0):

- `Agent` and `Skill` need no permission rule under `dontAsk`.
- Lictor's deny rules win over any allow rule, also for subagents.
- `--max-turns` counts only the main loop.
- `total_cost_usd` includes subagents, and `usage` doesn't.
- A hook that rewrites a command makes the CLI check the permission on the rewritten command. The
  denial carries the rewritten input and the `tool_use_id` of the model's request.
- A subagent may run in the background and reopen the session with a second `init` and `result`,
  unless `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`.
- `.mcp.json` servers start in `-p` without the approval the CLI keeps per project path.
- `system/init.memory_paths` appears only when automatic memory is on.
- `skillOverrides` removes a skill from `init.skills`.
- A hook's `permissionDecision: "allow"` doesn't win over a deny rule either.
- `CronCreate`, `ScheduleWakeup` and `RemoteTrigger` exist in `-p`, and `CronCreate` runs under
  `dontAsk` with no rule.
- `permission_denied` doesn't say whose rule denied. `decision_reason_type` is `subcommandResults`
  for any deny rule, the person's or Lictor's, and `mode` when no rule allowed the command: a
  person's `ask`, a read outside the copy, a rewritten command nobody grants. A hook that blocks
  gives no such event at all.
- The account's harness arrives with the OAuth session whatever the settings, and not at every
  call: claude.ai connectors (`source: claudeai`), synced plugins (`<name>@synced`) and their
  skills. One call's two `init` events declared 0 and 7 servers.
- The CLI runs read-only commands on its own under `dontAsk` (`pwd`, with no rule).
- An MCP tool of the project's `.mcp.json` is denied under `dontAsk` with no rule, even one that
  declares itself read-only. It runs with an allow rule in the person's user settings.
- The CLI ignores the `permissions.allow` of a project's settings, and of its local ones, in a
  folder the person hasn't trusted. The copy is a new folder at each call, so never trusted. The
  project's deny and ask rules, its hooks and its `.mcp.json` still apply. This one was seen from
  the CLI's own message in the audit; no capture of `tests/fixtures/` pins it yet, and the real
  pass is to confirm it.

`conventions` (F79) existed because nothing read the project's instruction files. With the harness
open, the agent reads the project's `CLAUDE.md` from HEAD, and a reviewed copy of it in
`lictor.json` is a second source that drifts. In A0, 22 of the 30 «explicit hint» defects cited
`conventions` (`.audits/qa/refactor-revisor/decision-0-37-0.md` §1).

## Decision

1. **The agent runs with the person's harness.** `ClaudeCLI` passes
   `--setting-sources user,project,local` and drops `--strict-mcp-config` and `--tools`. The
   person's and the project's skills, subagents, plugins, MCP servers, hooks, instructions and
   permission rules apply as configured.

2. **Lictor keeps only what is its own:**
   - its deny rules (`Bash(git:*)`, `Read/Edit/Write(.lictor/**)`), which win over any allow rule
     and over a hook's allow. They apply to the command as the hooks leave it: a wrapper the person
     allows (`rtk git status` under `Bash(rtk:*)`) isn't matched. They are defence in depth. What
     guards the run is that the copy has no repository and no state, that git runs hardened, and
     `IntegritySnapshot`;
   - the non-interactive mode: `-p`, `--permission-mode dontAsk` (above any `defaultMode`),
     `--max-turns`, `--no-session-persistence`, the prompt by stdin,
     `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`, and denying by name the tools that leave work to
     run after the call's process has ended (`CronCreate`, `ScheduleWakeup`, `RemoteTrigger`). The
     list is closed and that is its only criterion: these tools ask no permission, and no other
     built-in tool is denied;
   - the model and effort of each role, by flag;
   - automatic memory off, by `--settings` and by environment, checked in `init`;
   - its prompt and base instructions;
   - the `CLAUDE*` filter of the caller's environment;
   - a record of what the harness declared.

3. **Lictor excludes only its own skills, by name.** `AgentTask.excluded_skills` (the constant
   `LICTOR_SKILLS` beside `application/skill.py`) becomes `skillOverrides: off` in `--settings`
   and `Skill(<name>)` in `--disallowedTools`. The deny rule doesn't depend on a settings key,
   which `-p` would ignore silently if invalid. If `init.skills` still lists one, `agent.finished`
   says so with ⚠. Each backend translates the list with its own CLI's means.

4. **The harness is recorded, not verified, and stays out of the fingerprint.**
   - `HarnessDeclaration` (domain) holds what `init` declares: CLI version, model, permission
     mode, skills, subagents, plugins without paths, MCP servers, memory, API key source,
     additional directories, sandbox and output style, plus the sha256 of the local files brought
     into the copy. Its hash excludes the MCP status at start, and the model, which is the role's:
     with it, every change of role would read as a change of harness.
   - The hash covers what a file configures and nothing else: skills, plugins and MCP servers of
     the project, the user and the local files. What arrives with the account's session (synced
     plugins, claude.ai connectors, their skills, any source Lictor doesn't know) is recorded
     apart at each call, with no hash and no ⚠: it comes and goes between calls with nobody
     changing anything. `doctor` can't see it and says so.
   - What `init` doesn't declare isn't recorded: the user's instruction files, and a hook until it
     runs. The report says so.
   - The declaration goes in full into the first `agent.finished` of a run and into each one whose
     hash differs from the last. `harness_sha` goes into every one. The last hash is kept in the
     graph's state, so a change is seen across a resume.
   - A change, a Lictor skill loaded, memory on, a mode other than `dontAsk`, an API key under a
     subscription, or a main model other than the role's gives a ⚠ and never stops the run.
   - `report.md` gets «Arnés del agente», which says Lictor records it and doesn't verify it.
   - Not in `config_fingerprint`: the declaration is known only after the first call, an MCP
     server that fails to connect would block every resume, and the user's harness changes
     outside the project.

5. **Amendment of ADR-0018: Lictor's grants are a floor, not a ceiling.**
   - The commands ADR-0018 derives from the controls, and the prefixes of `agent_tools`, are still
     what Lictor grants. The allow rules of the person's user settings now add to them, and their
     deny and ask rules, the project's included, may take from them.
   - The allow rules of the project's settings and of the local ones don't apply: the CLI ignores
     them in the copy. Lictor doesn't make up for it. `doctor` warns when those files hold any,
     pointing to the user settings, and `run.started` records how many.
   - The prompt says what Lictor grants («Lictor te concede en Bash…»), not that nothing else is
     admitted.
   - A granted simple command that a hook rewrites and the CLI then denies pauses the run at that
     call with exit 40 (`harness_blocked`), without spending the attempt. Lictor detects it from
     the stream (the model's request and the denial, joined by `tool_use_id`), never from the
     hooks. The message names both commands and the two remedies, in this order: have the hook
     leave commands alone when `LICTOR_AGENT_ROLE` is set, or allow the rewritten form in the user
     settings, which lets through every command the hook wraps.
   - A granted command denied as asked gives a ⚠, once per run and command, only when the cause
     is a rule of the person's or a hook. The CLI doesn't name the cause, so the adapter infers it
     only where it is certain: a deny rule matched and the command is none Lictor denies (the
     person's rule), or no `permission_denied` event and a `PreToolUse` hook that blocked (a
     hook). A denial for lack of a rule gives no ⚠: it may be a person's `ask`, or a read outside
     the copy.
   - Under `dontAsk`, an MCP tool runs only if an allow rule of the person's user settings names
     it. What it does outside the copy reaches no commit and no gate sees it.

6. **Turns and cost of subagents.**
   - `turns` counts the main loop only, the unit of `--max-turns`.
   - Subagent turns are counted apart, by model, with no limit of Lictor's. The role's timeout and
     the budget (ADR-0023) bound them.
   - Cost stays `total_cost_usd`, which includes them. `model_usage` gives the split by model.
   - A subagent with a model of its own is reported, not prevented.
   - The stream is read without assuming one cycle: denials are joined across every `result` and
     `permission_denied` event, cost is the last cumulative total, and turns are counted from the
     events.

7. **The harness's paths only a person changes.**
   - Each adapter declares its harness roots. Claude's are `.claude`, `CLAUDE.md`,
     `CLAUDE.local.md`, `AGENTS.md` and `.mcp.json`. They are no longer a profile heuristic, and
     the profiles drop them from `forbidden_paths`.
   - Also the harness's: the paths the roots name, computed from HEAD at `preflight`. These are
     `@imports` of instruction files (whether they exist or not, up to 5 hops), what hook, status
     line, API key helper and MCP commands run (a word that is a path, with a `/` or with
     `$CLAUDE_PROJECT_DIR/` or `./` in front, whether HEAD holds it or not; a bare word only as a
     file of HEAD; never a folder, of HEAD or ending in `/`, nor a scoped package such as
     `@playwright/mcp`), and directory marketplaces. Only the project's and the local settings and
     `.mcp.json` are read (see Consequences).
   - `L0-rutas` rejects a change to any of them for every role. Two consecutive attempts insisting
     on one stop the run with exit 10, as any path only a person may change. A named path inside a
     writable one is carved out (S59). `driver_exempt_paths` can't exempt a harness path.
   - The seal, the anchor and the fingerprint don't change: the versioned harness is in HEAD.
   - What the harness leaves in the copy without the agent asking (a subagent's project memory, a
     tool's cache) is the attempt's, and `L0-rutas` judges it. The rejection names the remedy: the
     project's `.gitignore`, the only ignore file `capture` reads.

8. **Local harness files reach the copy, never a commit.**
   - The person's ignored, untracked files that match the adapter's local patterns are copied
     into each call's copy. The patterns are a closed list of what the CLI loads:
     `.claude/settings.local.json`, `CLAUDE.local.md`, and under `.claude/` the agents, skills,
     commands, rules, output styles, hooks and local agent memory. Never everything ignored under
     `.claude/`: the CLI keeps its agents' worktrees there.
   - They come from the run's worktree first, then from the main checkout. Only regular files
     whose path HEAD doesn't hold, nor a file or a link of HEAD where their folder goes, at most 256 KiB each and 200 files or 4 MiB in all, read at
     every call.
   - They go in the `skip` of every `capture`, so no candidate holds them and `L0-rutas` never
     counts them. Their sha256 enters the harness declaration, and what they name enters the
     harness's paths of point 7.
   - Untracked files that aren't ignored stay out, as any uncommitted work.

9. **`conventions` is retired entirely.**
   - That covers `conventions.text`, `conventions.reviewed`, the profile's `rule_files`,
     `lictor conventions`, `doctor`'s «Reglas del proyecto», `run.started.conventions` and the
     report's section.
   - A `lictor.json` with `conventions` exits 10 with its own message (as `agent_commands` does
     under ADR-0018): the rules go in the project's `CLAUDE.md`, the checkable ones as the person's
     tests (ADR-0026), and a task's in `hints`.
   - Each template keeps a fixed precedence sentence, which names no backend's files. It ranks
     Lictor's message (its rules and paths, then the scenario's literal values, then the task's
     context) above the project's instructions, and for the refactor and the consolidation the
     quality goals below them, as `conventions` ranked. It also says the project's workflow
     instructions (commits, branches, PRs, files outside the writable paths, asking or waiting for
     anyone) don't apply.
   - `doctor` applies S51's check (`guidance_conflicts`) to HEAD's instruction files and the local
     ones. An instruction file «names» what the profile forbids, each literal once, and the
     warning may be ignored when it names it to forbid it. It also adds their size to the
     driver's prompt measure, saying what it can't count (the user's instructions, skill
     descriptions, MCP schemas).

## Alternatives discarded
- **Declare the run's skills in `lictor.json`.** The maintainer rejected it: the harness is the
  person's, and the right default is everything but Lictor's own.
- **A consultant subagent defined by Lictor.** Rejected too: if there is one, it is a subagent of
  the person's harness.
- **Keep `--tools` and add `Agent` and `Skill` to it.** It would still remove the person's MCP
  tools and anything a newer CLI adds. It would also keep Lictor deciding the harness.
- **Hide Lictor's skill only with a deny rule.** The skill stays listed and in context, and the
  agent spends a turn trying it (checked 2026-12-15). With `skillOverrides` only, an invalid
  `--settings` would bring it back silently. Both are used.
- **Spend the attempt when a hook rewrites a granted command.** The same failure repeats at every
  call, so scenarios would go to quarantine for the harness's fault.
- **Read the person's hooks or settings to predict rewrites or denials.** Lictor would be
  interpreting the harness instead of recording it. The stream already says what happened.
- **Make the project's allow rules apply in the copy**, by writing the CLI's trust for the copy's
  path or by passing those rules as `--allowedTools`. The first writes the person's
  `~/.claude.json`, an entry per call for a path that no longer exists. The second has Lictor read
  the person's settings to decide what the agent may run, and grant what their CLI chose not to.
- **Put the harness declaration in the fingerprint.** See point 4.
- **Leave the local files out of the copy.** The user's harness, just as unversioned, comes in
  whole. Leaving out exactly the project-local layer would be arbitrary, and it is where the CLI
  keeps the person's «always allow».
- **Keep `conventions` beside `CLAUDE.md`.** Two sources of the same rules, one a reviewed copy
  that drifts, and a 4000-character cap on rules that the harness now loads anyway.
- **Turn automatic memory on.** It is keyed by the copy's path, new at each call. It would never
  see the person's project memory and would only leave directories behind. The maintainer decided
  each attempt starts from zero.

## Consequences
- The run depends on the machine's harness. This is accepted by decision and made visible by the
  record, its ⚠ on change and the report. A green is still the exact tree that passed in a clean
  clone with no harness at all: verification doesn't run the agent's harness.
- The person's allow rules may let the agent run more than before. What it leaves is judged by the
  same gates. Lictor's deny rules hold against allow rules and hooks' decisions, not against a
  wrapper the person allows (point 2).
- The raw stream kept in `.lictor/runs/` now holds what the person's harness prints: hook output
  and MCP results. It is never committed.
- A person's hook that writes to the project's `.lictor/` or `.git/` makes every attempt fail at
  `L0-estado`. `IntegritySnapshot` can't tell who wrote it.
- The harness's paths are protected as far as Lictor can name them (point 7). A bare word of a
  hook's command that HEAD doesn't hold isn't named, and the hooks of the user settings, of
  plugins and of a skill's or subagent's frontmatter aren't read: an attempt may write a script
  one of them runs at every later call. That gives it persistence across calls, not a power it
  didn't have, and what the script writes in the copy is judged by the same gates.
- A rewrite in a call the role's timeout cuts isn't seen: the rewritten form comes only in the
  `result`, which a cut call never emits. That call is judged as a timeout and its attempt is
  spent; the next call's rewrite pauses the run.
- A project whose product lives under `.claude/` can't have Lictor write it. Those files are the
  harness of the agent that would write them.
- With subagents, the CLI leaves a directory per call in `~/.claude/projects/` and in `$TMPDIR`,
  even with `--no-session-persistence`. Lictor doesn't touch the person's configuration;
  `agent-and-lifecycle.md` says so.
- `doctor`'s measure of the driver's prompt still undercounts what the user's harness adds. The
  report gives the first call's real context.
- Every fingerprint changes (`conventions.text` leaves `LictorConfig`, and the profiles lose five
  patterns). There is no backward compatibility: nobody uses Lictor yet.
- Mechanisms to rewrite in `docs/internals/`:
  - `agent-and-lifecycle.md`: the two superseded points, the skill stub's last sentence, and a new
    point on the harness blocking a granted command;
  - `isolation.md`: harness paths, local files, and the call under `IntegritySnapshot`;
  - `verification-env.md`: `rule_files` leaves the profile-only fields;
  - `controls.md`: what Bash admits;
  - `start-contract.md`: the prompt measure;
  - the index of `AGENTS.md`.

## How it is checked
- `tests/unit/test_claude_cli.py`:
  - the command line and environment, `LICTOR_AGENT_ROLE` included;
  - the stream read across cycles, the denials' causes and the declaration split between what a
    file configures and the account's part;
  - `harness_roots`, `harness_named` and `harness_local`.
- `tests/unit/test_claude_stream_captures.py`: each fact of the real CLI's captures
  (`claude_stream_subagent.jsonl`, `_background`, `_hook_rewrite`, `_denials`, `_init_on`,
  `_init_off`, `_init_harness`, `_mcp_tool`, `_mcp_tool_allowed`), including the three tools
  denied by name, present in `init.tools` without the denial and absent with it.
- `tests/unit/test_claude_project.py`: what the adapter reads of HEAD's harness (instructions with
  their imports, hook and MCP commands, `allow` rules).
- Domain, in `[tool.mutmut]`:
  - `tests/unit/test_harness.py`: the declaration's hash and diff, the account's part out of both,
    `excluded_loaded`, and `harness_refusals` (rewritten and granted, whatever the cause;
    compound; not granted; the same command by each cause; by a subagent);
  - `tests/unit/test_harness_record.py`: the record, its ⚠ and the pause's message;
  - `tests/unit/test_harness_paths_domain.py`: which local files reach the copy, and their caps;
  - `tests/unit/test_project_harness.py`: what `doctor` tells of HEAD's harness.
- `tests/unit/test_rules.py`: `classify_agent` with `harness_blocked`, `keeps_attempt`, and
  `pause_reason == "harness_blocked"`.
- `tests/unit/test_agent_events.py`, `test_progress.py` and `test_build_report.py`: the record,
  its ⚠ and the report's section.
- `tests/unit/test_harness_paths.py`: the closure over HEAD and the local files.
- `tests/unit/test_config.py`:
  - `conventions` refused with its message;
  - profiles without the harness roots;
  - `driver_exempt_paths` over a harness root refused.
- `tests/unit/test_verification_env.py`: `LICTOR_AGENT_ROLE` never reaches a verification command.
- `tests/unit/test_preconditions.py`: «Arnés del agente», «Rutas del arnés», invalid settings
  JSON, the `allow` rules a run ignores, and S51 over `CLAUDE.md`.
- `tests/integration/repro/test_phase1_agent_contract.py`: `excluded_skills` and non-empty harness
  roots for `ClaudeCLI` and `FakeExecutor`.
- `tests/integration/repro/test_v0_37_0_harness.py`:
  - a rewritten granted command pauses with 40 and resumes;
  - an attempt can't reconfigure the next one (exit 10 naming the path);
  - local files reach the copy and never a commit;
  - what the harness leaves in the copy is rejected with its remedy, and passes once ignored;
  - a hook writing state fails the attempt at `L0-estado`.

## Amendment for 0.39.0 (2026-12-24): `doctor` tells what each call started with

The maintainer's decision (D2, 2026-12-24, after encina's first phase, whose calls started with
39,379 to 44,340 tokens): the harness is the person's. Lictor informs and the person decides;
`lictor.json` doesn't choose what is loaded, and Lictor doesn't touch their configuration. Design
and review by Fable: `.audits/qa/0.39.0/arnes-pendientes.md` and `pequenas-revision.md` (P6).

1. **What is told is measured, and named for what it is.** Each call's `prompt` in the journal
   gains its `bytes`; the context the call started with, less that prompt, is what at least wasn't
   Lictor's. It is called «Contexto de partida», never the harness's cost: it also holds the
   backend's base, which can't be removed or told apart without a call with an empty harness, and
   the project's and the user's instructions. No text promises a saving.
2. **`doctor` tells the last run that measured it**, by its id, with no ⚠ and no threshold, and as
   data in `doctor --json`. It makes no probe call, doesn't read `~/.claude` and converts nothing
   to money: the one cost it tells is the shortest call's, a fact of the journal.
3. **The remedy is in the person's configuration.** The backend's adapter words it
   (`Executor.harness_remedies`), a line per piece a call declared. It follows the documentation;
   no capture of the real CLI pins it yet (`start-contract.md` lists what is pending).
4. **The report's «Denegaciones» says what a rule can open** (E17): an `allow` rule of the user
   settings opens what no rule allowed; nothing opens what Lictor denies.

Discarded: choosing the harness in `lictor.json`, passing `skillOverrides` or
`--strict-mcp-config` on Lictor's own account, and a Lictor skill that writes
`.claude/settings.json`: each is deciding the harness for the person.

## Amendment for 0.39.0 (2026-12-24): what is excluded is a list of names
The skills Lictor keeps out of its calls (`LICTOR_SKILLS`: `lictor` and `lictor-bootstrap`) are a
list of names, independent of the skills a version packages (`SKILLS`), so no agent of a run loads
one of Lictor's whether or not this version brings it.
