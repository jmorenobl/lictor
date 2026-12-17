# ADR-0007: Cada control declara su momento: en cada intento o solo en `lictor check`

## Estado
Aceptada (2026-11-13). Sale de la sesión de diseño del paso 4a del plan de pruebas y controles (F23) y la revisaron el mismo día dos revisores independientes.

## Contexto
Hoy un run ejecuta todos los controles de `lictor.json` en cada intento de cada escenario (`VerifyAttempt._run_commands`), y `lictor check` ejecuta los mismos. El nivel (`level`) es una etiqueta: dice qué es un control, no cuándo corre.

Eso obliga a elegir entre dos males con un control que no debería correr en cada intento:

- **Dejarlo en el run.** Con el `lictor.json` de Lictor, cada intento de cada escenario pagaría 1,5 min de mutación, además de la auditoría de dependencias (medido en la CI el 2026-11-12). Es el antipatrón 3 del patrón de pruebas: ejecutarlo todo en cada iteración.
- **Quitarlo** (`"enabled": false`). Entonces tampoco corre en `lictor check`, y la CI del proyecto tiene que lanzarlo por su cuenta, fuera de Lictor.

La matriz de momentos del patrón (sección 3) saca del intento dos clases de control, por razones distintas:

- **Por coste:** la mutación, que no cabe en el presupuesto del intento.
- **Porque el cambio no lo puede tocar:** la auditoría de dependencias. El agente no puede cambiar `pyproject.toml` ni `uv.lock`, así que auditarlos en cada intento no aporta nada.

Los secretos no están en ninguna de las dos. El agente puede escribir un secreto en `src/`, `gitleaks` tarda segundos y revisa el historial: un secreto que llega a un commit verde obliga a reescribir commits que llevan `Scenario:`. Van en el intento.

El plan aprobado (decisión 8) fija la primera versión: un campo `stage: attempt | check`, sin `run_end`. Este ADR decide lo que el plan deja abierto.

## Decisión
1. **Cada control tiene un campo `stage`**, con dos valores:
   - `attempt` (por defecto): corre en cada verificación de un run y en `lictor check`, como hoy;
   - `check`: no corre en el run; corre solo en `lictor check`.

   El nombre no es `when`: `when_exists` y `when_plugin` son condiciones para saltarse un control, y `"when": "check"` se leería como «cuando sea check». Tampoco se reutiliza `level`, que diría a la vez qué es un control y cuándo corre.

   Lo llevan `ControlConfig` (el control resuelto, y el del perfil) y `ControlChange` (lo que escribe `lictor.json`). Se escribe por `id`, como `mode`, y también vale en un control que el proyecto añade. La aceptación no tiene `stage`: es el oráculo y corre siempre.

   **Cuándo va un control en `check`:** cuando el agente no necesita ver su fallo para corregir su trabajo, porque no cabe en el intento o porque el intento no puede cambiar lo que comprueba. Lo que el agente tiene que ver va en el intento: solo recibe el fallo de lo que bloquea en el intento.

   **Un perfil puede declarar un control `check`, pero hoy ninguno lo hace.** Si un perfil lo hace algún día, cambia lo que protege el run de todos sus proyectos sin que lo escriban, y va en el CHANGELOG como un cambio.
2. **`stage` y `mode` son ejes independientes,** y valen las cuatro combinaciones:

   | | `attempt` | `check` |
   |:--|:--|:--|
   | `block` | Para el intento, como hoy | Solo hace fallar `lictor check` (exit 10) |
   | `measure` | Mide en cada intento, como hoy | Mide en `lictor check` |

   - **`min_score` vale igual en los dos momentos:** `enforce_min_score` ya se aplica en `CheckProject`.
   - **Lo que mide un control `measure` + `check` solo queda en la salida de `lictor check`:** `check` no deja informe, y cada `check` sustituye `.lictor/check/`. Quien quiera conservarlo lo guarda su CI.
   - **`level`, `--level` y `--control` no cambian:** `lictor check --level L4` ejecuta los controles L4 de cualquier momento. Por eso el cierre local de AGENTS.md (`--level L1,L2,L4`) seguirá ejecutando `audit` aunque esté en `check`.
   - **`lictor check` marca los controles `check` en su salida** («✗ mutation (solo en check)»), para que un fallo tras un run se lea como lo que es.
3. **El run no ejecuta los controles `check`,** ni los registra como omitidos en cada intento.

   **El filtro es una regla del dominio,** que aplica `bootstrap`. `VerifyAttempt` solo recibe los `attempt`, así que no necesita saber del momento. `GraphContext` recibe aparte la lista de los `check`, para nombrarlos (punto 4).

   **Lo que se compruebe antes de empezar depende del momento:**
   - el `preflight` de un run y la reanudación (`_check_resume_guard`) buscan solo el programa de los controles `attempt`: uno que solo usa `check`, como un `gitleaks` que está en la CI y no en la máquina, no impide empezar ni reanudar;
   - `doctor` busca el de todos, porque responde también por `lictor check`, pero el que falta de un control `check` es un aviso (⚠), no un fallo: un run empezaría igual, y solo `lictor check` fallaría. Un comando vacío sigue siendo un fallo, sea del momento que sea, porque es un error del proyecto.

   **La huella de la configuración incluye los controles `check` enteros.** Cambiar el momento de un control, o el `run` o el `min_score` de uno `check`, impide reanudar (exit 10), como cualquier otro cambio de lo que se verifica. Se acepta aunque el run no ejecute esos controles: `run.started` ya los listó, y el motivo final los nombra.
4. **En el run, los controles `check` se nombran dos veces, nunca por intento:**
   - **En `report.md`.** `run.started` los lista en `check_controls`: una lista de `{id, level, mode, min_score}`. `report.md` los saca de ahí, en una sección propia, «Controles solo en `lictor check`», antes de «Controles en medición». Un journal sin el campo cuenta como una lista vacía. No salen en «Controles omitidos»: omitido es lo que tocaba en el intento y no se pudo ejecutar.
   - **En el motivo final, en una sola frase.** La añade `_finish`, que es por donde pasan todas las salidas, cuando hay controles `check` y la ejecución commiteó al menos un verde: implementado, colateral o registrado de nuevo. Una salida sin commits, como «Spec inválida» o un error interno, no la lleva. Una parada que se reanuda (pausa, reanudación rechazada) tampoco, porque no pasa por `_finish`.
     - Por defecto: «Quedan sin comprobar mutation y audit, que solo corren en `lictor check`: ejecútalo antes de integrar.»
     - En un worktree enlazado, cuando el run para antes de su final (por ejemplo, con exit 10 después de algunos verdes), la frase nombra dónde ejecutarlo, sin invitar a integrar: «… ejecútalo en `<ruta del worktree>`, donde está la rama lictor/x, antes de integrar.» Sin la ruta, la persona lo ejecutaría en su checkout, que verifica otro commit.
     - Cuando un run en un worktree enlazado llega a su final, que es cuando sale `integration_hint`, se funde con él: «El resultado está en la rama lictor/x, en `<ruta del worktree>`. Quedan sin comprobar mutation y audit, que solo corren en `lictor check`: ejecútalo en ese worktree, o deja que lo haga la CI de la pull request, antes de integrarlo con `git merge lictor/x` o con una pull request.»
     - Sin controles `check`, o sin commits, `integration_hint` sale solo, y también nombra la ruta del worktree: «El resultado está en la rama lictor/x, en `<ruta del worktree>`: intégralo con `git merge lictor/x` o con una pull request.»

   `lictor status` y las líneas de progreso de `RunProgress` no los muestran.
5. **Si `lictor check` falla tras el run, los escenarios siguen verdes y el arreglo es de la persona.** Es lo mismo que una CI que falla después de fusionar:
   - el verde de un escenario lo da su commit con el trailer `Scenario:`, verificado por los controles `attempt` y la aceptación, y `check` no lo cambia ni lo retira;
   - Lictor no culpa a ningún escenario, no marca la rama y no hay código de salida nuevo: `check` sale con 10, como con cualquier control bloqueante;
   - el siguiente run no lo ve: sus intentos no ejecutan ese control, y sigue commiteando verdes encima.

   Si eso se queda corto (que el agente reciba el fallo, o que la rama no se pueda integrar), la respuesta es `run_end`, que necesita decidir antes a qué escenario culpa y en qué estado deja la rama. No entra en esta versión.
6. **`doctor` avisa (⚠) siempre que haya controles `check`,** sin cambiar su código de salida: «Controles que solo corren en `lictor check`: mutation y audit. Un run no los ejecuta: solo protegen lo que integras si tu CI ejecuta `lictor check`.».
   - **Sale en cada `doctor`, también cuando la CI sí ejecuta `check`.** Es un ⚠ permanente, y se acepta: no hay forma fiable de saber qué ejecuta la CI. Buscar `lictor check` en `.github/workflows/` daría una tranquilidad falsa, con otro sistema de CI, un script intermedio o un paso desactivado.
   - **Si `lictor.json` no carga, no sale:** sin configuración no hay controles que nombrar, y ya sale `✗ Configuración`.
7. **La skill explica el momento al proponer un control,** en lenguaje llano y con el criterio del punto 1:
   - **En `skill/body.md`,** genérico y sin nombres de herramientas. Al proponer `"stage": "check"`, la skill dice dos cosas: hay que añadir `lictor check` a la CI del proyecto, y un fallo ahí después del run lo arregla la persona.
   - **En `python-uv.skill.md`.** Los cuatro controles del perfil (`lint`, `types`, `unit` y `coverage`) van en cada intento. Si la persona añade mutación o una auditoría de dependencias, la skill propone `check`, con un ejemplo de cambio por `id`. Un control de secretos va en cada intento.
8. **El perfil `python-uv` no cambia de valores:** sus cuatro controles son `attempt` según la matriz.

   **El `lictor.json` de Lictor pone `mutation` y `audit` en `check`.** `secrets` se queda en `attempt`, por lo dicho en el Contexto. `coverage` y `coverage-domain` también se quedan: `coverage-domain` lee el `.coverage` que deja `coverage` en el mismo clon, y el cargador no puede ver esa dependencia, porque no está declarada. ADR-0008 no la declara (su punto 10): sigue sin declarar, y los dos controles se quedan en `attempt`. Lo que corre en la PR no cambia, porque la CI ya ejecuta `lictor check --keep-going --level L1,L2,L4,L5`.
9. **No se conserva la compatibilidad con la 0.3.0:** Lictor no tiene usuarios todavía. `stage` entra en la huella como cualquier otro campo, así que un run a medias de la 0.3.0 no se reanuda con la 0.4.0 (exit 10). El CHANGELOG lo dice en una línea. El test de la 0.2.0 (`test_a_lictor_json_of_0_2_0_keeps_its_fingerprint`) se actualiza con la huella nueva.
10. **`run_end` queda fuera** hasta que `check` se quede corto, y antes necesita su respuesta al fallo (punto 5).

### Las tres condiciones de «Dirección para F23»
1. **Lo verificado es lo que se commitea.** Se cumple. Los verdes de escenario solo salen de `VerifyAttempt` y `CheckRed`, sobre el candidato en un clon limpio, y ninguno de los dos depende de los controles `check`. `CheckRed` no ejecuta controles. `lictor check` no mueve ninguna rama ni da verdes: su commit candidato queda fuera de la rama.

   **El agente no puede pasar un control a `check` para librarse de él,** por lo que es fijo:
   - el run lee los controles una vez, al arrancar (`bootstrap`);
   - `IntegritySnapshot` restaura `lictor.json`;
   - un cambio de la huella impide reanudar.

   `paths.protected` también lo nombra, pero es una decisión del proyecto, que un `paths` escrito puede reemplazar. Lo único nuevo es que una persona puede sacar un control del run con una línea, y eso es la decisión misma.
2. **Un control «al final del run» necesita su respuesta al fallo.** No aplica: un control `check` no corre en el run. El punto 5 dice qué pasa cuando falla fuera del run.
3. **Las puertas que bloquean son deterministas.** No cambia nada: `stage` mueve controles que ya existían, no añade puertas, y ninguna depende de un modelo.

## Consecuencias
- **Un control `check` no protege los commits del run,** solo lo que se integra si alguien ejecuta `lictor check`. Lo mitigan el motivo final, `integration_hint`, el aviso de `doctor` y la skill. Un proyecto cuya CI no ejecuta `lictor check` y que desoye el ⚠ no tiene ese control. Es el riesgo que se acepta.
- **Un run sobre una rama con un control `check` en rojo sigue commiteando verdes encima.** Nada lo para hasta que la persona lo arregla. También es un riesgo aceptado.
- **El agente no ve los fallos de un control `check`.** Un 92 % de mutación frente a un mínimo de 95 no le llega en ningún intento. Lo arregla la persona, o un run nuevo con escenarios que lo pidan.
- **`lictor check` deja de ser solo «lo que `run` haría»:** ejecuta los controles de los dos momentos, así que es lo que haría el run más lo que el run deja para después. AGENTS.md, el README y la ayuda de `check` lo dicen así. No hay `--stage`: `--level` y `--control` bastan para elegir.
- **Un run con controles caros cabe en el presupuesto del intento** sin quitarlos del proyecto.
- **Lo que cambia en los tests:**
  - el test de la 0.2.0 (punto 9);
  - `schema/lictor.schema.json`, que se regenera porque `ControlChange` tiene un campo más;
  - unitarios de la regla del dominio que filtra por momento y de la frase del motivo, que entran en `[tool.mutmut]`.

## Alternativas descartadas
- **`when: attempt | check`.** Choca con `when_exists` y `when_plugin`, que son condiciones.
- **Usar `level` para el momento,** con un nivel por momento. Mezcla qué es un control y cuándo corre, que es lo que el patrón critica de la propuesta original de niveles.
- **Listar los controles `check` como omitidos en cada intento.** Llena «Controles omitidos» con lo mismo en cada intento, y lo confunde con lo que no se pudo ejecutar.
- **`run_end` en esta versión,** una vez sobre el último commit. Exige decidir a qué escenario se culpa y en qué estado queda la rama, y el caso que lo justifique todavía no existe.
- **Que `doctor` detecte si la CI ejecuta `lictor check`.** Es una heurística que solo vería algunos sistemas de CI, y su silencio se leería como una garantía.
- **Comprobar en el `preflight` del run, o en la reanudación, los programas de los controles `check`.** Pararía un run por un programa que no va a usar.
- **La frase del motivo en cualquier salida.** Con una salida sin commits no queda nada que comprobar, y la frase sería ruido.

## Amendment for 0.36.0 (2026-12-15): `python-uv` declares a `check` control, `suite`

**Status.** Accepted (2026-12-15), after Fable's review of PR #117; Jorge delegated the choice of
`block`.

**Context.** In plantilla-django (`MEDICION.md`) `uv run pytest` failed 5 tests that depend on the
order (one suite leaves state another needs clean), while `unit` and the acceptance, run apart,
both passed: no control of the profile runs everything together, and a run can't see it.

**Decision.**

1. **`python-uv` adds `suite`:** `uv run pytest -q --junitxml {out}`, what the runner collects
   without a path by the project's configuration, level L2, `report: "junit"`, `mode: "block"`,
   `"stage": "check"`, `empty_exit_codes: [5]`, `timeout_s: 1800` (`unit` and the acceptance at
   their 600 each, with room). Point 1 foresaw a profile doing so; point 8, «el perfil
   `python-uv` no cambia de valores», no longer holds.
2. **Why `check`:** by point 1's criterion. It repeats what every attempt already runs, so it
   doesn't fit the attempt's budget, and what it adds (a dependence between suites) is not a
   failure the agent of one scenario needs to see to correct its work. It costs `check` a second
   run of `unit` and of the acceptance.
3. **Why `block` and not `measure`:** a test that fails is a failed test, whichever command runs
   it. With `measure` a CI that runs `lictor check` exits 0 with the suite red, which is exactly
   plantilla-django's case. Nothing in a run blocks on it; `lictor check` exits 10. A person can
   write `"mode": "measure"` or `"enabled": false` by `id`.
4. **Point 6 accepted a permanent ⚠ when the person chose a `check` control; now the profile
   chooses it for every project.** So `doctor` tells it with ✓ and a detail while the only `check`
   controls are the profile's own, and keeps the ⚠ once the person puts any other in `check`. The
   sentence of the final reason (point 4) stays: what `suite` checks is still unchecked after a
   run.
5. **Every mechanism that asks which control runs a file asks only of the controls that ran.**
   `suite` names every test and loads every helper, and the survey sees it as any other command.
   Without this it silenced, in every run of the profile:
   - «tests que un control nombra y no ejecutó» and «Python fuera del código que ningún control
     lee» (H2): a command with no report read as «trust the survey». Now `unexecuted_changes`
     gets only what the verification ran (a run's `attempt` controls and the acceptance, or what
     `check` executed);
   - «Tests de la CI» and the agent's rule on them (S58), computed over the tests no control
     names. Now they are computed over the tests a run doesn't execute; when `check` runs all of
     them too they are «de la CI y `lictor check`», and a test the CI runs is never `solo_check`.
6. **`check` doesn't fail on what the run accepted.** `lictor_deprecations` set the driver's
   tests aside by process (`LICTOR_ACCEPTANCE`), so a sealed driver test that warned of what the
   next pytest removes passed the acceptance and failed `suite`. Now it tells them by path: every
   command gets `paths.driver` in `LICTOR_DRIVER`, and the plugin lifts its filter around each
   of their tests. What does still differ is the environment: `suite` runs in the empty
   verification environment, so tests the skill sends to the CI (services, other databases) run
   there and may fail it. The skill and `controls.md` say what to do at adoption: run
   `lictor check --control suite`, and narrow its `run` or drop it.
7. **Workspaces:** from the root it collects every member's tests; two members with a test file of
   the same name stop it with «import file mismatch», as they stop the person's `pytest`, which
   `doctor` already warns of («Nombres de módulo de los tests»).
8. **The profile stays `python-uv@0.4`.** What a run verifies doesn't change: its attempts, HEAD
   before it and the driver's commit run the same controls. ADR-0008's point 1 versions what a
   change makes a run verify differently; `suite` only adds to what `lictor check` verifies, and
   only fails what the person's `pytest` already fails. One edge does change: a person's `attempt`
   control that collects `paths.driver` (as `unit` changed to a bare `pytest`) no longer fails on
   what the next pytest removes in the driver's tests, which are now told by path everywhere. The configuration's fingerprint changes,
   so a run half done with 0.35.0 doesn't resume.

**Consequences.** `lictor check` goes from 0 to 10 for every `python-uv` project whose bare
`pytest` fails; every run that commits a green names `suite` in its final reason and in
`report.md`. Lictor's own `lictor.json` drops it (its `coverage` already runs every test but
`repro` together, and a bare `pytest` would add the whole `repro`), and so does the light project
of the repro cases; `test_v0_36_0_suite.py` runs with it on.

## Amendment for 0.38.0 (2026-12-16): a third moment, `run`

**Status.** Accepted (2026-12-16), decided by Fable by delegation. It answers what points 5 and 10
left open («`run_end` needs its answer to the failure») with the answer the consolidation and
`suite` already gave in 0.36.0: nobody is blamed.

**Does a green change meaning without the person asking?** No. The default of `stage` stays
`attempt`, no profile declares `run` (point 9 forbids it) and Lictor's own `lictor.json` doesn't
use it. With no `run` control a run executes exactly what 0.37.0 did: the same controls in each
attempt, the same acceptance, the same events; the new node does nothing. With a `run` control,
written by the person, its greens stop being verified by that control in each attempt: the same
decision point 1 already gave her with `check`, with more protection, not less.

**Context.** In a real project (sponsio, 10 runs) `unit` took 958 of the 1,334 seconds its
controls took, 9.7 s in each of 99 verifications, and failed in none. Point 1's criterion («when
the agent does not need to see its failure to correct its work») fits it, but the only other
moment was `check`, where the run never executes it: the person had to choose between paying it
in every attempt and not running it at all before the run ends.

**Decision.**

1. **`stage` gains `run`.** A `run` control runs once, at the end of the run, over the HEAD of its
   branch in a clean clone, and in `lictor check`. It runs in no attempt, in no refactor, not on
   the driver's commit and not in the second run of ADR-0026. The order of the moments is
   `attempt` < `run` < `check` (`stage_rank`). The default stays `attempt`.
2. **Only a control that defines no green may go there.** Four rules hold it, none of them a
   matter of trust:
   - the acceptance has no `stage`, as before;
   - a reader runs at the moment of the control it reads, or later: a `lictor.json` with an
     `attempt` reader of a `run` control exits 10 (the rule point 2 of ADR-0008 already had for
     `check`, now over the three moments, `reader_problems`);
   - a control where a person's test waits for a scenario (ADR-0026) is part of that scenario's
     green: a `run` control whose report holds a case with the mark exits 10 on HEAD before the
     run, naming the control and the scenario, and at the end of the run, where every green is
     due, the case is overdue and fails its control;
   - a control with `report: "api"` compares the public API with the run's base and judges each
     attempt with it: in `run` it exits 10 at load (`stage_problems`).

   Whatever else the run computes from its controls (the refactor's measures, the proof level, the
   agent's commands and grants) it still computes from the `attempt` ones alone: a control moved to
   `run` leaves them, and `report.md` says so.
3. **When it runs.** After the last scenario and after the consolidation, before the pause for a
   person's assertion (whose commits are empty, so the tree verified is the tree left), in a node
   of its own, `verify_run`. Only when the run has `run` controls and changed its tree: an empty
   commit (a collateral, an assertion) changes nothing a control runs, and a run that left the
   tree it started from has HEAD, which the start contract already checked (`run_stage_due`, the
   tree of `started_at` against HEAD's and the one already verified). Without `run` controls
   neither the node nor the run's end asks git anything. Every `run` control runs even when one
   fails. They get `LICTOR_DUE` with every green, as a refactor's verification does. The run
   records `lictor.run.verified.v1`, after which a kill makes the resume run them again.
4. **The answer to a failure: nobody is blamed.** A blocking `run` control that fails, one that
   changes the run's state or one that leaves the environment changed:
   - retires no green, marks no commit and moves no branch: each green is what its attempt
     verified, and `report.md` already says with what;
   - blames no scenario and calls no agent;
   - ends the run with **exit 20**, a new code: «the work is on its branch and a control of the
     run's end fails; fix it before integrating». The precedence is `11 > 30 > 10 > 20 > 0`: with
     quarantines the run still exits 30, with scenarios held by a conflict 11, and every one
     of those reasons carries the sentence (`final_reason`, once). A measuring control never changes
     the exit;
   - reaches the person in the final reason, in `report.md` («Controles del final del run») and in
     the terminal.

   The boundary with 40 has three cases. An environment that can't be built is not caught: it
   exits 40 as in `verify`, and the checkpoint stays at `verify_run`, so `lictor run` resumes
   there. An environment that changed before anything runs ends the run with 40, as an early
   exit: no `run` control ran, and the reason names them. An environment that changed during or
   after the run of the controls, or a tampered state, blocks them all: 20, with that reason,
   since project code that ran in a control did it.

   A new run on that branch finds the control red on HEAD and stops with 10, as with any blocking
   control: unlike a `check` control (point 5), a red `run` control is not committed over.
5. **Before a run starts.** The start contract runs on HEAD the controls that block in `attempt`
   and in `run`. `preflight` and the resume guard look for the programs of both; `doctor` tells the
   `run` controls with ✓ and a detail, never ⚠: the run executes them.
6. **An exit before the end names them when the run changed its tree** (10, 11, 40). A pause is
   not an exit: the run will execute them. A pause after the end's check tells its failure, while
   HEAD keeps the tree it checked (`run_stage_failed_ids`).
7. **`lictor check` runs the three moments** and doesn't mark a `run` control. `--level` and
   `--control` choose across them; there is still no `--stage`.
8. **Lictor suggests, the person decides.** `report.md` proposes `run` for an `attempt` control
   that failed in no verification of a run with at least ten, that nothing of the attempt reads,
   where no person's test waits, without `agent_fix` or `min_score`, and that took at least 60 s
   and 5 % of the run's verification time. It says what the move costs: a failure at the end is
   the person's to fix.
9. **No profile declares a `run` control.** The `Profile` validator refuses it. A profile, or a
   preset, that moved a control there would change what every project's greens were verified with
   without the person writing it: that takes its own amendment and the person's yes.
10. **`run_end`'s other half stays out:** giving the failure to an agent. It needs its measure
    first: how many runs end in 20, and on what.
11. **`lictor register` executes no control and names none.** Its commits are empty and it
    verifies no `attempt` or `check` control either; naming the `run` ones would be the only
    sentence about controls of a command that executes none. The next run executes them on HEAD
    before it starts. `run --assert` resumes after `verify_run`, which ran over the same tree.

**Consequences.**

- A green of a run with a `run` control wasn't verified by it in its attempt; the run's end was.
  Between the two a scenario may break it and three more be committed on top: nothing stops them,
  and the fix is the person's. It is the risk point 1 accepted for `check`, bounded by the end of
  the run.
- The agent never sees a `run` control's failure, and isn't given its command.
- The graph has 20 nodes. `ExitCode` has `RUN_CONTROL = 20`. The configuration's fingerprint
  already holds `stage`: changing it refuses a resume.
- `lictor check` is still «what `run` would, and what it leaves for later».
- A run with `run` controls that ends in 0 has them green over its HEAD's tree, or didn't change
  the tree.

**Alternatives discarded.**

- **Blaming the last scenario, or bisecting to the commit that broke the control.** The control
  was red for a tree, not for a scenario; a bisection costs a run of the control per step and
  still can't undo a green whose own verification passed.
- **Exit 0 with a warning.** An unattended launcher would integrate a branch with a blocking
  control red.
- **Exit 10.** In `run`, 10 means «can't start or resume: fix the configuration»; here the run
  did all its work.
- **Running it after each green instead of at the end.** That is `attempt` without telling the
  agent: the cost of one moment and the feedback of the other.
- **Letting a profile declare it now,** for `unit` in a strict preset. Point 9.

## Amendment for 0.38.2 (2026-12-17): `doctor` tells the moment with ✓

Point 6 made `doctor` warn (⚠) whenever a control is `check`. The amendment of 0.36.0 already told
the profile's own with ✓. P7 (aip-runner, 0.37.0) saw the warning in every `doctor` for
`mutation` and `audit`, which the person had written `"stage": "check"` for: a warning that
repeats a written decision teaches not to read the others.

**Decision.** A control reaches `check` because the profile declares it or because `lictor.json`
writes `"stage": "check"`; there is no third way. Both are decisions already written, so
«Momento de los controles» is always ✓ with its detail (`moment_detail`): the `run` controls,
then the profile's `check` ones, then the person's, saying that `"stage": "run"` would run them
once at the run's end. No mechanism of «accepted warnings» is added: the written key is the
acceptance.

**What doesn't change.** The sentence at the end of each run and in `report.md` («quedan sin
comprobar … que solo corren en `lictor check`»): that is the moment the person can act on it. A
run's behaviour, the fingerprint and every exit code stay as they were.
