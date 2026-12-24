# Project structure

```
├── pyproject.toml              # Build config, tools (ruff, mypy, pytest, mutmut)
├── lictor.json                 # Quality gate profiles and control configurations
├── .importlinter               # Architectural contract definitions
├── examples/                   # demo-iva, prestamos-biblioteca (adopting a project with code), puntos-de-entrada (entry points and a test base), structure-rules (structure rules as a person's tests)
├── src/lictor/
│   ├── domain/                 # Pure domain: model.py, rules.py, routing.py, errors.py
│   │                           # driver_verdict.py: the fresh driver judged test by test
│   │                           # departures.py: what a test's steps opened or launched
│   │                           # entry_points.py: which steps name one, and whether they enter
│   │                           # entry_start.py, base_proof.py: what a start says of both
│   │                           # entry_journal.py: what a run's events say of each scenario's entry
│   │                           # unmoved_tests.py: accepted tests no constant moved from the red
│   │                           # observed_memory.py: what an observation of HEAD depends on
│   │                           # driver_repair.py: what the driver's retry repairs, and its block
│   │                           # attempt_repair.py: what the implementer's retry repairs
│   │                           # driver_head.py: whether HEAD's driver is judged first (attempt 0)
│   │                           # excluded.py: what a run leaves out (held, to_assert)
│   │                           # scenario_tests.py: each asked scenario's test, by its ID
│   │                           # assertion.py: what a person asserts, and the pause's rules
│   │                           # declared_decisions.py: what an agent decided by itself
│   │                           # services.py: services, when each starts, resets and stops
│   │                           # external_service.py: who pays when one Lictor doesn't start is silent
│   ├── application/
│   │   ├── ports.py            # Protocols (Executor, EventLog, Clock, Vcs, Runner, etc.)
│   │   ├── anchor.py           # What the checkpoint records for a resume to compare
│   │   ├── interface_check.py  # The interface impostor's proof, shared by red check and probe
│   │   ├── entry_check.py      # Which entry points tests go in through, observed and judged
│   │   ├── entry_report.py     # What report.md tells of the entries, the unmoved and the base
│   │   ├── start_foundations.py # The entry points and the test base, checked at the start
│   │   ├── base_proof.py       # The base's runs: observed, and without each service
│   │   ├── observed_memory.py  # What was observed of a commit, in .lictor/observed/
│   │   ├── service_session.py  # One clone's services around its commands (0.38.1)
│   │   ├── repair_start.py     # What a retry's copy starts from: its attempt's tree, or HEAD
│   │   ├── run_files.py        # Evidence paths under runs/, the agent's copy and the clean tree
│   │   ├── spec_history.py     # Green commits and the spec hash of each in its own tree
│   │   ├── verification_env.py # Verification environment: build, hash, rebuild
│   │   └── usecases/           # Use cases; assert_scenarios.py probes what a person asserts
│   ├── adapters/
│   │   ├── agents/             # Agent executors (Claude CLI, Fake, etc.)
│   │   ├── vcs/                # Version control adapters (git CLI)
│   │   ├── runner/             # Subprocess and command runners; a service's guard and host
│   │   ├── readers/            # Report parsers (exit_code, junit)
│   │   ├── spec/               # Gherkin parser adapters
│   │   ├── store/              # Event store & clock adapters
│   │   └── config/             # Profile loader and Pydantic schemas
│   ├── orchestration/          # LangGraph state machine & workflows
│   ├── prompts/                # Agent system prompt templates
│   ├── tools/                  # Lictor's own agent commands, copied per call (lictor_remove.py)
│   ├── bootstrap.py            # Composition root / dependency injection wire-up
│   └── cli.py                  # Typer CLI entrypoint
└── tests/
    ├── unit/                   # Fast isolated unit tests
    └── integration/            # Architecture tests and cross-layer integration tests
```
