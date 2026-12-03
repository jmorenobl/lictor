# ADR-0024: The files a generator writes are added, never rewritten, and aren't measured as code

## Status
Accepted (2026-12-03), for 0.28.0. It comes from frictions S4, S45 and S48, seen using Lictor on
a real project with an ORM.

## Context
A framework generates some of a project's files: an ORM's migrations, a schema compiled from a
definition, code from an interface description. Three things went wrong with them:

- **The agent couldn't run the generator (S4).** Its tools are the profile's and those the
  controls grant; the generator was neither, so the agent wrote by hand what the generator would
  have written.
- **What it wrote by hand didn't pass the project's controls (S45).** The generator's style is not
  the project's: long lines, mutable class attributes. Each new file cost a round of lint in every
  attempt, and excluding those paths from lint is relaxing a gate, which only the person may do.
- **A refactor rewrote two migrations, and no control saw it (S48).** It made them import a shared
  function of the project. The state they describe was the same, so the framework's own check
  found nothing, and every control stayed green. But an applied migration is history: if that
  function changes, migrations already run somewhere change silently. A person saw it in review.

Lictor had no notion of a generated file: such files were code like any other, under
`paths.writable`, measured by complexity and duplication (migrations repeat one another, so a
refactor was even asked to share code between them), and open to any role.

## Decision
1. **`paths.generated` in `lictor.json`.** The person names where a generator writes, as patterns
   that match folder by folder (`*` is one folder or name: `src/*/migrations`), and a path inside
   what a pattern names is generated too. Each must lie inside `paths.writable` (a pattern is
   judged by its folders before the first wildcard), or the configuration doesn't load: no agent
   could add a file there. A profile doesn't know the project's framework, so only the project
   writes it; it doesn't join or replace anything of the profile's.
2. **Generated files are added, never rewritten.** No role may change or delete a generated file
   HEAD already had (`changed_generated`, from `TreeChange.is_new`). In an attempt of the
   implementer or the refactor `L0-rutas` discards it, with the other paths it discards, and its
   message says those files were written by a generator and already existed. The driver's changes
   to them are discarded silently, as its other forbidden paths are. Insisting on the same file in
   two attempts in a row stops the run for a person, as any path only a person may change does:
   rewriting an applied migration is the person's decision. A new file in those paths is the
   agent's to add, by the generator or by hand, in any attempt; once committed, it is history too.
3. **Their code isn't measured as the project's.** The readers of complexity and duplication leave
   the generated paths out (`measuring_without`, built once in `bootstrap`, so every verification
   of the run, HEAD's before the first attempt, the driver's commit and `lictor check` see the same
   measure): a generated function over the limit doesn't block, a family of clones with fewer than
   two places outside them is gone, and each file's runs in a clone are merged again from the
   places that remain (`without_generated`). The plugins keep measuring everything; what is left
   out is decided in the domain.
4. **`generators` in `lictor.json`.** The commands that write those files. Each is granted to the
   agent as a rule that admits what follows it (`Bash(<command>:*)`), since a generator takes the
   names and options of each new file, added to the agent's tools whatever they were
   (`generator_tools`): writing `agent_tools` isn't needed for it. A command that is empty or
   starts with a space is refused, since its rule would admit every command. See the amendment of
   ADR-0018.
5. **The prompts say it.** The implementer's, the refactor's and the driver's carry one rule,
   before the forbidden paths: where only new files are added, with which generators, and that a
   change to an existing one is discarded (`Generated.rule`).
6. **The other controls still read them.** Lint and format are the person's, configured in the
   project's tools: Lictor relaxes no gate. `doctor` says so in «Rutas generadas» (S45), with the
   paths and the generators: if what the generator writes doesn't pass those controls, excluding
   those paths there is the person's decision, or the agent will adapt each new file by hand.

## Alternatives discarded
- **Comparing a generated file with what its generator would write.** It would see a migration
  edited in its own scenario, but it needs the generator's state (a database, a settings module)
  in the verification environment and a way to run it per file that no profile can know. Point 2
  covers what S48 lost: the files of earlier scenarios.
- **Excluding the generated paths from every control.** It relaxes lint and format, and the
  tests, which may well read those files, without the person deciding it.
- **A profile field.** `python-uv` doesn't know whether a project has migrations, nor where; the
  generic profile even less.

## Consequences
- An agent that needs a change in an existing migration (a data migration that turned out wrong)
  stops the run for a person after two attempts. That is the intended cost.
- Inside the scenario that creates a generated file, nothing checks that it is what the generator
  would write: the person reviews it, as any new file.
- `paths.generated` and `generators` are additive in `lictor.json`; a `lictor.json` of 0.27.0 loads
  unchanged, and both enter `config_fingerprint`, so changing them refuses a resume.

## How it is checked
- `tests/unit/test_generated.py`: patterns, changes to files HEAD had, both measures, the prompt's
  rule, the configuration's problem and the grant.
- `tests/unit/test_verify_attempt.py`: `L0-rutas` discards a deleted migration and lets a new one
  through, in each role; `tests/unit/test_prepare_driver.py`: the driver's change is discarded.
- `tests/unit/test_control_reports.py`: the readers leave the generated paths out.
- `tests/unit/test_config_classes.py`: loading, the grant and both refusals;
  `tests/unit/test_preconditions.py`: «Rutas generadas» in `doctor`.
