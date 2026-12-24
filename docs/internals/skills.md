# The skill `lictor-bootstrap`

What a person starts a project with, or adopts Lictor in one that exists, before the first run. How
a skill is packaged, printed and kept out of the agents is in
[agent-and-lifecycle.md](agent-and-lifecycle.md) («The project keeps a stub of the skill»); this
page says what each of its rules rests on, so that a change of the engine finds the text to change.

- **The text** (0.39.0): `skill/bootstrap.md` is the body (limits and the eleven steps), and each
  part is read at its step and no other: `entradas`, `stack`, `piezas`, `base`, `controles`,
  `cierre` (`skill/bootstrap.<part>.md`). What names a toolchain is in the profile's
  `<profile>.bootstrap.md`, beside its definition. The recipes of `generic` stay in
  `generic.skill.md`: the skill sends there, so there is one copy.
- **Its sizes**: a part has at most 6,000 characters, since it arrives as a command's output, and
  the skill with a profile 12,000, what survives a compaction. `test_skill_bootstrap.py` holds both.
- **Its examples load**: the same test loads every JSON block with the real loader, those of the
  parts with every profile, and compares what the tables quote of `doctor` with what it says.

A rule with nothing behind it is only text: the skill follows it, and nobody else checks it.

| Rule of the skill | What holds it |
|:--|:--|
| It never writes behaviour, the driver, nor commits, nor launches a run | Text. A run judges its own driver and never the person's session |
| It shows each file first, and asks one thing at a time | Text |
| It relaxes nothing, and installs no skill of a third party | Text |
| The blocking controls pass on HEAD; there is no ratchet for debt | «Los controles pasan en HEAD» ([start-contract.md](start-contract.md)) |
| `enters` or `needs`, one of them; the literals of `named_by`; `how` up to 1,000 | The loader (`EntryPointConfig`, ADR-0029) |
| Which scenarios name each point, a literal that names nothing or begins with a space | «Puntos de entrada» (`EntryStart`, ADR-0030); whether it matters is the person's |
| Each `enters` was seen entering on HEAD | «Puntos de entrada», ✗ `config` |
| A step that names a point enters through it | The red, with a profile that observes ([oracle.md](oracle.md)) |
| Every dependency goes in now | «Dependencias de la verificación», for what the controls need; the rest is text |
| A version is checked today, and not one published hours ago | Text; the profile's part says where the package manager holds it |
| A service says who starts it, and `env` names variables that are inherited | The loader (`ServiceConfig`, `_reject_unheard_env`, ADR-0031) |
| What only an external service carries gives no new green | «Puntos de entrada» and «Servicios», as warnings |
| The base is only the person's, and its control blocks and leaves a JUnit report | The loader (`_reject_entries`) |
| The base fails without each service | «Base de pruebas» (ADR-0030) |
| The base reaches no Then and defines no interface a scenario asks for | Text: the crossing of step 9 |
| Each base test and each added control is seen failing once | Text; for a service, «Base de pruebas» |
| The nine capabilities, each covered or «no cubierta» with its reason | Text, in the record |
| «Contexto de partida» is never a cost of the harness, nor a saving | The datum `start_context` ([start-contract.md](start-contract.md)); how it is told is text |
| `docs/bootstrap.md` keeps what was decided | Text. No prompt carries it |
