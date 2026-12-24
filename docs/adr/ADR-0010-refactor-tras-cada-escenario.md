# ADR-0010: Un paso de refactor tras cada escenario

## Estado
Aceptada (2026-11-18). Sale del roadmap tras la 0.4.0 (fase 2) y de la pasada de referencia de la
fase 1. Un revisor independiente comprobó el borrador contra el código, y esta versión recoge sus
hallazgos (punto 12). Enmendada el 2026-11-22 por F71 y F72, y el 2026-11-26 por F84 (al final).
The amendment for 0.31.0 (at the end) is Accepted (2026-12-09), after Fable review.

## Contexto
Lictor lleva cada escenario a verde con la llamada más corta que lo consigue. El agente implementa
para pasar un escenario, no para dejar un diseño, y nada le pide volver sobre lo que ya escribió.
En la calculadora de la pasada de la fase 1, tras 42 escenarios, el código lo muestra (lizard y
jscpd sobre `src`):

| Medida | Al final de la fase 1 |
|:--|--:|
| Complejidad ciclomática máxima | 20 |
| Funciones con CC > 10 | 2 |
| Función más larga | 45 NLOC |
| Duplicación | 9,6 % |
| Módulos | 1 (todo en `__init__.py`) |

Los controles no lo ven porque comprueban otra cosa: lint, tipos, tests y cobertura pasan.

**Refactorizar al final del run no sirve.** El agente de cada escenario construye sobre lo que dejó
el anterior, así que la deuda crece con cada uno. Y un refactor grande al final es el cambio más
arriesgado y el más difícil de verificar de todo el run.

Esta ADR es el «refactor» del ciclo rojo-verde-refactor: después de cada verde, con el mismo
oráculo.

## Decisión

1. **Tras el commit de un escenario implementado, un paso `refactor` mejora el código sin cambiar
   su comportamiento.**
   - Es una llamada aparte, con contexto limpio: una copia nueva de HEAD, como cualquier intento.
   - Solo hay refactor después de un escenario que implementó el agente. Un colateral, un registro o
     un re-registro no cambian código, así que no tienen nada que mejorar.
   - Si el escenario arrastró colaterales en su commit, hay un único refactor, después de toda la
     cadena. Un colateral que aparezca al verificar el refactor (punto 9) no abre otro.

2. **Se verifica igual que un intento, pero sin escenario objetivo.**
   - Pasan las puertas L0 y todos los controles `attempt`, con su `min_score`. `L0-sello` también:
     el driver y `features/` siguen sellados.
   - Todos los verdes, el escenario recién implementado incluido, tienen que seguir en verde. Los
     pendientes pueden seguir fallando.
   - `VerifyAttempt` gana el rol `refactor` en lugar de duplicar la verificación: su candidato es el
     commit del punto 3 y la aceptación no exige un objetivo (`acceptance_failure` sin escenario).
   - **No baja lo que mide el oráculo** (`refactor_regressions`, dominio). Ningún control JUnit
     puede tener menos casos en verde, ni ningún control con puntuación dejar más sin probar, que en
     la verificación del verde. Lo que deja sin probar se cuenta, no se da en porcentaje: líneas y
     ramas sin cubrir, mutantes probados sin matar (`score_misses`). Enmienda de la 0.7.1: la 0.7.0
     comparaba el porcentaje, y quitar código cubierto lo baja aunque deje sin probar lo mismo; en
     la segunda pasada de la fase 2 descartó así tres refactors por una décima (F61). Sin esto, un refactor podría borrar los unitarios: en
     `python-uv` la cobertura es `measure` y sin mínimo, y `unit` pasa vacío. La referencia se
     guarda en el estado al confirmar el verde (`refactor_baseline`). Un fallo de esta guarda es
     `L0-regresión`.
   - Un refactor no alimenta `failures` ni `rejected_paths`: un fallo en `L0-rutas` lo descarta y
     nunca para el run pidiendo una persona.

3. **Si pasa, entra como un commit propio. Si no, se descarta y el verde se queda.**
   - El commit es `refactor(<ID>): mejorar el código sin cambiar el comportamiento`, un asunto fijo
     que escribe Lictor, con `Lictor-Run` y `Lictor-Refactor-Of: <sha del verde>`.
   - No lleva `Scenario:`. `SpecHistory` sigue tomando como verde el commit del escenario y no se
     reabre nada.
   - Un refactor no gasta intentos del escenario y nunca lleva a cuarentena.
   - Si la llamada terminó su turno y el árbol es igual a HEAD, no es un fallo: es «nada que
     mejorar» (`unchanged`), sin verificación ni commit. Si la llamada se cortó (`max_turns` o un
     timeout) y no dejó cambios, es un refactor descartado.

4. **Qué puede tocar: `paths.writable`**, es decir, `src/` y `tests/unit/` en `python-uv`.
   Reorganizar `src` en módulos cambia la interfaz interna, y los unitarios del agente tienen que
   poder seguirla. Que no los borre lo impide la guarda del punto 2; el comportamiento lo sigue
   juzgando la aceptación. El driver y `features/` quedan fuera, sellados.

5. **Un intento, sin reintento.** Si falla, se descarta: el verde ya está a salvo y el siguiente
   refactor vuelve a mirar el mismo código. Si la pasada de la fase 2 muestra muchos descartes, se
   sube a dos sin otra ADR.

6. **Qué se le dice al agente.** Su prompt (`prompts/refactor.md`) recibe:
   - el escenario que acaba de pasar y los ficheros que cambió su commit;
   - el mandato de no cambiar el comportamiento y de no tocar los tests de aceptación;
   - las rutas que puede tocar, las prohibidas y los verdes que deben seguir en verde;
   - las medidas de `agent_run` con su mínimo, como el implementador (F55);
   - los objetivos de calidad del perfil, `refactor_hints`: funciones cortas, complejidad baja, sin
     duplicación, un módulo por responsabilidad. Viven solo en el perfil, como `driver_hints`:
     entran en `Defences` y en `config_fingerprint`, y `lictor.json` que los declare se rechaza.
     `refactor.md` no nombra herramientas.

   No hay un control de complejidad. Primero se mide si el prompt basta; si no, el siguiente paso
   es un control con puntuación y `min_score`, porque solo así `agent_measures` se lo dice al
   agente.
   Enmienda de la 0.13.0 (ADR-0013, F60): el prompt no bastó, y el control no es de puntuación ni
   de `min_score`, porque la complejidad es un máximo por función. Es un control `complexity` que
   mide sin bloquear, nombra al refactor las funciones que su verde dejó por encima del límite y le
   impide dejar más (`L0-regresión`).

7. **Configuración: `"refactor": {"enabled": true}`** en `lictor.json`, activado por defecto.
   `lictor init` no lo escribe: el valor por defecto sale del modelo. Entra en
   `config_fingerprint`, así que cambiarlo impide reanudar.

8. **Señales del agente.** Las decide `classify_agent`, como en un intento.
   - Un rate limit o un backend no disponible pausan, con `resume_to` en `refactor`.
   - Un `error` por debajo del límite (`keeps_attempt`) repite la llamada sin gastar el intento,
     como `build_driver`; el segundo seguido es `unavailable` y pausa. En un intento, en cambio, un
     `error` así verifica el árbol que dejó: el refactor no lo hace porque su intento es único.
   - `max_turns` o un timeout con respuesta del modelo verifican su árbol: decide si pasa.
   - `spec_conflict` no significa nada aquí: el árbol se verifica igual.
   - Un `state.tampered`, o una copia que no se puede leer (señal `rejected`), descarta el
     refactor sin verificar.

9. **Un pendiente que pasa tras un refactor es un verde colateral**, encadenado como en
   `VerifyAttempt`: decide el oráculo sellado, no el tipo de commit. Como es comportamiento nuevo
   dentro de un commit `refactor`, se cuenta aparte en `scenario.refactored`, en `report.md` y en la
   medición.

10. **Grafo, estado y reanudación.**
    - El camino nuevo es `commit → refactor → verify_refactor → commit_refactor → pick_next`.
      `route_commit` decide si se refactoriza y `route_refactor`, `route_verify_refactor` y
      `route_commit_refactor` lo demás: funciones puras del dominio. `route_pause` añade
      `refactor` y `commit_refactor` a sus destinos.
    - `refactor` y `verify_refactor` ejecutan código que Lictor no escribió: llevan `untrusted`,
      `IntegritySnapshot` y el lock del checkpoint. `commit_refactor` avanza con `advance_head`
      (un solo `merge --ff-only`); si la rama está bloqueada, pausa como `commit`.
    - **Estado:** el refactor reutiliza `attempt_tree` y `last_verify`, y añade `refactor_of` (el sha
      del verde) y `refactor_baseline`; los errores seguidos del backend siguen en
      `agent_failures`. Al
      reutilizar `last_verify`, la reanudación acepta el candidato del refactor como el de un
      intento, y `commit_refactor` repetido tras un crash compara HEAD con el candidato.
    - `commit_refactor` es un caso de uso propio (`CommitRefactor`): `CommitGreen` emitiría
      `scenario.green` del escenario.
    - **Matriz de kills.** Los puntos nuevos caben en clases que ya existen:

      | Punto | Clase |
      |:--|:--|
      | `refactor:antes`, `verify_refactor:antes`, `commit_refactor:antes` | repetir desde el checkpoint |
      | `refactor:durante`, `refactor:despues` | llamada al agente |
      | `verify_refactor:durante` | verificación a medias |
      | `verify_refactor:despues` | candidato sin registrar |
      | `commit_refactor:durante`, `commit_refactor:despues` | rama movida sin registrar |

      Sus «durante» se instalan aparte (la verificación y el avance de rama del refactor), y sus
      celdas comprueban también que hay exactamente un commit `refactor:`.

11. **Eventos, evidencia y lo que se muestra.**
    - `agent.started` y `agent.finished` con el rol `refactor`; `verify.finished` con
      `role: "refactor"`; uno nuevo, `lictor.scenario.refactored.v1`, con `outcome` (`applied`,
      `discarded` con `failed_at`, o `unchanged`), el commit y los colaterales.
    - Evidencia en `runs/<run>/<ID>/`: `NNN-refactor.json`, su `.prompt.md` y
      `NNN-refactor-verify/`, con `NNN` el intento que dio el verde y `-rN` si se repite.
    - `RunProgress` da una línea por refactor; `status` dice «refactorizando»; `report.md` tiene una
      columna de refactor por escenario y el coste del rol aparte.

12. **Lo que añadió la revisión.**

    | Hueco | Cómo se cubre |
    |:--|:--|
    | `report.md` deduplica por tipo, run, escenario, intento y evidencia, sin rol | El rol entra en la clave |
    | `RunProgress` y el informe suman llamadas y coste por dueño | El rol `refactor` va aparte |
    | `status` no conoce los nodos nuevos | Se añaden |
    | `false_greens` solo mira los commits con `Scenario:` | Comprueba también el árbol final |
    | Activado por defecto, cada caso e2e paga una llamada y una verificación más | `make_project` lo apaga salvo en los casos de refactor y en `@smoke` |

## Consecuencias
- **Más coste y más tiempo por escenario implementado:** una llamada y una verificación más. La
  fase 2 lo mide.
- **El historial tiene un commit `refactor:` detrás de cada verde implementado que mejoró algo.**
  `git log --grep Scenario:` sigue dando los verdes.
- **Un refactor descartado no le cuesta nada al escenario,** solo la llamada.
- **Nada protege de un refactor que empeore el código** y pase los controles. Para eso sería el
  control con puntuación del punto 6. Desde la ADR-0013, la complejidad por encima del límite sí:
  un refactor no puede dejar más que su verde.

## Cómo se comprueba
Se repite la pasada de la calculadora con las mismas entradas y se compara con la referencia de la
0.6.1, para que la diferencia sea solo del refactor. Metas: CC máxima ≤ 10 y ninguna función con
CC > 10, ninguna de más de 30 NLOC, duplicación < 3 %, un módulo por etapa, 0 falsos verdes y
cobertura ≥ 80 %.

## Enmienda F71 y F72 (2026-11-22): las guardas en código adoptado

En la primera adopción de un proyecto real (`pyverifactu`, fase 4a), 5 de 16 refactors se
descartaron sin empeorar nada: 4 en `L0-regresión` por 1 o 2 líneas o ramas sin cubrir más que el
verde (F71) y 1 en `L0-supresiones` por juntar tres `# noqa` en uno (F72). Los 4 de F71 midieron la
cobertura solo después de editar, sin un número del verde con que comparar (el prompt lo daba para
los clones y no para la cobertura), y los 4 reorganizaban código que el verde no cubría: partirlo o
moverlo añade sentencias sin cubrir. La orden que tenía el agente, además, no mostraba las ramas sin
cubrir. Revisado por Fable, que comprobó las medidas contra los informes de cada descarte.

**F71.** La guarda no cambia: un refactor sigue sin poder dejar ni una línea ni una rama más sin
cubrir que su verde (F61). Cambia lo que se le dice:
- el prompt da, por cada control con puntuación, lo que el verde dejaba sin probar («El verde dejaba
  712 líneas y 327 ramas sin cubrir»), de `refactor_baseline`, y qué hacer si sube: es código que el
  verde no cubría y que se ha partido o movido; cubrirlo con un test unitario o no partirlo;
- `python-uv` mide con un módulo propio, `lictor_coverage.py`: ejecuta pytest con branch coverage,
  cuenta como `score_misses` y, con el informe del verde junto a él (`coverage-del-verde.json`, que
  Lictor copia de la evidencia de la verificación del verde), dice en qué funciones sube y baja lo
  que queda sin cubrir, y termina con las dos cuentas y las del verde. El estado guarda la carpeta
  de esa verificación (`refactor_baseline_step`).

**F72.** Para el implementador y el refactor, `L0-supresiones` exige que las supresiones de las
líneas añadidas quepan en las de las quitadas, en todo el cambio (`suppressions_not_moved`, con
`Vcs.removed_lines`). Cada supresión se cuenta por su texto exacto, desde donde coincide el literal
o el patrón hasta el fin de línea, con los espacios normalizados: mover una función con su `noqa` a
otro módulo, renombrar un fichero, reindentar o juntar varias iguales pasa; añadir una, cambiar su
código o ampliarla, no. El driver fresco sigue con las líneas añadidas (F12): solo añade. Límites
conocidos, con un agente que no es adversario: quitar una supresión y poner la misma sobre otro
código suma cero; mover `# pragma: no cover` a un `def` excluye el bloque y baja lo que queda sin
cubrir; un patrón al principio de una llamada partida en varias líneas solo cuenta esa línea.

## Enmienda F84 (2026-11-26): el refactor mejora lo que cambió su escenario

En la 4a de `pyverifactu` con la 0.20.0, 9 de los 21 refactors aplicados cambiaron ficheros de
código que ya existían y que su escenario no había tocado. Ninguno cambió el comportamiento, pero
entre todos sumaron unas 1 000 líneas al diff de la PR, y dos de ellos (CLI-001 y COR-001)
reescribieron el envío antiguo de `aeat_soap.py`, que los `hints` del proyecto mandaban no tocar; hubo
que revertirlos a mano. Al cruzar cada refactor con su orden, 8 de los 9 tocaron un fichero que la
orden les pedía arreglar: la complejidad y los clones que se nombraban eran los de todo `src`, y lo
que Lictor manda va por encima de los `hints`. En CLI-001 y COR-001, la lista de complejidad eran
justo las cuatro funciones del envío antiguo. Revisado por Fable, que rehízo el cruce y confirmó
los datos.

| | Por fichero | Por líneas (lo que se hace) |
|:--|--:|--:|
| Refactors con alguna función nombrada, de los 21 | 2 | 0 |
| Refactors con algún clon nombrado | 8 | 2 |

**Se pide lo que cambió el escenario, por funciones; se permite trabajar por ficheros; y una puerta
descarta lo que salga de ahí.** Las guardas de `refactor_regressions` siguen siendo de todo el
proyecto: cambia lo que se pide y dónde, no lo que no se puede empeorar.

- **Lo que se pide.** De la verificación del verde, la orden nombra solo las funciones por encima del
  límite con alguna línea que el verde cambió y los clones con algún sitio en esas líneas; el resto
  lo cuenta en una línea («no son de este refactor»). Las líneas salen de `Vcs.changed_lines`, en la
  numeración del commit verde, que es el árbol que su verificación midió. Un tramo que solo borra
  cuenta para la línea anterior. Una función anidada y la que la contiene se nombran las dos. El
  informe de complejidad lleva `end_line` por función (ADR-0013) y el checkpoint guarda todos los
  clones (ADR-0014), porque el alcance se saca de ellos.
- **Dónde puede trabajar.** El perfil declara dónde está el código (`code_paths`, `python-uv`:
  `src/`), solo en el perfil y en la huella; un `lictor.json` que lo declare, o un `paths.writable`
  que no alcance ninguna de esas rutas, sale con exit 10. Dentro del código, el refactor puede
  cambiar los ficheros que cambió el verde y los que comparten con ellos un clon que la orden nombra
  (quitarlo exige editar los dos lados, y abre ese fichero entero), y crear ficheros nuevos. Fuera
  del código (los tests unitarios) puede seguir al código: EXP-001, legítimo, cambió un test que su
  verde no tocó, y `refactor_regressions` ya descarta el que pasa menos casos. Borrar o mover un
  fichero que ya existía cuenta como cambiarlo (`Vcs.changes` divide los renombrados).
- **`L0-alcance`.** Tras `L0-rutas` y antes de `L0-sello`, solo en el refactor: descarta el que
  cambia un fichero de código fuera de ese alcance, nombrándolo (también en `reverted_files`). El
  verde se queda, como en cualquier descarte. La orden y la puerta llaman a la misma función,
  `green_scope`, que no se guarda en el estado: depende de `refactor_of`, `baseline` y `code_paths`,
  y los objetos de git no cambian, así que una reanudación saca el mismo alcance. `refactor_of` es
  obligatorio en los dos nodos: con un colateral encadenado, HEAD es un commit vacío.
- **La orden** lo dice con una regla propia, que incluye no hacer un cambio que obligue a tocar
  otro fichero de código (quien importa lo que se mueve). Los objetivos de calidad se acotan a lo que
  cambió el escenario, y `refactor_hints` ya no invita a reorganizar `__init__.py`.

No se añade una decisión del proyecto para excluir código (`refactor.exclude`): los dos casos del
envío antiguo venían de que la orden lo nombraba, y por líneas ENR-001, el único refactor dentro de
`aeat_soap.py`, no lo nombra. La puerta es por fichero porque una por función tendría que seguir el
código que se mueve dentro del fichero, y eso no se explica en una línea.

Límites conocidos:
- dentro de un fichero del escenario, la puerta no ve lo que el refactor hace de más;
- «tocado» no es «escrito»: una línea del verde en una función antigua mete toda la función en lo
  que se pide;
- las rutas del informe y las de git se comparan como texto: un informe de un control propio debe
  nombrar los ficheros como git, relativos a la raíz;
- con `format` deshabilitado, la orden de formatear `src` reescribía ficheros ajenos y la puerta
  descartaba el refactor. Lo resuelve la ADR-0018: la orden de formatear es el `agent_fix` de
  `format` y solo se da mientras ese control bloquea en cada intento.

Deuda: es la octava vez que el perfil escribe `src` (el survey, seis controles y
`lictor_project_path`); unificarlo en `code_paths` queda para otra versión.

## Enmienda de la 0.23.0 (2026-11-27): dónde está el código

`code_paths` deja de ser solo del perfil y **se suma**: el perfil dice dónde está el código, y el
proyecto añade rutas en `lictor.json`; si el perfil no declara ninguna (`generic`), el proyecto las
declara. Tras sumar tiene que quedar al menos una, y alguna dentro de `paths.writable`
(`code_paths_problem`, sin cambios). Lo resuelto es «perfil + proyecto», sin duplicados, en ese
orden.

- **Por qué sumar no debilita.** Una ruta más de código solo amplía lo que `L0-alcance` vigila: un
  refactor que cambia un fichero de esa ruta fuera de los de su verde se descarta, y antes pasaba.
  El alcance del verde también crece, pero solo con los ficheros que ese verde ya cambió. Quitar
  una ruta no se puede: el proyecto no tiene cómo restar.
- **Obligatorio aunque el refactor esté apagado.** `refactor.enabled` entra en la huella, y
  apagarlo no debe cambiar lo que hay que declarar para que la configuración cargue.
- **Los tests junto al código (`code_exclude`).** En Go y en Node los tests unitarios viven junto
  al código (`iva/x_test.go`), y la orden dice que pueden seguir al código que se mueve, pero la
  puerta los trataba como código y descartaba el refactor que añadía un caso a uno que ya existía
  (ejecutado por Fable en `wt-x1`). `code_exclude` son globs sobre la ruta entera (`*_test.go`,
  `*.test.js`) que dejan de ser código para la puerta y para el alcance (`CodePaths.holds`, domain
  `refactor_scope.py`). Solo los escribe un proyecto cuyo perfil no declara `code_paths`: sobre
  las rutas de un perfil, excluir debilitaría la puerta, y la carga sale con 10
  (`code_exclude_message`). Es la única excepción de la regla «el proyecto solo añade», y por eso
  es exclusiva, no sumable (ADR-0020).

`code_paths_message`, que rechazaba `code_paths` en `lictor.json`, desaparece.

En la 0.23.1, un `code_exclude` que excluye todos los ficheros de HEAD bajo `code_paths` (`*.go`) es
✗ «Rutas de código» en `doctor` y al empezar un run, con exit 10: la puerta no tendría nada que
mirar. Se juzga sobre los ficheros de HEAD porque ningún patrón fijo distingue `*.go` de
`*_test.go`. Sin código aún bajo esas rutas, `doctor` lo deja «no comprobado», y `L0-alcance`
juzga lo mismo sobre el árbol del verde: descarta el refactor con ese mensaje. Límites: cualquier
fichero no excluido bajo `code_paths` (un `README.md`) lo tapa, y un árbol que de momento solo
tiene tests ahí se rechaza aunque la receta sea la buena.

## Amendment for 0.28.0 (2026-12-03): a refactor that only adds layers is discarded, and one that rewrites older code says so

**Context.** Three refactors of one run each added a helper on top of the one before (a check, a
wrapper of it with five parameters in a new module, a builder of tables in another), and every
function of the cycle went from three direct lines to a call to a helper (S42). Every control
stayed green: adding indirection breaks none, and below the limit complexity didn't count. The
code was clearer after the implementation than after the refactors, and the cost was paid twice:
the calls, and the person who undoes them.

**Decision.**

1. **The total complexity may not rise unless something is removed.** The complexity control's
   report gives every function; their complexity summed is the total, kept with what the green
   measured. A refactor whose total is higher than its green's is discarded at `L0-regresión`
   unless some control measures less repetition (`in_clones`) or less complexity above the limit
   (`excess`) than the green. Each helper adds one to the total, so a layer that removes nothing
   is caught, and an extraction that removes a clone or brings a function under the limit is not.
   Counting public names or modules instead would also discard an extraction that removes a real
   clone.
2. **Function by function nothing is judged.** A refactor may move complexity from one function
   to another; the gate stays global, as points 5 of ADR-0013 and 4 of ADR-0014.
3. The refactor's prompt says the rule with its green's total, and `report.md` names the public
   names and the modules of them each refactor adds, when an api control measures both trees.
   That doesn't block: counting names would discard the extraction of a real clone.
4. **What a refactor rewrote outside its scenario is told, not judged.** The scope gate (F84)
   works by file, so a refactor may rewrite, inside a file its green changed, code reviewed in
   earlier runs (S63) or the lines the driver wrote as the interface (S43). The lines of its
   parent it changed or deleted are blamed there: those its green's commit didn't write go to
   `scenario.refactored` (`rewritten`), told apart by whether the driver's commit wrote them, and
   `report.md` names them under the refactor. Discarding by function would refuse the extraction
   of a clone between the new code and the old, which is what the refactor is asked for; a
   person reviews the lines named.

**Consequences.** A checkpoint of 0.27.0 kept no total, and a green measured by it compares none
(a run doesn't resume across versions anyway); a journal of 0.27.0 has no `rewritten`, and the
report reads it as nothing rewritten. A refactor that only renames, reorders or deletes
keeps or lowers the total. One that splits a long function below the limit into two adds one and
is discarded unless it removes repetition: the prompt says so, and the profile's hints already ask
for no single-use helper.

## Amendment for 0.31.0 (2026-12-08): no refactor without something to ask, and rewritten lines told by the run's base

**Status.** Accepted (2026-12-09), after Fable review.

**Context.** The source is the review of a real project's passes (its phases 7 to 10), not a finding of
`lictor-fricciones.md` (its S40 is another thing: the refactor chasing a measure in measurement).
Of 72 refactors (14.64 $, 21 % of the cost), 54 had nothing on their green's lines that a measure
named: no function above a complexity limit, no clone with a place there
(`RefactorScope.functions`, `RefactorScope.clones`). 46 of them ended unchanged (6.41 $). Of the 6
that changed something, 3 followed the profile's «ninguna de más de 30 líneas», which no control
measures and which point 1 of the amendment of 0.28.0 discards when the split removes nothing; the
rest rewrote code their scenario didn't write. Point 1 of this ADR calls a refactor after every
implemented green, so it paid for looking for work.

Separately, `rewritten` (point 4 of 0.28.0) flagged every line the green's commit didn't write as
earlier code. Blamed again against each run's start, 7 of the 19 refactors flagged had only
rewritten lines of earlier scenarios of the same run (S88): the alarm rang for code nobody had
integrated yet, and its value fell.

**Decision.**

1. **A refactor is called when its scope names something measured.** `refactor_need` (domain
   `refactor_scope.py`) decides from the scope and the green's measures: `asked` when the scope
   names a function or a clone; `nothing` when every control of the code measured and named none
   there; `no_controls` when no control measures the code; `unmeasured` when one didn't leave its
   findings (it fell, or its report wasn't valid). `nothing` and `no_controls` make no call:
   `scenario.refactored` says `skipped`, with `skipped: no_findings | no_measures` and what the
   measures found outside the scope, counted (`outside`). `unmeasured` calls as before: Lictor
   doesn't know there is nothing to do. What counts is exactly what the prompt names and
   `L0-alcance` allows; a finding outside the scope doesn't.
2. **The graph doesn't change.** `RefactorScenario` returns a variant of its own
   (`RefactorSkipped`) before preparing the call, and the node settles `refactor_outcome:
   "skipped"`, which `route_refactor` already sends to `pick_next`. A resume repeats the node and
   decides the same: git objects don't change.
3. **The profiles ask only for what is measured.** «Funciones cortas: ninguna de más de 30
   líneas» leaves `refactor_hints` in `python-uv` and `generic`, and the hints set what is measured
   (complexity, repetition) apart from how to refactor (no single-use helper, names, the public
   interface), which is no goal by itself. Measuring length is left for a later version, with its
   guard designed next to `_removes`.
4. **A profile that measures nothing doesn't refactor.** `generic` declares no control of the
   code, so a project on it never calls the refactor unless it declares one; `refactor.enabled`
   still turns it off everywhere. A project's own refactor rules (`hints`, `conventions`) reach an
   agent only when a measure found something on the green's lines.
5. **Rewritten lines are told by the run's base** (amends point 4 of 0.28.0). The base is the
   state's `api_base`: where HEAD left `api.base`, or the commit the run started from. `rewritten`
   takes a `Provenance` and goes in this order: a line of the green's commit is dropped; one of a
   driver's commit is the driver's, on its side of the base (`driver` or `prior_driver`); one of a
   commit since the base (`Vcs.commits_since`, `git rev-list base..parent`) is the work's
   (`work`); the rest is `prior`. Only `prior` and `prior_driver` warn in the progress; the report
   names their spans, and the driver's of this work too (interface, S43). `work` is counted in the
   report and kept whole in the journal. With `api.base` the text says «integrado en `<ref>`»;
   without it, «anterior a este run», since nothing says the person integrated what came before.
   A commit merged in from `api.base` is an ancestor of the base and counts as before it.

**Consequences.** On that project's data, skipping saves 9.18 $ (63 % of the refactor, 13 % of the
run) and 54 calls, and loses 6 applied refactors, 3 of them the 30-line rule. A rule only a person
can judge reaches the refactor only next to a measured finding. The light repro project measures
complexity and duplication, so a case about the refactor plants a function above the limit on each
green's lines (`planted_impl` in the harness). `rewritten` changes its record (`base`, `ref`,
`prior`, `prior_driver`, `driver`, `work`); no run resumes across versions. `doctor` doesn't yet
say that a profile without controls of the code never refactors.

**Note for 0.32.0.** `rewritten` is no longer the refactor's alone: `CommitGreen` asks it for each
implemented green, against the same base and without the generated files, and names the owner of
each prior line by its `Scenario:` trailer. The refactor's record and its warning don't change; see
«An implementation says what it rewrote that was there before the run» in
`docs/internals/controls.md`.


## Amendment for 0.36.0 (2026-12-15): the threshold is the goal, the run consolidates its design, and says what stayed open

**Status.** Accepted (2026-12-15), after Fable review (`.audits/qa/0.36.0/p3-revision-fable.md`,
every finding applied) and Jorge's answers to its questions.

**Context.** Track B of `.audits/qa/uso-real/propuesta-refactor-y-orden.md`, layer 1 (no model).
A refactor works when it is given a measured finding (Sponsio 0.30: ~16 of ~18 with one applied, 6
of 54 without), but nothing makes the finding its goal. In aip-runner (0.35, 84 greens, 24 refactors
applied) the run ended green and `lictor check` refused it twice: `_Reader.feed` at 11 after a
refactor applied to LOO-001 (§12.1), and three functions at 11 and a clone of 63 tokens after
FOR-001, whose refactor was applied and lowered neither (§17.1, `ac3d6c7` + `49b89de`, fixed by
hand in `59a79d5`). `refactor_regressions` only discards what rises, ADR-0013 point 7 asks to
«lower at least one», `measure` never changes an exit code, and the run's last line says nothing.
Two defects no control saw, both born in an implementer's `feat` commit: GAT-001 left
`src/aipr/adapters.py` holding only «Superseded by the aipr.adapters package (this file is shadowed
by it and can be deleted)» beside the new package (§6.1, `e6759f0`, removed by hand in `85a9304`),
and NSR-008 left `tests/unit/test_tmp_probe.py` (§22.4, `5ea1a3b`, renamed by hand in `17b95cf`).

**Why the shadowed file stayed.** `e6759f0` creates `adapters.py` in the green itself, so nothing in
the gate stood in the way: it is under `paths.writable`, no `forbidden_paths` names it, and as a
green's file it is in `RefactorScope.allowed`, so `L0-alcance` allows changing or deleting it. The
agent had no way to delete: `ClaudeCLI` gives Read, Edit, Write, Glob and Grep, Bash only for the
`agent_tools` prefixes and never `Bash(git:*)`, and `python-uv`'s prefixes are `uv run
pytest|ruff|mypy` and the three measure modules. Edit and Write can't delete, so with Lictor's
rules and `python-uv`'s no agent can delete or rename a file (in `generic` the project writes
`agent_tools`, and may allow one). The implementer wrote the note instead; the probe needed a
rename, the same thing.

**Decision.**

1. **The threshold is the goal; what the refactor doesn't reach is an open finding, not a
   discard.**
   - *Findings of a change.* `refactor_scope` (domain `refactor_scope.py`) already names what the
     measures found on the lines a change wrote (`Vcs.changed_lines(a, b)`, numbering of `b`). It
     grows to the five kinds of finding: `complexity` (a function above a limit), `duplication` (a
     clone family with a place there), `empty` and `shadowed` (point 2, a module of the change's
     files, or shadowed by a package with a file there) and `scratch` (a file the change added
     with a scratch name). The refactor's prompt, its open list, the consolidation (point 3) and
     the run's last line call it, each with its own `a..b`.
   - *Goal.* The prompt lists each finding with a short id (`C1`, `D1`, `M1`, `N1`) and replaces
     ADR-0013 point 7's «baja al menos una … no hace falta arreglarlas todas» (also in
     `domain/complexity.py`) with: every finding listed is the goal; a function ends at or below
     the limit, a clone disappears, a dead module is deleted, a scratch-named file is renamed to
     say what it holds (a test file is renamed or merged, never just deleted: that passes fewer
     cases and discards the refactor). One that can't be closed without changing behaviour,
     leaving the scope or raising a guard is left, and may be said on a last line
     `LICTOR: OPEN {"C1": "<motivo>", …}`. With F84 the list holds only the green's own findings,
     so asking for all of them no longer forces touching adopted code, which was the reason for
     «at least one».
   - *`LICTOR: OPEN`*, read as `LICTOR: SPEC_CONFLICT` is, under four conditions: (i) **nothing
     reads it but the person**: no route, outcome, gate or count reads `declared`, and the same
     call with and without the line leaves the same state but for the reasons' text (a test);
     (ii) the adapter reads it from the final text into a field of `AgentResult`
     (`AgentResult.declared_open`, `FakeExecutor` too) and the domain judges it against the ids
     listed (`declared_open.py`), sharing the reader of «mark + JSON object on a line» with
     `declared_conflict.py`; (iii) no later prompt carries a reason, the consolidation's
     included, so one agent's text never leads the next to give up; (iv) each reason is one
     line, cut at `REASON_CHARS`, and an unknown id is dropped alone.
   - *Open finding* (`OpenFinding`): `kind`, `control` (`null` for `scratch`), `path`, `line` and
     `end_line` (when the kind has them), `subject` (function name; the places of a clone; the
     module), `amount` (value and limit; tokens) and `reason` (the refactor's declaration, or
     `null`). After the refactor, the open list is `refactor_scope` over `parent(green)..result`
     with the result's measures: the candidate and its verification when applied, the green and
     its verification otherwise; a skipped refactor has none. Measuring the result, not matching
     asked findings by identity, means a function moved or renamed still counts. A declared reason
     attaches to the open finding of the same key: path and function name, plus its line when the
     name repeats in the file; the sorted files of a clone's places; the path. A key that moved
     loses its reason, which only changes what is told.
   - *Recorded* in `scenario.refactored` (`open`, a list, and `declared`), not in the state; and
     in `report.md` under each refactor, with the reason.
   - *Guards.* `refactor_regressions` is unchanged: a refactor that lowers without reaching is
     kept, one that raises `excess`, `peak`, `duplicated` or the total is discarded. It adds one
     count, `modules` (point 2), which may not rise: it is a fact. Scratch names are a heuristic
     with known false positives (`probe` in a monitoring project, `debug.py`), so they guard
     nothing: they are only listed as open.
   - *`refactor_need`.* `asked` when the scope names any finding of the five kinds; `nothing`
     needs every code control (now with `structure`) to have left its findings; scratch names come
     from git and are always measured, so `no_controls` is «no code control and no scratch name».
   - Alternatives: discard a refactor that doesn't reach the limit (an improvement from 14 to 12
     would be lost, ADR-0013's table); keep «at least one» (§17.1: applied, lowered nothing);
     match asked to remaining findings by name (a move hides it).
   - Tests: the scope's table for the new kinds (moved, renamed, nested, outside the spans);
     `declared_open` shapes (unknown id, long reason, two lines, no object); key matching; the
     invariant (i); the record of `open` and `declared`; the prompt; ADR-0013's table still holds.

2. **Two new signals, and a way to delete.**
   - *(a) Modules with no code, or shadowed* (`python-uv@0.5`). A profile module,
     `python_uv/lictor_structure.py` (stdlib `ast`, Python 3.9, in `verification.files`, imports
     and runs nothing of the project, reads no configuration), run as control `structure` (L1,
     `measure`, `report: "structure"`, over `{source}`, with an `agent_run` and its `agent_tools`
     rule). It reports `empty`: a `.py` whose body, after its docstring, has nothing but `pass` or
     `...`, except `__init__.py` and `conftest.py` (an empty `conftest.py` acts on pytest by being
     there; an empty `__main__.py` is a finding), a list that lives in the module; and `shadowed`:
     `x.py` beside `x/__init__.py` (the package wins the import; a directory without
     `__init__.py` loses to the module, and is not reported). `StructureReport`,
     `StructureReader`, `structure_verdict` (fails naming them), `CODE_REPORTS` gains it,
     `Measure.findings` gains `Structure`, `MissKind` gains `modules`. A shadowed module in scope
     joins `allowed` for **deletion only** (`RefactorScope.deletable`): editing it is still
     outside. `lictor_api` measures the package, which is what imports reach, so deleting the
     module breaks no public name (a test holds it).
   - *(b) Scratch names*, every profile. Domain `scratch_paths` with `SCRATCH_TOKENS` = `tmp`,
     `probe`, `scratch`, `debug`: a path added by the change anywhere under `paths.writable` (the
     probe was in `tests/unit/`) whose stem, split at `_`, `-`, `.` and camel-case boundaries, has
     one of them as a token (`test_tmp_probe.py` yes, `tmpfile.py` no). What a change added is a
     new port method, `Vcs.added_paths(a, b)` (`Vcs.changes` compares a tree with HEAD, not a
     range). No profile module: newness is a git fact, and `generic` gets it too.
   - *(c) Deleting.* The implementer and the refactor (and the consolidation) get a command of
     Lictor's, not of the profile: `lictor_remove.py` (package data of Lictor, Python 3.12) in a
     directory of Lictor's own copied to every such call (`lictor_tools_dir`, apart from the
     profile's `{lictor_files}`, so the profile's rules still drop when its files aren't there and
     this one never does). The application composes the rule with the directory's real path,
     `Bash(<python> -I -B <directory>/lictor_remove.py:*)` with Lictor's interpreter, into the
     call's rules (`call_tools`), from which the prompt's «Bash solo admite» is written too; the
     adapter only passes the call's copy (`task.cwd`) as `LICTOR_REMOVE_ROOT`, and the script
     refuses to run without it, or with a root that isn't an absolute directory, resolving every
     path against that root: no `..`, nothing
     absolute outside, no directory, no link out, all or nothing; it prints what it removed. A
     rule is a prefix, so the agent can't put another variable before it. The copy has no `.git`
     nor `.lictor` (`agent_workspace`); refusing them is defence, not need. A move is Write plus
     remove. The prompts say «borra con `<orden> <ruta>`» next to Edit and Write. **The gate
     doesn't change:** a deletion is a `TreeChange` judged by `L0-rutas`, `L0-sello`,
     `L0-alcance`, `forbidden_paths`, `when_exists` and `refactor_regressions`, and anything a
     deletion breaks could already be broken by emptying the file with Write. The driver doesn't
     get it, and its retry starts from its attempt, so a stray file there persists: a known limit,
     without evidence yet.
   - Alternatives: `Bash(rm:*)` (a prefix can't bound the path); a `LICTOR: REMOVE` line applied
     after the call (the agent's checks run on a tree that isn't the one verified); `uv run
     python` from the profile (`python-uv` only); names inside `lictor_structure.py` (newness isn't
     in a tree, and `generic` would lack them).
   - Tests: `test_lictor_structure.py` (table, Python 3.9 grammar and import), reader, verdict;
     `scratch_paths` table; `lictor_remove.py` (inside, `..`, absolute, link out, directory, no
     variable, all or nothing); the rule in the implementer's and refactor's tools; `FakeExecutor`
     deletes; `L0-alcance` lets a refactor delete a shadowed module its green didn't touch, refuses
     editing it, and still refuses an unrelated old file.

3. **Consolidation at the end of the run, bounded.**
   - *Why it doesn't contradict «refactorizar al final del run no sirve».* It doesn't replace
     the refactor after each green, which keeps the debt from growing; it receives only measured
     findings on the run's lines, in their files, and goes through the same oracle as a refactor.
     It also covers a green with many collaterals (aip §17.2): their code is on the run's lines.
   - *Place.* When `pick_next` has nothing left: `consolidate → verify_consolidation →
     commit_consolidation → consolidate …`, then the existing choice of `assert_scenarios` or
     `report` (`route_after_scenarios`, moved to the domain from the closure). Before the
     assertion: the probe and the person's assertion vouch for one HEAD, and the pause stays the
     run's last stop. It runs with `refactor.enabled` and `refactor.consolidation.attempts > 0`
     (default 2) and when the run's findings are not empty; `nothing`, `no_controls` and
     `unmeasured` make no call.
   - *One baseline.* `refactor_baseline` and `refactor_baseline_step` go; one field,
     `head_measures` (`{tree, measures, step}`), is what HEAD measured. The three verification
     nodes leave their measures and their directory in `last_verify` when they pass; the three
     commit nodes promote them to `head_measures` in the same update, so a kill «rama movida sin
     registrar» repeats the commit and writes the same. The refactor, the consolidation and the end
     of the run read it when its tree is HEAD's (the empty commits of collaterals, registrations
     and assertions keep it); otherwise there is nothing measured.
   - *Scope.* The run's findings are `refactor_scope` over `api_base..HEAD` with `head_measures`.
     `allowed` = the code files holding one, plus the other places of their clones; shadowed
     modules for deletion only; new files allowed. Each kind closes there (split a function,
     take a clone to a new file, delete, rename), and what the prompt names is what the gate
     allows. `rewritten` runs with no `own` commit: lines of commits since the base are `work`,
     the rest `prior` or `prior_driver`, which warn as in a refactor.
   - *Goal, exactly.* No function above a limit with a line in the run's spans; no **clone of the
     run**: a family of HEAD's duplication report with at least one place on a span of
     `changed_lines(api_base, HEAD)`, which includes a copy the run made of earlier code (one place
     old, one new) and an earlier clone whose lines the run edited, and excludes untouched clones
     of the base. Not by diffing the base's report: families have no identity across trees, and an
     adopted project (Lictor's own `src` has 13) would never converge. No module finding and no
     added scratch-named file. With `api.base`, `api_base..HEAD` holds earlier runs not yet
     integrated and commits by hand: the texts say «del trabajo desde `<ref>`», as `rewritten`
     does. What is found outside is counted in one line, never asked.
   - *Attempts.* An attempt is one agent call that ends verified or settled
     (`settled_without_verifying`); a backend error that `keeps_attempt` repeats the call without
     counting, a rate limit pauses with `resume_to: consolidate`. Applied: committed, findings
     drawn again from the new `head_measures`; stop when none is left, attempts are spent, or the
     applied attempt closed none (applied is not improved: §17.1). Discarded: the next attempt
     starts from HEAD with the previous `failed_at` and its reason, bounded as an implementer's
     retry. Unchanged: stop.
   - *What stays.* One commit per applied attempt, `refactor: consolidar el diseño del trabajo`,
     with `Lictor-Run` and `Lictor-Consolidation: <n>`, no `Scenario:` and no
     `Lictor-Refactor-Of`, made by a use case of its own, `ConsolidateRun`, and its commit
     `CommitConsolidation`, sharing `AgentTurns` and the prompt's blocks (as `CommitRefactor` was
     kept apart from `CommitGreen`); `commit_green.py`'s owners accept such a commit.
   - *Verified as a refactor, by the same role.* `VerifyAttempt` keeps `role="refactor"` (its
     gates compare the role in five places, and a third role forgotten in one would drop a gate
     silently). The request carries `RefactorTarget`, the value with what differs: the range of
     the scope (`parent(green)..green` or `api_base..HEAD`), the candidate's subject and trailers,
     and the evidence directory. Every L0 gate, every `attempt` control, every green accepted,
     `refactor_regressions` against `head_measures`; a scenario it turns green is a collateral
     with origin `consolidation`. A table runs each gate with both targets and wants the same
     verdict.
   - *Role, model, turns.* The agent role stays `refactor` (its model, effort and
     `backend.max_turns.refactor`); events carry `phase: "consolidation"`, evidence goes to
     `runs/<run>/consolidation/`.
   - *Cost.* `budget_exceeded` before each attempt; past it consolidation stops (`stopped:
     budget`) and the run ends normally, never with exit 60: the budget bounds an invocation, and
     this step proves nothing a green needs. The last line says «consolidación detenida por
     presupuesto».
   - *Told.* `lictor.run.consolidated.v1` per attempt (attempt, outcome, `failed_at`, commit, asked,
     open, declared, rewritten, collaterals). `run.finished` gains `design_open`: the run's findings
     on HEAD at the end, from `head_measures`, whether consolidation ran, was off, skipped or
     stopped; `null` when nothing measured HEAD (a run with no verified commit of its own, an early
     exit, a commit by hand at a pause), and then the last line says «Diseño: sin medir en este
     run» instead of nothing; with no control of the code and no scratch name (`refactor_need`'s
     `no_controls`), `null` too, and «Diseño: ningún control mide el código» (`run.finished` keeps
     which in `design_gap`). With findings it adds «Diseño del trabajo: sigue abierto en 1 función
     por encima de 10 y 1 clon (en report.md, con el motivo de cada uno si el refactor lo dio)». `_finish` is the only exit, so the rule goes
     there. `report.md` gains «Diseño» (open findings with reasons) and «Consolidación»
     (attempts, cost); `status` says «consolidando».
   - *Graph, state, resume.* Three nodes (16 → 19), the first two `untrusted`; routing in
     `domain/routing.py`: `route_after_scenarios`, `route_consolidate`,
     `route_verify_consolidation`, `route_commit_consolidation`; `route_pause` gains `consolidate`
     and `commit_consolidation`. State adds `consolidation_attempt`, `consolidation_outcome` and
     `consolidation_failure`, and reuses `attempt_tree` and `last_verify`. Kill points mirror the
     refactor's rows. `refactor.consolidation` is in `config_fingerprint`, as `refactor.enabled`;
     `make_project` turns it off except in the cases that test it. Known limit: a new run with
     nothing to implement has no measures, so it can't consolidate an earlier run.
   - Alternatives: after `commit_assertions` (the person's assertion would vouch for code about to
     change); a full verification of HEAD as baseline (the last commit already measured it); until
     convergence (unbounded cost); one squashed commit (a discard would lose earlier improvements);
     every code file of the run as scope (the risky end-of-run refactor this ADR refuses).
   - Tests: the routing functions; the scope and the clone-of-the-run table; attempts (applied
     then none left, applied closing nothing, discarded then applied, unchanged, budget, backend
     error); `design_open` with consolidation off and `null`; the kill rows; the report.

4. **The run never blocks a green for design.** Open findings change no exit code, quarantine
   nothing and pause nothing; a green is the oracle's, as before. Blocking is the person's: a
   design control in `mode: block` already refuses a green that leaves a function above the
   limit, so consolidation finds none of that kind on the run's lines. The run says what stayed
   open (point 3). Test: a run that ends with open findings exits 0 and its last line names them.

5. **`generic` with signal, as a recipe.** lizard 1.25.0 matches Lictor's definition on everything
   measured in Python; elsewhere its definition is lizard's own. It must be on the verification
   environment's `PATH` (the empty home rules out `uvx` caching), and `generic` declares no
   `code_paths`, so the control names the project's code anyway: a recipe in `generic.skill.md`,
   not the profile. Lictor reads lizard's CSV as a second format of the complexity kind
   (`report: "lizard"`): everything that compared with `"complexity"` (`limit`, `CODE_REPORTS`,
   the verdict, the schema) asks for the kind (`complexity_reports`). The reader parses the CSV
   as CSV, by position (no header; `long_name` holds quoted commas), strips a leading `./` (git
   names `pkg/b.py`), and takes a method's name unqualified (the key adds the line, point 1). The
   recipe: `{"id": "complexity", "level": "L1", "run": "lizard --csv -o {out} <código>",
   "report": "lizard", "mode": "measure", "limit": 10, "agent_run": "lizard -C 10 <código>"}`
   (bare `lizard` exits 1 above 15), `Bash(lizard:*)`, and a banned pattern `#\s*lizard\s+forgive`
   (lizard drops a forgiven function from its report). A test in the toolchain layer pins lizard
   1.25.0's format, and the recipe as written loads and gives `asked`. Alternative: Lictor depends
   on lizard and runs it with its own interpreter (breaks «verification starts from an empty
   environment», and adds a runtime dependency for a control the project writes anyway).

**`docs/internals/refactor.md`.** «A refactor follows each implemented green…» (`refactor_need`
with the new kinds; `open`, `declared`; `head_measures`); «The refactor sees complexity…» (the goal
replaces «at least one»); «The refactor stays in what its scenario changed» (the new kinds,
deletable modules, deleting with `lictor_remove.py`); new points «The refactor sees dead modules and
scratch names» and «The run consolidates its design, and says what stayed open».
`agent-and-lifecycle.md` (the agent's tools), `controls.md` (`structure`, `lizard`), the `generic`
skill and `AGENTS.md` (index line, 19 nodes).

**Delivery.** Three PRs against `master`: (a) points 1, 2 and 4 with `design_open` in the last line
and the report, which already closes §12.1's and §17.1's «nobody said»; (b) the consolidation; (c)
lizard, independent.

**Consequences.** A run with findings on its lines costs up to two more calls and verifications at
the end, bounded by the budget. `refactor.consolidation` and the `structure` control change the
fingerprint and the profile (CHANGELOG). Every implementer and refactor can delete files, under the
same gates. Known limits: findings are by lines, so «touched» is not «written» (F84's limit, now
also the run's); a declared reason follows a key, not the code; scratch names are a heuristic, left
open with a reason when wrong; lizard's definition differs from Lictor's outside Python.

## Amendment for 0.37.0 (2026-12-15): the project's instructions take `conventions`' place

Made by [ADR-0028](ADR-0028-agent-works-with-persons-harness.md), point 9. It amends point 4 of
the amendment for 0.31.0: the project's own refactor rules that reach a refactor, only next to a
measured finding, are `hints` and the instructions the agent's harness loads from HEAD, no longer
`conventions`, which is retired. Their order is kept: a refactor's and a consolidation's quality
goals stay below the project's instructions, so a refactor doesn't break a project's rule to
lower a measure.
