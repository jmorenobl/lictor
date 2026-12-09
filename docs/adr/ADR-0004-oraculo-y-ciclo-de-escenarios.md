# ADR-0004: El oráculo se valida antes de sellarse y un verde vale para la especificación de su commit

## Estado
Aceptada. La ADR-0011 cambia el punto 3 para un escenario nuevo que pasa con un driver nuevo: se prueba con un impostor de la interfaz antes de rechazar el driver, y si queda probado se registra como verde colateral después del sello. La ADR-0012 cambia `impostors`: un pendiente nuevo tiene que fallar por una aserción del driver en un Entonces con alguna constante, entre las que hay dos dobles.
The amendment for 0.32.0 (at the end) is Accepted (2026-12-09), after Fable review.
ADR-0025 (0.33.0) changes point 3 (see the note at the end).

## Contexto
El driver sellado decide qué escenario está en verde. La auditoría de la v0.1 mostró cuatro huecos en ese ciclo:

1. **Rojo sin valor (A2).** Cualquier fallo contaba como rojo: un driver sin aserciones (`f30`) o con un error propio (`d10`, `iva.gnral`) se sellaba, y la culpa caía en el escenario.
2. **Verdes que no caducan (M3).** Un verde se derivaba de cualquier trailer `Scenario:`; cambiar lo que pedía el escenario no lo reabría, y el driver no sabía qué escenarios funcionaban.
3. **Verdes colaterales (M2).** Un escenario que otro commit ya hacía pasar volvía al agente con un intento vacío, y `--new` lo rechazaba.
4. **Controles que dependen de una ruta (A7).** Sin `tests/unit`, el control `unit` salía con 4 y bloqueaba a un agente honesto.

El informe JUnit de pytest no dice la clase de la excepción, solo su texto, que controla el código bajo test.

## Decisión
1. **El perfil declara el oráculo** en un bloque `oracle`, que `lictor.json` no puede declarar:
   - `link: "scenario"`: cada test tiene que ejecutar su escenario de Gherkin desde el fichero de ese escenario, no basta con llevar su id en el nombre. Una copia con el mismo tag en otro fichero no vale, aunque esté bajo `features/`: `pytest-bdd` la lee aunque no sea `.feature`, y la especificación solo carga `*.feature`.
   - `red_kinds`: un pendiente vale como rojo si falla por una aserción o por `NotImplementedError` lanzado desde `paths.writable`, fuera del driver.
   - `impostors`: antes de sellar un driver nuevo, la aceptación se repite con cada stub sustituido por `return None` y por `return True`. Cada pendiente nuevo tiene que fallar con alguno. Un impostor que cae, no mapea o conserva un stub no prueba nada. Cualquier fallo cuenta como detectado, así que solo atrapan un test que ignora el valor devuelto: uno sin aserción que lee `calc(...).total` falla con los dos (`AttributeError`) y los supera.
2. **Los hechos vienen de un plugin del perfil** (`lictor_outcome`), copiado al entorno hasheado. Deja en el JUnit la clase y el origen del fallo, por la clase de la excepción, y el escenario que ejecutó cada test. La decisión es una regla pura del dominio.
3. **Un verde vale para la especificación de su propio commit.** Su huella es una forma canónica de lo que exige el escenario, calculada del `.feature` en el árbol del commit verde más reciente. Si difiere de la actual, el escenario se reabre. No hay trailer nuevo ni migración. Un pendiente que pasa en el rojo se juzga según el driver:
   - Con el driver sellado, su test quedó probado al sellarlo: un reabierto se vuelve a registrar sin agente con un commit vacío (pasa, por ejemplo, si el escenario no se encontró en el árbol de su commit verde, porque cambiar `features/` invalida el sello) y uno nuevo es un verde colateral.
   - Con un driver nuevo, nada distingue un test que pasa de uno vacío. Un nuevo se rechaza como reintentable (`sin_prueba`): en un proyecto nuevo `src/` solo tiene stubs, así que casi siempre es un test que el agente puede arreglar. Solo al agotar los intentos para con exit 10, y el mensaje dice primero que se corrija el test y después cómo registrarlo con un trailer `Scenario:` si un commit anterior ya lo implementaba.
   - Un reabierto que pasa con un driver nuevo para con exit 10 sin reintentar (`especificacion_cambiada`): el paso puede conservar el valor antiguo y la implementación antigua lo pasa. Solo una persona sabe si el cambio fue de redacción; si la implementación ya cumple la nueva especificación, lo registra con el trailer, y si no, su test no detecta el cambio.

   Así, antes del sello el rojo no registra nada: la rama solo avanza al commit del driver.
4. **Los colaterales se registran sin agente.** En la verificación, con un commit vacío encadenado al candidato (`Lictor-Collateral`), al que la rama avanza en un solo paso. En el rojo, con el driver sellado. El ancla acepta ese commit solo con el rojo pendiente, sobre la cabeza anclada y con su mismo árbol.
5. **`commit_tree` rechaza un commit vacío** salvo que se pida: un intento sin cambios falla en `L0-sin-cambios`.
6. **`when_exists`** permite omitir un control cuya ruta no existe ni en HEAD ni en el intento. Eliminarla hace fallar el control.

## Consecuencias
- Un driver nuevo cuesta dos ejecuciones más de la aceptación, solo si tiene escenarios nuevos pendientes.
- El driver de `python-uv` tiene que usar `pytest-bdd`, con cada `raise NotImplementedError` en una sola línea. Un perfil sin plugin no declara `oracle` y conserva las reglas anteriores.
- El plugin corre en el proceso del código bajo test, que puede forjar sus propiedades como ya podía forjar el informe entero (`c6`, incremento 4).
- Quedan sin cerrar: un test que llama a la interfaz y después falla siempre supera clase e impostores, y uno que solo falla porque no puede leer el resultado de un impostor también; un driver reconstruido puede debilitar el test de un verde, que solo tiene que pasar. Si todos los intentos fallan con un error del driver, la cuarentena lo señala como posible driver defectuoso, sin afirmarlo; no señala un driver con una aserción imposible de cumplir ni con un `pytest.fail` en un paso, porque los dos fallan como `assertion`.
- `Scenario Outline` sigue sin admitirse: cada escenario necesita exactamente un test.
- Registrar un escenario que ya pasa con un driver nuevo, nuevo o reabierto, exige hoy un commit vacío con el trailer, a mano.


## Amendment for 0.27.0 (2026-12-02): the driver may declare a conflict, and an exhausted driver names every cause

**Context.** In a real run, the profile's red (stubs that raise `NotImplementedError`) and a blocking
control of the project that checked those functions could not both be met by any driver. The
second attempt saw it and said so in its summary, but had no way to stop: it worked around the clash,
the red check rejected the workaround, and the run stopped with exit 10 and only the last attempt's
error, which pointed at the red, not at the control (S36, S37).

**Decision.**

1. The driver may end its answer with `LICTOR: SPEC_CONFLICT <the two rules, the files and why
   they clash>`, as the implementer does. Its attempt is judged as any other. If the red check
   seals it, the run goes on. If not, the run stops at once with exit 11, the declared conflict and
   the error of that attempt, without spending the attempts left (`driver_conflict_reason`). Exit 11
   already meant «the specification contradicts itself; a person decides». The driver is a new
   source of it.
2. The graph keeps what rejected each attempt of a fresh driver (`driver_rejections`: attempt,
   kind, and the blocking controls behind it). Once the attempts run out, exit 10 names the cause of
   every attempt and the last error, and adds the note on `"driver": false` if a control rejected
   *any* attempt (`driver_exhausted_reason`). The note no longer goes in the agent's error block: it
   is for the person.

**Consequences.** A clash between the profile's red and a person's control costs one driver call,
not all of them. The person reads the cause of each attempt. A conflict declared by a driver that
*can* be sealed changes nothing, as with the implementer.

**The driver's prompt names what is integrated (S65).** It carried every `.feature` whole, the
integrated ones too, whose drivers are sealed and for which the next driver writes nothing. After a
few milestones it went past half the model's context, and the warning's advice («shorten them») was
impossible: removing an integrated scenario retires its behaviour. Now a feature file whose every
scenario is green, with none reopened, goes in as one line: its path, that its driver is sealed, and
where its steps already are, to read them before reusing a step's text. Files with new, pending or
reopened scenarios still go whole. The seal still hashes all of `features/`. The risk is a driver
that writes a pattern an integrated step already has; the line asks it to read those steps first,
and the red check rejects a duplicated pattern as before.

## Amendment for 0.28.0 (2026-12-03): an attempt that judged nothing judges no conflict

**Context.** A declared conflict is judged by its attempt (F54, and S37 above for the driver): if
the attempt fails, the conflict stands. But an attempt can fail without being judged: the
verification environment couldn't be built (`L0-entorno`), or the acceptance didn't end (a crashed
suite, which proves nothing, ADR-0009). With a conflict declared, the driver's run then stopped with
11 and the implementer's scenario went to quarantine as `spec_conflict`. Exit 11 asked a person to
settle a contradiction when the cause was the environment.

**Decision.** `L0-entorno` and a crashed acceptance judge no conflict (`judges_conflict`,
`VerifyResult.judged`). Such an attempt follows the path it would follow without the conflict:

- the implementer's spends the attempt (`_retry_or_quarantine`), and a quarantine once they run out
  says `intentos agotados`, not `spec_conflict`;
- the driver's is a rejection like any other; once the attempts run out the run stops with 10, the
  cause of each attempt (the environment among them) and the conflict, said as not judged.

**Consequences.** Exit 11 keeps its meaning, «the specification contradicts itself», and loses a
source that wasn't one. No exit code is added. A conflict whose attempt the environment left
unjudged costs the attempts left, as any attempt the environment fails.

## Amendment for 0.32.0 (2026-12-09): a driver sealed with a conflict on pending scenarios pauses the run, and a person decides on resume

**Status.** Accepted (2026-12-09), after Fable review.

**Context.** Since 0.27.0 the driver may declare a conflict, and since 0.31.0 the declaration has a
shape (`scenarios`, `rules`, `driver`, `reason`) and a class judged against the run
(`domain/declared_conflict.py`). A conflict is judged by its attempt (F54, S37): if the red check
can't seal the attempt, the run stops with 11; if it seals it, the run goes on, and 0.31.0 only made
the conflict visible (journal, terminal, `report.md`, the final line of every exit).

In a real project's tenth milestone the driver declared that a pending scenario (RIT-003) could not
pass without breaking an integrated one (CON-006). Its attempt was sealed: the pending scenario
failed by an assertion, as the red asks. The implementer of RIT-003 then relaxed the integrated rule
to make it pass; the scenarios that guarded that rule looked at another case and stayed green, and
the run exited 0 after 17 more minutes and 3.47 $. A reviewer outside Lictor found it. The seal
proves that the driver's tests are valid; it can't prove that a pending scenario and an integrated
one can both be met. For a conflict on scenarios only a person can decide, and the cheapest moment
is before anything is implemented on top of it. The driver also named only one of the three
affected scenarios in its declaration (the other two only in its prose), so holding exactly what it
names is not safe.

**Decision.**

1. A conflict of class `scenarios` whose sealed attempt leaves at least one named pending scenario
   still not green after the red check (`pausing_ids`) pauses the run right after the seal, before
   `pick_next`: exit 11, resumable. A named scenario that already passes in the red check,
   registered as a collateral (ADR-0011), doesn't pause, as F54 refutes the implementer's.
   A conflict of class `rules` doesn't pause, by decision: it names no scenario a person could hold,
   and it keeps the note of 0.31.0; not because the seal refutes it, which it can't. `driver` keeps
   the rule of 0.27.0, judged by its attempt. `no_id`, `empty` and `unformed` never give 11.
2. The pause is an interrupt like the others (`pause_reason` `sealed_conflict`), but it resumes only
   with an explicit decision, `lictor run --conflict <decision>`, passed as the value of LangGraph's
   `Command(resume=…)`. Without it, `lictor run` repeats the pause and spends nothing. There is no
   interactive question: runs are unattended. There are two decisions:
   - `dismiss`: go on as 0.31.0 did; every later exit says the person decided to go on.
   - `hold --hold <ID>...` (at least one): those scenarios, any pending ones and not only the named,
     are held. `held` is kept apart from `status` (since 0.33.0 as a reason of the state field
     `excluded`, see ADR-0025): a held scenario stays pending, is never picked and never turns
     green as a collateral (unlike a quarantine, S70), and a run that ends with any exits 11
     saying that a new run would implement them as written.

   The decision is recorded in the checkpoint and is idempotent: the same one again is a no-op
   anywhere, and a different one is refused with 10 and leaves the state alone. A kill between its
   event and its checkpoint leaves it only in the journal (`conflict.decided`): it was taken, so the
   relaunch applies it again, with the same option or none, and refuses a different one.
3. The third way, fixing the specification, is the one that already exists: the person commits the
   fix of the `.feature` in the checkout, without integrating the run's branch, and starts again
   with `lictor run --new --branch <nombre> --replace`; the driver starts from scratch. An `amend`
   decision that keeps the run and rebuilds the driver from a corrected HEAD is not decided (see
   «Not decided here» in ADR-0025).
4. Exit 11 means «a person has to decide before the run goes on or its result is trusted»: a
   contradiction in the specification, or (0.33.0, ADR-0025) a test only a person can assert. It
   gains a resumable source. Whether an 11 can go on is told by its reason and by `lictor status`
   (`awaiting_decision` in `--json`), as with 10 and 40.

**Consequences.**

- A real conflict on scenarios costs the driver's call and its red check, and then waits for a
  person; an unattended run no longer goes on implementing on a specification nobody has decided.
- `dismiss` gives back the behaviour of 0.31.0 for a person who judges the conflict false.
- A held scenario is deferred, not resolved: it stays pending, and a new run picks it up unless its
  `.feature` changes. Its sealed test may still fail, or another scenario's code may already meet
  it: the report says from which verified tree it passes.
- Fixing the `.feature` costs another driver call and another red check, and discards the run's
  greens (their evidence is kept).
- New journal events (`lictor.conflict.decided.v1`; `run.stopped` with the pause, the conflict and
  the pending IDs; `run.resumed` with the decision) and three new kill classes in the recovery
  matrix («pausa sin interrupción», «decisión sin registrar», «decisión registrada»).
- Known limit: what the driver names in prose but not in `scenarios` is only in its text; the prompt
  asks it to name every affected pending scenario in `scenarios`, even when the clash is with a rule,
  and `--hold` takes any pending ID.

## Note for 0.33.0 (2026-12-09): what the seal names as unproved

ADR-0025 (Accepted (2026-12-09), after Fable review) changes point 3 of the original decision (not
of the amendment for 0.32.0). With the sealed driver, a pending scenario's test «was proved when it
was sealed, except those the seal names as unproved»: `seal.json` names the tests the driver was
sealed without (`unproved`), and one of those that passes is left for a person to assert at the end
of the run, never registered as a collateral. With a fresh driver, a new scenario that passes no
longer rejects the driver as `sin_prueba`, and a reopened one no longer stops the run with 10
(`especificacion_cambiada`): each test is judged on its own, and what no retry can prove is sealed
without and asserted by a person. The last consequence of the original ADR (registering by hand)
no longer holds: `lictor run` asks at its end, and `lictor register` judges the test first
(ADR-0006).
