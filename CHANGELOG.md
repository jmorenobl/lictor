# Registro de cambios

Todos los cambios relevantes de Lictor se anotan aquí. El formato sigue
[Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y el proyecto usa
[versionado semántico](https://semver.org/lang/es/). Los códigos de salida son API pública: un cambio
en su significado se anota en «Cambiado».

## [Sin publicar]

## [0.39.0] - 2026-12-24

Los cimientos de un proyecto: un verde promete la interfaz que nombra su escenario, el arranque
comprueba lo que un run necesita antes de gastar nada, y una skill nueva lo prepara con la persona.

### Al actualizar desde la 0.38.3

- **Un run a medias de la 0.38.3 no se reanuda:** el perfil cambia de versión y, con él, la huella de
  la configuración. Termínalo o retíralo antes de actualizar.
- **`python-uv@0.5` ya no existe:** escribe `python-uv@0.6` en `lictor.json`. El perfil nuevo observa
  por qué punto de entrada entra cada test, y si abre conexiones o lanza procesos desde sus pasos.
- **`lictor.json` solo lo cambia una persona, en todos los perfiles.** Un intento que lo toca se
  rechaza en `L0-rutas`, y nombrarlo en `paths.writable` o `paths.driver` sale con 10: quítalo de ahí.
- **Un test que abre conexiones o lanza procesos desde sus pasos, y no llama al código, ya no se
  rechaza: se te pregunta.** Si el proyecto permite `--yes` (`assertion.unattended`), se puede afirmar
  sin que nadie lo mire, también un test vacío que abre una conexión y no tiene valores que Lictor
  pueda cambiar. Si sigue pasando con otros valores de su escenario, solo se afirma en un terminal.
- `lictor skill` e `init` escriben además `.claude/skills/lictor-bootstrap/SKILL.md`. Un proyecto ya
  preparado no la necesita; si la quieres, ejecuta `lictor skill` y confirma la carpeta. Ningún
  agente de un run la carga.
- Sin `entry_points`, `base` ni un servicio `external` en `lictor.json`, el arranque y el rojo no
  ejecutan nada más que antes: lo único que cambia es lo de los puntos anteriores.

### Añadido

- **Puntos de entrada** (`entry_points`, ADR-0029): por dónde se usa el proyecto (una CLI, una ruta
  HTTP), con la llamada por la que entra un test (`enters`) y las palabras que lo nombran en un paso
  (`named_by`). Un test nuevo cuyo paso nombra un punto y no entra por él se rechaza, con el paso, la
  línea y la llamada que falta. Lo que el rojo no alcanza se observa al final del run, y solo informa.
  Un punto de fuera del proceso (`needs`) no se puede observar: el sello y el informe lo dicen. Solo
  `python-uv` lo comprueba: con `generic` los puntos se declaran y llegan al driver, pero nada rechaza
  un test que entra por debajo, y `doctor` lo avisa.
- **El arranque prueba los cimientos** (ADR-0030): `doctor` y cada run nuevo comprueban que algún
  test de HEAD entra por cada punto en proceso, y que la base de pruebas (`base`) falla sin cada
  servicio que usa; si no, paran con 10. Lo observado se recuerda por commit; `lictor doctor --fresh`
  lo repite. Quitar cada servicio cuesta una ejecución de la base en cada arranque.
- **Un servicio que no arranca Lictor** (`"external": true` en `services`, ADR-0031): lo sondea con
  `ready` antes y después de cada orden que lo necesita. Si no responde, el run se pausa con 40 sin
  gastar el intento, y al reanudar verifica el mismo árbol; si vuelve a caer con ese mismo árbol, el
  intento lo paga. El informe dice cuántos verdes se verificaron con uno.
- **El reintento del implementador repara su intento** tras un rechazo en `L0-supresiones` o
  `L0-rutas`, en vez de volver a empezar desde HEAD. El terminal y el informe dicen cuál repara a cuál.
- **`LICTOR: DECIDED`:** el driver y el implementador dicen qué decidieron donde la especificación
  calla. Sale en el informe y al acabar el run; no cambia ningún veredicto.
- **«Contexto de partida» en `lictor doctor`:** con cuántos tokens empezó cada llamada del último run,
  cuántos, al menos, no eran del prompt de Lictor, y qué puedes quitar en tu configuración.
- **`lictor doctor --json`** da las comprobaciones en un documento: `exit_code`, `checks` (con
  `problems` como lista de `{"kind", "message"}`) y `start_context`, `null` si no se ha medido.
- **El informe** dice por dónde entra cada escenario, qué verdes no prueban la interfaz que nombran,
  cuáles no movió ninguna constante y qué probó la base. `status --json` añade `entry_points`.
- **La skill `lictor-bootstrap`**, en su primera versión: prepara un proyecto con la persona antes del
  primer run, hasta que `lictor doctor` no tiene ningún ✗. Aún no se ha medido con un proyecto real.
  `lictor skill --show` acepta `--name` y `--part`.

### Cambiado

- El rechazo de un driver dice de una vez todas las causas de cada test.
- El prompt del driver nombra los servicios que necesita la aceptación, también los que arranca
  Lictor, y sus variables.
- «Denegaciones» dice en el informe qué abre una regla `allow` tuya y qué no.

### Corregido

- `lictor run` y `lictor register` cierran su base de datos antes de terminar, en vez de dejarlo para
  más tarde.

### Interno

- Cada noche, cada celda de macOS corre un tercio de los casos de `repro`, que rota entre las tres
  versiones de Python. Antes de publicar una versión los corren todos.

## [0.38.3] - 2026-12-24

Lo que Lictor registra y dice: el informe distingue «ninguno» de «sin medir», los servicios cuentan
todas sus sesiones y `register` dice por qué rechaza. Ningún veredicto cambia.

### Cambiado

- **`lictor report` sin `--branch` desde el checkout** nombra las ejecuciones que hay y sale con 10,
  en vez de escribir un informe vacío.
- **`report.md` ya no dice «Ninguno» donde no midió.** Si el driver no creó stubs, o el run no selló
  ningún driver, «Tests aceptados sin comprobar», «Tests que prueba un solo valor» y «Datos de un
  Dado que no llegan al código» dicen «Sin medir» con su causa, y la segunda nombra los tests
  aceptados solo por su rojo. Solo cuenta lo que midió el intento sellado.
- La última línea del run dice que el diseño «sigue abierto en…», no que «queda por cerrar».

### Añadido

- **`doctor` y el arranque avisan de una variable heredada que falta** (⚠ «Variables heredadas»):
  cada nombre de `verification.inherit` o `verification.prepare_inherit` escrito en `lictor.json`
  que no está en el entorno. Dice el nombre, nunca un valor, y nunca es un error.
- **`lictor register` dice qué vio el impostor** en el test que rechaza (el paso, la línea y el
  modo), con el mismo texto que recibe el agente del driver.
- «Código anterior reescrito por la implementación» cuenta y nombra también los commits sin
  escenario que escribieron esas líneas, y el terminal dice cuántos son.
- «Servicios» dice cuántas paradas de un servicio dejaron procesos vivos para el último SIGKILL, y
  el registro del servicio los nombra. Es una medida: no avisa de nada.

### Corregido

- **La medida de los Dados ya no da avisos falsos.** No llama «sin efecto» a un valor cuyo cambio
  cortó el test antes de las llamadas que hizo su control, ni a los de un test cuyas llamadas
  cambian solas (un correo con una parte al azar). Y un test con una llamada que lleva un objeto
  que la traza no ve por dentro no ejecuta sus cambios, que siempre se descartaban: en un proyecto
  real, 31 de 35 ejecuciones. Los valores sin juzgar salen como «X de Y», con todas sus causas.
- **El diario y el informe cuentan los servicios de cada sesión del run.** Se perdían los de los
  controles sobre el commit del driver, la segunda pasada de los tests de una persona, el rojo de
  un driver ya sellado, el arranque, y la verificación que sustituye el arreglo de Lictor o que
  falla porque cambió su entorno. El terminal avisa también de un servicio que cayó, se paró a la
  fuerza o perdió su guardián en el arranque.
- Los segundos y las medias de «Servicios» y el coste por modelo llevan coma decimal (19,1 s).

### Interno

- La suite nocturna falla si la mediana de las últimas cinco noches buenas de un trabajo pasa de su
  presupuesto, y avisa de los trabajos que aún no tienen cinco. Una celda cancelada sin runner no
  cuenta.

## [0.38.2] - 2026-12-24

Cada orden de una verificación arranca del commit; los impostores del rojo pueden correr a la vez
(`acceptance.parallel`); un proyecto puede permitir en un commit una afirmación sin terminal; y
`doctor` da por decidido lo que `lictor.json` escribe.

### Al actualizar desde la 0.38.1

- **Cada orden de una verificación arranca del commit:** lo que dejó la anterior y el commit no
  tiene se quita antes de la siguiente, y un fichero versionado que cambió vuelve al del commit.
  Un control que necesitaba lo que generaba otro (un `.coverage`, un directorio de la mutación)
  pasa a rojo: genéralo en la misma orden o en `prepare`. Un control que comprobaba lo que otro
  cambió (`git diff --exit-code` tras un generador) deja de ver ese cambio: únelos en una orden.
- Con `acceptance.parallel` en 1, que es lo que vale sin escribirlo, el rojo corre como antes.

### Añadido

- **Los impostores del rojo pueden correr a la vez** (`acceptance.parallel`, 1 por omisión). Las
  ejecuciones de cada fase van a la vez, cada una en su clon y su `TMPDIR`, no más que las CPU que
  el proceso puede usar, con un control en cada tanda; el veredicto es el de correrlas de una en
  una. Las que se pisan se repiten de una en una, con un ⚠ en el terminal y en el informe, y el
  resto de la invocación va en serie. `doctor` dice cuántas van a la vez. Déjalo en 1 cuando la
  aceptación usa algo fuera de su clon (una base por nombre, un puerto que elige el test, ficheros
  del home). Con más de 1, los `ports` de un servicio deben listar todos los puertos que abre: uno
  que Lictor no le dio (el 3000 fijo de un servidor de desarrollo) lo comparten las ejecuciones
  fuera de sus clones, y Lictor no lo ve. Una interferencia en la sonda del final del run se dice
  como una del rojo.
- **Una afirmación sin terminal, si el proyecto la permite:** `"assertion": {"unattended": true}`
  en `lictor.json`, contado solo desde el commit del que arrancó el run (o HEAD para `register`).
  Esos verdes se marcan «afirmados sin terminal» (`Lictor-Asserted-Via: unattended`) en el
  informe, el estado y el diario, y `doctor` dice cuándo HEAD lo permite. Quitar la clave no
  afecta a un run ya empezado: lo retira `lictor retire` o un run nuevo.
- **`"executes": [rutas]`** en un control cuya orden el perfil no sabe leer declara qué tests
  corre: `doctor` deja de avisar de que no puede saberlo, y se juzgan otra vez los tests que
  ningún control corre, los que solo corre `lictor check` y el código que ningún control lee. Se
  dice siempre como declarado, nunca como leído; una ruta sin tests es un aviso, y declararlo en
  una orden que el perfil lee sale con el código 10. Al final de un run, una orden declarada sin
  JUnit no cuenta como que corrió sus tests.
- El diario dice qué quitó cada orden de una verificación (`left_behind`) y qué devolvió al commit
  (`restored`, con un ⚠ en `lictor check` y en el informe). Una restauración que falla sale con el
  código 40, nunca en verde.
- `run.started` guarda `driver_prompt_measure` (bytes, tokens y la ventana con la que se midió) y
  cada `agent.finished` la ventana de contexto que declara el backend (`context_window`). «Arnés
  del agente» pone juntos el contexto de la primera llamada contra esa ventana, la medida del
  prompt del driver y lo que es del backend y de tu arnés.
- El diario dice siempre cómo acabó la consolidación (`run.consolidated` con su causa, también sin
  ningún intento) y `run.finished` lo resume en `consolidation`: la causa, `done`, `off` o
  `not_reached`. El terminal y el informe dicen lo mismo que antes.

### Cambiado

- `doctor` dice «Momento de los controles» con ✓: los controles de `check` son los del perfil o
  los que `lictor.json` escribe con `"stage": "check"`, y nombra de quién es cada uno. El aviso
  al final de cada run no cambia.
- `doctor` da con ✓ un control que pasa el commit del driver cuando `lictor.json` escribe su
  `"driver"`; sin escribirlo, el aviso sigue y dice que `"driver": true` es como se escribe esa
  decisión.
- `doctor` no ofrece `"stage": "run"` al control de la API, que no puede correr al final del run.
- `doctor` avisa del `TMPDIR` propio de una ejecución solo cuando deja menos de la mitad de la
  ruta de un socket para un test; un aviso que se puede quitar acortándolo.

### Corregido

- Un servicio que escribe mucho al apagarse, o mientras corre su `stop`, ya no se queda bloqueado
  en la tubería ni acaba con parada forzada (⚠ falso): el guardián lee su salida durante `stop` y
  la gracia, con las mismas cotas. Ya no queda un `<id>-<n>.guard.err` vacío junto al log.
- La restauración de un fichero entre órdenes vuelve siempre del commit del que se hizo el clon,
  aunque HEAD se mueva durante la verificación.

## [0.38.1] - 2026-12-16

Los servicios que necesitan algunas órdenes de verificación: `services` y `needs`, con un guardián
por instancia que los para siempre, también si Lictor muere. Y una afirmación de lo que Lictor no
prueba se responde en un terminal: `--yes` ya no afirma.

### Al actualizar desde la 0.38.0

- **Un run a medias de la 0.38.0 no se reanuda:** la huella gana `services` y `needs`. Termínalo o
  retíralo antes de actualizar.
- Sin `services` en `lictor.json` nada más cambia: ningún proceso, fichero ni evento nuevo.
- **Afirmar pide un terminal:** `run --assert` y `register` preguntan en el terminal y solo
  afirman con un «sí» escrito allí. Donde la orden afirmaría, con `--yes`, o sin terminal en la
  entrada, salen con el código 10 y no escriben nada; con `--no-assert`, o sin nada que afirmar,
  `--yes` no hace nada. Un agente que orquesta ya no puede afirmar por la persona: prepara la
  orden y la persona la lanza.

### Añadido

- `services` en `lictor.json`: órdenes de larga duración (una API, una base de datos) con `start`,
  `ready` y, si hacen falta, `stop`, `reset`, `ports`, `stateless`, `detached` y sus cotas
  (`ready_timeout_s`, `stop_timeout_s`, `reset_timeout_s`). `needs`, en un control de orden o en
  `acceptance`, dice cuáles necesita esa orden. Lictor los arranca en el clon de cada verificación
  cuando llega la primera orden que los necesita, elige sus puertos (`{port.<nombre>}` en las
  órdenes del servicio, `LICTOR_SERVICE_<ID>_PORT_<NOMBRE>` en las que lo necesitan) y los para al
  acabar. Con `reset` se comparte entre órdenes y se limpia antes de cada una; con `stateless` se
  comparte tal cual; sin ninguno, arranca una vez por orden.
- `acceptance.needs` se hereda campo a campo como lo demás de `acceptance`: escribirlo no obliga a
  copiar `run`.
- Cada instancia vive en el grupo de procesos de un guardián que lanza Lictor. Lictor la para
  cerrando la entrada del guardián, que es lo mismo que hace el núcleo si Lictor muere, también
  con SIGKILL: el guardián corre `stop`, manda SIGTERM al grupo, espera y lo mata entero. Si el
  guardián se pierde, `stop` lo corre Lictor. Un Ctrl-C mientras un servicio para no corta su
  `stop`.
- Un arranque que falla se reintenta una vez con puertos nuevos. Si vuelve a fallar, cada control
  que lo necesita queda sin ejecutar con el motivo y el final del log del servicio, y la
  aceptación falla con ese motivo. En el rojo del driver es la clase `servicio`; una ejecución de
  un impostor, de una variante o de la sonda cuyo servicio no estaba o murió no dice nada, y nunca
  «lo caza».
- `doctor` y un run nuevo comprueban «Servicios»: que el programa de cada orden existe, lo que
  chocaría o costaría (sin `ports`, `stateless`, sin `reset` con varias órdenes, uno que nadie
  necesita, el impostor de la interfaz que no entra en el servicio), y que cada servicio que algo
  necesita arranca una vez en HEAD. Uno que no arranca sale con el código 10, antes de pagar
  ningún agente.
- El informe gana la sección «Servicios» (arranques y limpiezas por verificación, el arranque
  medio, los del rojo, muertes y paradas forzadas), `verify.finished`, `driver.measured` y
  `run.verified` ganan `services` en el journal cuando hubo alguno, y la terminal avisa de un
  servicio que murió, se paró a la fuerza o perdió su guardián. `duration_ms` de una orden no
  incluye el arranque de sus servicios.
- Se rechaza al cargar: un `needs` que `services` no declara, un control con `agent_fix` y
  `needs`, el control de la API con `needs`, un lector con `needs`, `{port.…}` en la orden de un
  control o de la aceptación, `reset` con `stateless`, y `detached` sin `stop`.

### Cambiado

- **Una afirmación se responde en un terminal (enmienda de ADR-0025):** `--yes` deja de afirmar en
  `run --assert` y `register`; donde no hay nada que afirmar no hace nada. Lictor registra cómo
  llegó la respuesta (`via: terminal` en `assertion.decided` y `scenario.asserted`, el trailer
  `Lictor-Asserted-Via` en el commit) y deja de escribir «la persona afirmó»: registra cómo
  llegó la respuesta, no quién la dio. Ningún mensaje de Lictor ni la skill enseñan ya `--yes`.
- El informe dice de cada verde afirmado cómo se afirmó; los afirmados antes de la 0.38.1 salen
  «sin registro de cómo». Una decisión del journal de la 0.38.0 sin `via` no se aplica: la pausa
  vuelve a preguntar.
- `status --json` cambia `asserted_by_person` por `asserted`, una lista de `{id, by, via}`.

### Límites conocidos

- Un servicio que sale de su grupo de procesos (`setsid`, un contenedor que sigue tras su cliente)
  solo lo para su `stop`. Sin `ports`, dos runs a la vez pueden chocar. En la copia del agente no
  hay servicio ni variable. El impostor de la interfaz no entra en el servicio: lo que corre allí
  queda para la aserción de una persona.
- El contrato del guardián corre en Linux en cada PR, y en macOS al integrar en `master` y en la
  suite completa.

## [0.38.0] - 2026-12-16

El paso 4 de la CI, en lo que la medida sostiene: el momento `run` para un control lento que no
define el verde (enmienda de ADR-0007, salida 20), el presupuesto de la suite y la pirámide de
tests medidos en el informe y en `doctor`, y el agente que oye lo que cuesta la aceptación entera.
«Primero lo que decide» no se construye: en 318 verificaciones reales solo 7 fallaron en la
aceptación. Los servicios y el rojo en paralelo van en versiones aparte.

### Al actualizar desde la 0.37.1

- **Termina o retira un run a medias de la 0.37 antes de actualizar.** La huella de un
  `lictor.json` que ya cargaba no cambia, así que Lictor no impide reanudarlo; pero el grafo gana
  un nodo y reanudar entre versiones no está probado.
- **Código de salida nuevo, 20:** el run terminó su trabajo y falla un control del final del run.
  Solo sale si declaras algún control con `"stage": "run"`; sin escribirlo, nada cambia.
- **`run.finished` gana `pyramid` en el journal,** aunque no escribas nada nuevo: si lees el
  journal con otra herramienta, cuenta con esa clave.

### Añadido

- `budget_s`, el presupuesto de la suite, en un control de orden y en `acceptance`: los segundos
  que esa orden debería tardar. Un run nunca falla por tiempo: cada ejecución por encima queda en
  el journal, la terminal avisa con ⚠ la primera vez y `report.md` lo cuenta en «Presupuesto de la
  suite» y en «Resumen», también la de un control del final del run. `lictor doctor` y el arranque
  de un run lo dicen de los controles que ejecutan en HEAD, con ✓ o ⚠ (la aceptación no corre ahí).
  Solo `lictor check` puede fallar por él, y solo con el trabajo cerrado (ningún escenario de
  `features/` sin su verde): ejecuta otra vez lo que pasó de su presupuesto y falla si las dos
  ejecuciones pasan, con las dos cifras. Con trabajo abierto dice que fallaría. Tiene que ser
  menor que `timeout_s`, que sigue siendo lo único que corta; un lector no lo admite, ningún
  perfil lo declara y cambiarlo a mitad de un run no impide reanudar.
- `report.md` mide la pirámide de tests, con lo que Lictor ya ejecuta. «Pirámide de tests» da los
  tests y los segundos de cada capa (cada control JUnit, y la aceptación arriba), la media de la
  aceptación por escenario con los 10 escenarios más lentos, los 10 tests más lentos de cualquier
  capa, cómo creció la aceptación durante el run y cuánto del run fue ejecutar tests. «Intentos
  fallidos por nivel» dice además la verificación que pagó cada nivel, y «Turnos del agente», lo
  que costaron, estimado, las veces que cada papel ejecutó la aceptación entera. `lictor doctor`
  da las capas de HEAD. Un caso sin tiempo en su informe no cuenta como 0 s: la capa dice cuántos
  no lo dan. Lictor no cambia de capa ningún test: dice cuáles cuestan.
- El agente oye lo que cuesta la aceptación entera. Cuando tarda 10 s o más, el prompt del
  implementador, del refactor y de la consolidación dice cuánto tardó la última vez que Lictor la
  ejecutó en el run, y pide ejecutarla una sola vez, al final. En 28 runs reales el agente la
  ejecutó 564 veces para 318 verificaciones, sin saber lo que costaba. Con una aceptación más
  rápida los prompts no cambian.
- `acceptance.agent_whole` (por defecto `true`, lo de siempre). Con `false`, el implementador
  comprueba solo su escenario: la aceptación entera sale de sus comprobaciones y no se le concede
  su regla exacta. Necesita `acceptance.agent_select`; sin una orden para el escenario no tiene
  efecto y `doctor` lo avisa. La verificación ejecuta siempre la aceptación entera, así que un
  verde vale lo mismo; si el agente rompe otro escenario lo ve la verificación, a costa de un
  intento. Un perfil no puede declararlo, y cambiarlo a mitad de un run no impide reanudar.
- `"stage": "run"`, un tercer momento para un control (enmienda de ADR-0007). No corre en ningún
  intento: el run lo ejecuta una vez cuando no queda nada por implementar ni consolidar, sobre su
  último HEAD y en un clon limpio, y `lictor check` también. Es para un control lento que no
  falla en los intentos y que el agente no necesita ver: en un proyecto real `unit` tardó 958 de
  los 1.334 s de sus controles en 99 verificaciones, sin fallar en ninguna. Si falla, ningún
  escenario se culpa, ningún verde se retira y el agente no lo oye: lo arregla la persona. Solo se
  ejecuta si el run cambió el árbol que comprobó al empezar; el arranque de un run los ejecuta en
  HEAD con los de cada intento, y `doctor` los cuenta con ✓. No pueden ir ahí el control `api`,
  un control del que lee otro de cada intento (van los dos, como `unit` y `coverage` en
  `python-uv`) ni uno donde un test de la persona espera a un escenario; ningún perfil lo declara.
  Por defecto todo sigue en `attempt`: sin escribirlo, un run hace lo mismo que antes.
- **Código de salida 20** (`RUN_CONTROL`): el run hizo todo su trabajo, sus verdes están en su
  rama y un control bloqueante del final del run falla. Solo sustituye al 0: con cuarentenas sale
  30, con un conflicto 11 y con algo sin afirmar 10, y el motivo dice el fallo igual. En un
  worktree enlazado el motivo no invita a integrar la rama: pide arreglarlo antes. Una salida
  anterior al final (10, 11, 40) nombra los controles `run` que deja sin comprobar, y una pausa
  posterior dice el fallo.
- `report.md` gana «Controles del final del run», con cada control como lo dejó su ejecución;
  «Duración total» y «Tiempo en tests» dicen aparte lo que tardó el final del run, que no es la
  verificación de ningún escenario. Y propone bajo «Duración de los controles» pasar a `run` un
  control de cada intento que tardó al menos un minuto y un 5 % de la verificación en un run de
  diez verificaciones o más sin fallar en ninguna. Lictor propone y la persona decide.

### Cambiado

- Con algún control en `"stage": "run"`, y solo entonces, el journal gana el evento
  `lictor.run.verified.v1`, `run_controls` en `run.started` y `run_unchecked` en `run.finished`.
  El grafo pasa de 19 a 20 nodos (`verify_run`).
- `run.finished` gana `pyramid` en el journal, también sin ningún campo nuevo en `lictor.json`:
  cuentas y sumas por capa y, como mucho, 10 tests y 10 escenarios, nunca los casos.
- La sección `acceptance` de `lictor.json` hereda del perfil campo a campo: lo que no escribe,
  `run` y `timeout_s` incluidos, es lo del perfil. Escribir solo `"agent_whole": false` ya no
  obliga a copiar `run`. Con un perfil sin aceptación (`generic`), `run` sigue siendo obligatorio
  y su falta sale con el código 10 y un mensaje que lo dice. Un fichero que ya cargaba resuelve
  igual y con la misma huella.

### Corregido

- Una consolidación que para al verificarse porque no hay con qué medirla seguía por una ruta sin
  arista en el grafo. Era casi inalcanzable (el nodo anterior hace la misma comprobación), y ahora
  sigue al final del run como las demás; un test contrasta cada ruta con las aristas de su nodo.

## [0.37.1] - 2026-12-16

Arreglos tras la 0.37.0: `doctor` da juntos los problemas de `lictor.json` y deja de avisar de
pasos que no se solapan, y un test de la persona que espera tiene que tener un nombre único en
su informe.

### Al actualizar desde la 0.37.0

- **Un test de la persona que espera necesita un nombre único en su informe.** Si otro caso
  comparte su clase y su nombre, su control falla y lo dice. En Node 22 y 25 todos los casos
  tienen la clase `test`: pon la ruta del fichero en el nombre del caso (la guía de `generic`
  dice cómo).

### Cambiado

- Un test de la persona que espera tiene que tener un nombre único en su informe: si otro caso
  comparte su clase y su nombre, su control falla y lo dice, en vez de que un caso de otro
  fichero lo dé por probado en la segunda pasada o que un salto ajeno no cuente para
  `max_skipped`. La segunda pasada pide además que pasen todos los casos con el nombre de cada
  test que esperaba, lo dé el reportero con clase o sin ella.
- `doctor` y toda orden dan juntos los problemas independientes de `lictor.json` (el perfil que
  nombra, las claves que ya no existen y sus valores), en ese orden y en un solo error con salida
  10, en vez de uno por vuelta. Cada campo que `lictor.json` no puede declarar (los que solo
  declara el perfil, los exclusivos del perfil y cada `allow_empty`) se dice, no solo el primero,
  y un valor mal escrito junto a uno de ellos también. Un problema solo se dice como antes.
- `doctor` dice en «Arnés del agente» que los hooks y las reglas de los ajustes de usuario llegan
  al agente sin que los lea, que si un hook reescribe una orden que Lictor concede el run se
  detiene con 40 (`harness_blocked`), y cómo evitarlo con `LICTOR_AGENT_ROLE`.

### Corregido

- `doctor` ya no avisa de que un paso «empieza como otro» cuando el patrón del otro no casa con
  su texto entero (`… is 0` frente a `… is 0.0`): solo el prefijo no basta, como ya decía el
  mensaje (S9).
- El ejemplo del mensaje de `backend.model` con un solo valor nombra los tres papeles (`driver`,
  `implement` y `refactor`).
- El mensaje de `conventions` dice que su `reviewed` ya no hace falta (nada firma esos ficheros)
  y se borra con la clave.
- `doctor` dice «1 fichero», «1 comando de la CI» y «queda sin juzgar 1 fichero de tests
  (1 test)», no «1 ficheros».

## [0.37.0] - 2026-12-15

El agente de `run` trabaja con el arnés de la persona (ADR-0028): sus skills, subagentes,
plugins, servidores MCP, hooks, instrucciones y reglas de permisos se aplican como los tenga
configurados, y Lictor solo deja fuera su propia skill y lo que hace de cada llamada un proceso
acotado. Lo que el arnés declara se registra, no se verifica ni entra en la huella. Las rutas que
configuran al agente solo las cambia una persona, y los ficheros locales del arnés llegan a cada
copia sin llegar nunca a un commit. `conventions` desaparece: las reglas del proyecto van en su
`CLAUDE.md`, las comprobables como tests de la persona, con una guía para escribirlas.

### Al actualizar desde la 0.36.0

- **El agente corre con tu arnés.** Lo que tengas configurado en tus ajustes de usuario y en los
  del proyecto (skills, subagentes, plugins, MCP, hooks, `CLAUDE.md`, permisos) llega al agente
  de cada llamada; antes no llegaba nada. Revisa qué tienes antes del primer run: `lictor doctor`
  lo cuenta en «Arnés del agente» y «Rutas del arnés».
- **Las reglas `allow` del proyecto y las locales no se aplican en un run.** La CLI ignora el
  `permissions.allow` de `.claude/settings.json` y de `.claude/settings.local.json` en una
  carpeta que no has aprobado («Ignoring 1 permissions.allow entry from .claude/settings.json:
  this workspace has not been trusted»), y el agente trabaja en una copia nueva en cada llamada.
  Se vio así en la auditoría del diseño; ninguna captura lo fija aún, y la pasada real lo
  confirmará. Sus `deny`, `ask`, hooks y `.mcp.json` sí se aplican. Las reglas que quieras para el agente,
  ponlas en tus ajustes de usuario (`~/.claude/settings.json`); una herramienta MCP solo corre con
  una regla `allow` de ahí. `doctor` avisa de cuántas hay en cada fichero.
- **`conventions` ya no existe:** un `lictor.json` que lo tenga sale con 10 y un mensaje que dice
  dónde va cada regla. Pásalas al `CLAUDE.md` (o `AGENTS.md`) del proyecto, versionado; las que
  se pueden comprobar, mejor como test (`docs/writing-rules.md`).
- **Un hook que reescribe órdenes puede parar el run con 40 (`harness_blocked`).** Si un hook
  tuyo reescribe una orden que Lictor concede al agente y la CLI deniega la forma reescrita, el
  run para sin gastar el intento. El remedio es que el hook deje las órdenes como están cuando la
  variable `LICTOR_AGENT_ROLE` está definida (Lictor la pone en cada llamada al agente, nunca en
  la verificación); el otro, permitir la forma reescrita en tus ajustes de usuario, deja pasar
  toda orden que el hook envuelva. Haz el cambio antes del primer run.
- **Un run a medias no se reanuda:** todas las huellas cambian (`conventions.text` sale de la
  configuración, y los perfiles pierden cinco patrones de `forbidden_paths`). Empieza uno nuevo con
  `lictor run --new`.

### Cambiado

- **El agente corre con el arnés de la persona (ADR-0028, que sustituye a «el agente corre sin
  ajustes de usuario ni de proyecto»).** `claude -p` se llama con
  `--setting-sources user,project,local`, sin `--strict-mcp-config` ni `--tools`. Lictor conserva
  lo suyo: sus denegaciones (`Bash(git:*)` y `.lictor/**`, que ganan a cualquier `allow` y a la
  decisión de un hook, aunque se aplican a la orden tal como la dejan los hooks), el modo no
  interactivo (`-p`, `--permission-mode dontAsk`, `--max-turns`, sin sesión guardada, el prompt
  por la entrada), el modelo y el esfuerzo de cada papel, la memoria automática apagada, su prompt
  y el filtro de variables `CLAUDE*`. La llamada sigue acotada: las tareas en segundo plano,
  apagadas (`CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`), y denegadas por su nombre las tres
  herramientas que dejan trabajo para después de la llamada (`CronCreate`, `ScheduleWakeup`,
  `RemoteTrigger`). La skill de Lictor se excluye por nombre (`skillOverrides` y
  `Skill(lictor)`), y si aun así se carga, `agent.finished` lo dice con ⚠. El agente y sus hooks
  ven `LICTOR_AGENT_ROLE` (`driver`, `implement`, `refactor` o `consolidate`).
- **Lo que Lictor concede en Bash es un suelo, no un techo (enmienda de ADR-0018).** El prompt dice
  «Lictor te concede en Bash…» y ya no que Bash no admita nada más: las reglas `allow` de los
  ajustes de usuario suman, y las `deny` y `ask` de cualquier origen pueden restar. Las órdenes de
  solo lectura las ejecuta la CLI sin regla.
- **Los turnos cuentan el bucle principal**, la unidad de `--max-turns`; los de los subagentes se
  cuentan aparte, por modelo, sin límite propio (los acotan el tiempo del papel y el
  presupuesto), y la tabla de turnos de `report.md` añade su columna. El coste sigue siendo
  `total_cost_usd`, que los incluye, y `agent.finished` guarda `model_usage`. El flujo se lee sin
  suponer un solo ciclo.
- **Las rutas del arnés son del backend, no del perfil (enmienda de ADR-0020).**
  `.claude`, `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md` y `.mcp.json` salen del
  `forbidden_paths` de `python-uv` y `generic` (que conservan `.vscode` y `.github`, y sus
  versiones) y los declara el backend; `bootstrap` los une a los del perfil, así que se rechazan
  igual para todos los papeles. Un perfil cuyo `driver_exempt_paths` alcance una de ellas sale
  con 10.
- **Cada prompt dice dónde quedan las instrucciones del proyecto.** Una frase fija, la misma en
  las cuatro peticiones de agente y sin nombrar ningún fichero: las instrucciones que cargue el
  entorno del agente valen para el código que escribe; si dos indicaciones chocan, mandan las
  reglas y rutas del mensaje (y, en el driver, las instrucciones del perfil), después los valores
  literales del escenario, después el contexto de la tarea, después las instrucciones del proyecto
  y, en el refactor y la consolidación, después los objetivos de calidad, como antes. Las de flujo
  no se aplican: ni commits, ni ramas, ni ficheros fuera de las rutas, ni preguntar; si falta una
  decisión, el driver y el implementador declaran el conflicto con su marca, y el refactor y la
  consolidación dejan ese código como está. El driver conserva la frase de los nombres del código.
- **La CI de una PR corre un caso de repro por mecanismo, y el resto cada noche.** Cada caso de
  `tests/integration/repro/` declara su clase de mecanismo (`@pytest.mark.mechanism`, con la
  lista en `repro/mechanisms.py`, y `KILL_CLASSES` como `kill/<clase>`); uno por clase lleva
  `pr=True` y corre en la PR, y los demás quedan `exhaustive`: los corre la suite completa, cada
  noche y antes de cada release. La PR pasa de 403 casos y 91 min en serie en el runner, en cuatro
  partes, a 145 casos y 35 min, en dos partes de unos 4,4 min de tests cada una.
  `test_repro_layers.py`, en todas las puertas, falla por conteo, nunca por reloj: un caso sin
  clase o con dos, una clase sin su línea o sin casos, una clase sin exactamente una celda en la
  PR, o un `.test_durations` al que le falte más de un caso de cada diez.
- **El test de un hallazgo va al nivel más bajo que lo prueba**; de punta a punta, solo un
  mecanismo nuevo, con su clase (`docs/internals/repro.md`, `CONTRIBUTING.md`).
- **Un test fuera de `repro` falla desde 30 s en Linux y 60 s en macOS** (`ci_budget.py
  slow-tests`); desde 10 s sigue siendo un aviso. El presupuesto de la nocturna sigue avisando: fallará por tendencia cuando los
  casos que la PR ya no corre bajen de nivel.
- **`.test_durations` al día**, del artefacto de la suite completa de la release de la v0.36.0.

### Añadido

- **El registro del arnés.** Lo que la CLI declara al arrancar (versión, modo de permisos,
  skills, subagentes, plugins, servidores MCP, memoria, origen de la clave, directorios
  adicionales, sandbox, estilo de salida y el sha256 de los ficheros locales) va entero en el
  primer `agent.finished` del run y en cada uno cuyo hash cambie; `harness_sha` va en todos. Lo
  que llega con la sesión de la cuenta (plugins sincronizados, conectores de claude.ai y sus
  skills) se registra aparte, sin hash ni aviso, porque va y viene entre llamadas. El modelo no
  entra en el hash: es del papel. El terminal nombra el arnés en la primera llamada y avisa con
  ⚠, sin parar nunca, de un cambio entre llamadas, la skill de Lictor cargada, la memoria
  encendida, un modo que no es `dontAsk`, una clave de API bajo suscripción, otro modelo que el
  del papel y una orden concedida que denegó una regla o un hook de la persona (una vez por run y
  orden). `report.md` añade «Arnés del agente», que dice que Lictor lo registra y no lo verifica,
  lo que el registro no ve (tus instrucciones de usuario, un hook hasta que corre) y las reglas
  `allow` que el run no aplica. Nada de esto entra en la huella.
- **Pausa `harness_blocked` (40).** Una orden simple que Lictor concede, reescrita por un hook en
  una que la CLI deniega, en el bucle principal o en un subagente, para el run en esa llamada sin
  gastar el intento ni culpar a ningún escenario. El mensaje nombra las dos órdenes y los dos
  remedios, en este orden: que el hook respete `LICTOR_AGENT_ROLE`, o permitir la forma reescrita
  en los ajustes de usuario. Al relanzar, se reanuda. Se detecta en el flujo, nunca leyendo los
  hooks; una llamada que corta el tiempo del papel no trae su `result`, así que su reescritura no
  se ve y ese intento se gasta. Una denegación cuyo `tool_input` no es un objeto cuenta como
  denegada tal como se pidió, nunca como reescrita.
- **Lo que nombra el arnés también lo cambia solo una persona.** Además de las raíces, los
  ficheros que importan las instrucciones con `@` (hasta cinco saltos, existan o no), lo que
  ejecutan hooks, `statusLine`, `apiKeyHelper` y servidores MCP (una ruta con `/` o con
  `$CLAUDE_PROJECT_DIR/` o `./` delante, exista o no; una palabra suelta, solo si HEAD la tiene;
  nunca una carpeta, de HEAD o acabada en `/`, ni un paquete con ámbito como `@playwright/mcp`),
  y las carpetas de las que se cargan plugins, calculados de HEAD y de los ficheros locales al
  arrancar. `L0-rutas` rechaza
  cambiarlos en cualquier papel, y dos intentos seguidos que insisten paran el run con 10. Lo que
  el arnés deja en la copia sin que el agente lo pida (la memoria de proyecto de un subagente, la
  caché de una herramienta) se rechaza igual, y el mensaje da el remedio: ignorarlo en el
  `.gitignore` del proyecto. No se leen los hooks de los ajustes de usuario, de los plugins ni
  de la cabecera de una skill o un subagente, ni se protege una palabra suelta que HEAD no tenga:
  un intento podría dejar ahí un script que esos hooks ejecuten en las llamadas siguientes.
- **Los ficheros locales del arnés llegan a cada copia, nunca a un commit.** Los ignorados que
  carga la CLI, de una lista cerrada (`.claude/settings.local.json`, `CLAUDE.local.md` y, bajo
  `.claude/`, `agents/`, `skills/`, `commands/`, `rules/`, `output-styles/`, `hooks/` y
  `agent-memory-local/`), del worktree del run y si no del checkout principal, en cada llamada:
  nunca un enlace, uno de más de 256 KiB, uno que HEAD tenga ni uno cuya carpeta sea en HEAD un
  fichero o un enlace, y como mucho 200 ficheros o 4 MiB.
  Las dos capturas de la copia los saltan; su sha256 entra en la declaración del arnés, y lo que
  el agente cambie de ellos se pierde con la copia y se dice en `agent.finished`. Si el árbol
  de la copia tiene otra cosa donde va uno (en el reintento del driver), ese se salta; cualquier
  otro error al escribirlo detiene la llamada.
- **`doctor`: «Arnés del agente» y «Rutas del arnés»**, solo avisos. Las instrucciones del
  proyecto con su tamaño, los ajustes que no son JSON válido (la CLI los ignora en silencio), los
  servidores de `.mcp.json` y las órdenes de hooks de los ajustes del proyecto, los confirmados y
  los locales, que arrancan sin pedir aprobación, las reglas
  `allow` que un run no aplica (también en `run.started.ignored_allow`), que no ve el arnés de la
  cuenta; y las rutas del arnés, los ficheros locales que llegan y los que se quedan fuera con su
  motivo, y los ficheros del arnés ni confirmados ni ignorados. S51 se aplica a las instrucciones
  del proyecto: dice que «nombran» lo que el perfil prohíbe, cada literal una vez, y que el aviso
  se puede ignorar si lo nombran para prohibirlo; y la medida del prompt del driver suma su tamaño y dice lo que no puede contar
  (las instrucciones de usuario, las descripciones de skills y los esquemas MCP); el informe da el
  contexto real de la primera llamada.
- **Cómo escribir las reglas del proyecto: `docs/writing-rules.md`.** Dónde va cada regla, por
  cinco preguntas en orden (un escenario, la configuración de un control, un test de la persona,
  el `CLAUDE.md` del proyecto o `hints`/`scoped_hints`), y nueve reglas de escritura (G1–G9:
  un solo sitio, imperativo, una por línea, comprobable, alternativa a la prohibición, qué se
  retira, alcance, los tests aparte, nada opcional ni de flujo), cada una con su prueba de sí o no
  y un antes y un después de proyectos reales; y cómo reescribir unas reglas que ya existen. La
  skill sustituye la viñeta de las reglas del proyecto por las preguntas y las nueve reglas con
  su prueba, y remite a la página por su URL; el README la enlaza desde «Qué va en `hints`».
  `test_writing_rules.py` exige que la skill lleve literales el título y la prueba de cada regla,
  y que las secciones 1, 2 y 4 sigan dando el hash con el que se congelaron.
- **Una regla de estructura, como test de la persona: la receta en la skill.** La skill dice qué
  regla es de estructura (la decide un programa leyendo el código o lo que construye), cuándo vale
  desde ya y cuándo espera, y a qué escenario: el primero pendiente que no puede estar bien sin
  ella, en el orden del run. Cómo escribirla sin depender de nombres que la regla no dice (lo que
  produce el código, después la introspección, por último los nombres; existencia y no unicidad;
  una prohibición nombra solo lo que existe en HEAD), y un mensaje que cabe en los 300 caracteres
  que Lictor guarda: la regla y qué retirar primero, las listas detrás. La parte de `python-uv`
  trae el control `architecture` y cuatro módulos, uno por forma (lo que produce el parser,
  introspección del modelo, capas con import-linter dentro de pytest con `cache_dir=None`, lugar y
  nombres con `ast`); la de `generic`, un test de Go y otro de Node que esperan, con la
  herramienta de cada ecosistema para lo que ya se cumple.
- **`examples/structure-rules/`**, la copia comprobada de esos cuatro módulos: un proyecto
  pequeño con una tanda hecha y otra pendiente. `test_example_structure_rules.py` hace fallar cada
  regla una vez sobre el código que la rompe, sola, con un mensaje que llega entero al reintento, y
  pasar al deshacerlo; comprueba que el control deja `git status` limpio y que el ejemplo pasa
  `lint`, `format` y `types`. `test_skill_examples.py` exige que cada bloque de la skill sea byte a
  byte su copia, y un presupuesto: 5000 caracteres los bloques de la sección y 40 líneas cada
  módulo.
- **La marca de un test que espera, comprobada con `gotestsum` y `node --test`.**
  `tests/integration/test_person_marks_reporters.py` (marca `toolchain`) corre un test de regla de
  Go y otro de Node con los reporteros de `generic` y lee su JUnit con el lector de Lictor: sin
  el escenario en `LICTOR_DUE` el caso salta y se lee `espera a PED-001`; con él debido, o sin la
  variable, pasa sobre el código que cumple la regla y falla sin marca sobre el que la rompe, y
  la regla llega a lo que el reintento lee. `gotestsum` 1.13.0 pone `message="Failed"` y la regla
  en el texto del fallo; un test de Node dentro de `describe('<ruta>')` se llama por su ruta
  desde Node 24.21 y 26.8, y antes (Node 22, 25, 24.0–24.20, 26.0–26.7) se llama `test`, con
  `describe` o sin él, así que ahí el nombre de cada caso es único en el proyecto; cada caso
  espera lo que da el `node` del PATH. A nivel de informe, sin run de punta a punta. Sin las
  herramientas salta, y falla con `LICTOR_REQUIRE_TOOLCHAINS=1`. El job «Cadenas: Go y Node» pide
  Node `^24.21.0` y `^26.8.0`, no la versión de cada línea que tenga la imagen. ADR-0026 lo recoge en una nota
  fechada, sin enmienda.
- **La skill explica el arnés al adoptar:** las reglas `allow` para el agente van en los ajustes
  de usuario, una herramienta MCP necesita una de ellas, lo que el arnés deja en la copia se
  ignora en el `.gitignore` del proyecto, y un hook que reescribe órdenes debe respetar
  `LICTOR_AGENT_ROLE`.

### Quitado

- **`conventions` desaparece entero** (ADR-0028, punto 9): `conventions.text`, `conventions.reviewed`,
  `rule_files` de los perfiles, la orden `lictor conventions` con `--reviewed`, el aviso
  «Reglas del proyecto» de `doctor`, la sección del mismo nombre de `report.md` y el campo
  `conventions` de `run.started`. Las reglas de código del proyecto van en su `CLAUDE.md` (o
  `AGENTS.md`), versionado; las que se pueden comprobar, mejor como test; lo de una tarea, en
  `hints` o `scoped_hints`. Un `lictor.json` que aún tenga `conventions` sale con 10 y lo dice
  con un mensaje propio. Lictor no registra qué instrucciones carga el agente.

## [0.36.0] - 2026-12-15

### Añadido

- **Modelo y esfuerzo por papel.** `backend.model` da el modelo de cada papel (`driver`,
  `implement`, `refactor`), como ya hacía `backend.max_turns` con los turnos, y el nuevo
  `backend.effort` el esfuerzo de cada uno (`low`, `medium`, `high`, `xhigh` o `max`), que llega
  al agente como `--effort`; sin darlo, el del backend, y el que traiga la sesión desde la que se
  lanza Lictor nunca llega. El modelo por defecto sigue siendo `claude-sonnet-5-5` para todos, y
  cada papel conserva las comprobaciones del ID (completo, con versión, sin alias). Basta con
  escribir los papeles que cambian. El modelo y el esfuerzo de cada papel entran en la huella de
  la configuración; `doctor` mide el prompt del driver contra el contexto del modelo del driver.
- **«Por papel y modelo» en `report.md` y `by_role_model` en `status --json`**: llamadas, turnos
  y coste de cada papel por modelo y esfuerzo, para comparar ejecuciones con modelos distintos.
  «Versiones» da los modelos que usó la ejecución, y `agent.finished` guarda el esfuerzo de cada
  llamada.
- **`lictor check` corre la suite entera, todo junto: control `suite` de `python-uv`.** Ejecuta
  `uv run pytest` sin ruta, lo que recoge la configuración del proyecto, con su informe JUnit.
  Un test que pasa en `unit` y en la aceptación por separado pero falla al correr con los demás
  (estado que deja una suite a otra) hace fallar `lictor check` con 10. Es el primer control con
  `"stage": "check"` que declara un perfil (enmienda de ADR-0007): un run no lo ejecuta y el
  agente no lo recibe. Nivel L2, modo `block`; para solo verlo, `{"id": "suite", "mode":
  "measure"}`, y para quitarlo, `{"id": "suite", "enabled": false}`. Corre en el entorno vacío de
  la verificación: si recoge tests que necesitan un servicio, acota su `run` o quítalo. Llega con
  `python-uv@0.5`.
- **Complejidad con lizard en `generic` (enmienda de 0.36.0 del ADR-0010).** Un control con
  `report: "lizard"` lee el CSV de `lizard --csv` como un informe de complejidad, con su `limit`:
  mide, bloquea y alimenta el refactor como el de `python-uv`, en cualquier lenguaje que lizard
  lea. La skill de `generic` trae la receta (lizard 1.25.0 en el `PATH`, la orden del agente, sus
  límites y dos `banned_patterns`: `# lizard forgive`, que saca una función del informe, y
  `GENERATED CODE`, que hace que lizard deje de leer el fichero). Un método conserva su clase
  (`A::m`), como lo escribe la orden del agente.
- **El umbral es el objetivo del refactor, y el run dice lo que quedó abierto (enmienda de 0.36.0
  del ADR-0010).** El prompt del refactor numera cada hallazgo de lo que cambió su escenario
  (`C1` una función por encima del límite, `D1` un clon, `M1` un módulo muerto, `N1` un nombre
  provisional) y pide cerrarlo; lo que deje a propósito lo explica en una última línea
  `LICTOR: OPEN {"C1": "motivo"}`. Lo abierto se mide, nunca se declara: un refactor que baja una
  función sin llegar al límite se aplica, y el motivo solo lo lee la persona. `report.md` nombra
  lo abierto de cada refactor y añade la sección «Diseño»; la última línea del run dice
  «Diseño del trabajo: queda por cerrar 1 función por encima de 10 (ver report.md).»; «Diseño: sin
  medir en este run.» si nada midió HEAD, y «Diseño: ningún control mide el código.» si ningún
  control lo mide; `run.finished` lo guarda en `design_open` y `design_gap`. El diseño nunca
  bloquea un verde ni cambia el código de salida. `lictor check` y `report.md` dicen cuántos
  módulos muertos mide `structure`.
- **El run consolida el diseño de su trabajo al final (enmienda de 0.36.0 del ADR-0010, punto
  3).** Cuando no queda nada por implementar, un agente recibe todo lo que el trabajo dejó abierto
  (funciones por encima del límite, clones, módulos muertos, nombres provisionales) y puede tocar
  solo los ficheros que tienen un hallazgo y los otros sitios de sus clones, y crear ficheros
  nuevos. Su cambio pasa las mismas puertas que el refactor de un verde, y se registra como
  `refactor: consolidar el diseño del trabajo` con `Lictor-Consolidation`. Para cuando no queda
  nada abierto, cuando se agotan los intentos (`refactor.consolidation.attempts`, 2 por defecto;
  0 la apaga), cuando un intento aplicado no cierra ningún hallazgo o cuando se pasa el
  presupuesto: entonces el run termina con normalidad y su última línea añade «Consolidación
  detenida por presupuesto.». `report.md` añade la sección «Consolidación», el progreso cuenta sus
  llamadas con las del refactor y `run.consolidated` guarda cada intento. Nunca cambia el código
  de salida.
- **Control `structure` en `python-uv@0.5`**: mide los módulos muertos, los que solo tienen su
  docstring (salvo `__init__.py` y `conftest.py`) y los que tapa un paquete con su mismo nombre
  (`x.py` junto a `x/__init__.py`). Mide sin bloquear, y un refactor no puede dejar más que su
  verde. Un módulo tapado por un paquete que tocó el verde, el refactor puede borrarlo aunque el
  verde no lo cambiara, y solo borrarlo.
- **Nombres provisionales**: un fichero que añade un escenario con `tmp`, `probe`, `scratch` o
  `debug` como palabra de su nombre (`test_tmp_probe.py`) se pide renombrar al refactor, en
  cualquier perfil, si está en `paths.writable`, no es generado ni prohibido. Un fichero de tests
  se renombra, nunca se borra.
- **El agente puede borrar ficheros.** El implementador y el refactor reciben una orden de Lictor,
  `lictor_remove.py`, que borra solo dentro de su copia (ni directorios, ni `.git`, ni `.lictor`;
  todo o nada), y el prompt la nombra también entre lo que Bash admite. Mover un fichero es crearlo con Write y borrar el viejo.

### Cambiado

- **`backend.model` ya no es un texto para todos los papeles**: un `lictor.json` que lo escribe
  así no carga, y el mensaje da la forma por papel. `lictor init` escribe el modelo elegido en
  cada papel, y `--model` lo da para los tres.
- **La mutación de Lictor va en tres partes.** Con dos, cada una tardaba unos 470 s en la CI, y un
  cambio que hacía los tests más lentos llevó una a 807 s y cortó la otra en sus 900 s. La tercera
  parte (`mutation-3`, «Mutación (parte 3 de 3)») las deja holgadas sin subir el corte, con el
  mismo 95 % sobre los mutantes de cada una; se añade otra cuando una pase de unos 600 s.
- **`lictor check` sale con 10 en un proyecto de `python-uv` cuyo `pytest` a secas falla**, donde
  antes salía con 0.
- **El motivo final de todo run de `python-uv` que commitea un verde** añade «Queda sin comprobar
  suite, que solo corre en `lictor check`…», y `report.md` lo nombra en «Controles solo en
  `lictor check`». `doctor` lo dice con ✓ («Momento de los controles») mientras los únicos
  controles `check` sean los del perfil; con otro, sigue el ⚠.
- **Solo lo que ejecutó una verificación responde de un fichero.** «Cambios que ningún control
  ejecutó» ya no da por ejecutado un test, ni por leído un fichero, por un control que esa
  verificación no corrió (un control `check` en un run, o lo que `check` no eligió).
- **«Tests de la CI» cuenta los tests que un run no ejecuta y la CI sí**, también los que solo
  ejecuta además `lictor check` («Tests que solo ejecutan la CI y `lictor check`»), y el agente
  sigue oyendo que no puede ejecutarlos. Un test que ejecuta la CI ya no sale como «Tests que solo
  ejecuta `lictor check`».
- **Los tests del driver se reconocen por su ruta, no por el proceso:** cada orden recibe
  `paths.driver` en `LICTOR_DRIVER`, y lo que la próxima versión mayor de pytest quitará deja de
  fallar en ellos fuera de la aceptación, como en ella.
- **Cada verde colateral dice qué commit lo puso en verde.** Un colateral se contaba sin su origen,
  y quien revisaba el run no distinguía el trabajo de otro escenario de un escenario débil. Ahora
  `scenario.green` lleva `origin`: el commit propio de la implementación o del refactor que lo hizo
  pasar, con su escenario («TRA-006: verde colateral por db4787d, de RUN-018»), el de la
  consolidación del final («…, de la consolidación del diseño»), o que el código ya lo cumplía antes
  del run, cuando lo registra la comprobación del rojo con un driver sellado («ya se cumplía antes
  del run: su test, del driver sellado, ya pasaba»), que ya no cuenta como colateral sino con los
  que ya se cumplían. Lo dicen el terminal, una línea por commit; `status` («colateral por db4787d,
  de RUN-018», o «ya se cumplía antes del run»); `status --json`, en `greens.origins` y
  `greens.already_met_sealed`; y `report.md`, en «Verdes colaterales», «Salieron de cuarentena» y
  «Ya se cumplían», con una columna propia en «Por fichero», de modo que el aviso de un fichero que
  salió casi entero con el primero ya no cuenta lo que ya se cumplía. Solo lo que prueba la interfaz
  al final del run o `lictor register` va sin `origin`: su `moment` ya dice cuándo. El evento deja
  de llevar `with` y `after_refactor`, que `origin` sustituye.
- **Un intento que no cambia nada para su escenario con su motivo** (enmienda de la ADR-0004).
  En encina, 23 de 27 intentos fallidos acabaron en `L0-sin-cambios`, y 15 eran preguntas a una
  persona escritas en la respuesta, que Lictor no lee: cada una gastó un intento. Ahora un
  intento que termina su turno sin cambiar nada ni declarar un conflicto se reintenta una vez,
  con un aviso que pide implementar y, si falta una decisión, declararla con la marca; el segundo
  seguido deja el escenario en cuarentena `sin_cambios` sin gastar los intentos que quedan. Una
  llamada cortada (`max_turns`) no cuenta. Toda cuarentena cuyo último intento no cambió nada
  enseña en `report.md` el final de lo que respondió el agente. `implement.md` dice que una
  decisión que la especificación no fija se declara con la marca, en `reason`, y el código 11
  cubre también ese hueco. La skill avisa de no poner en `hints` reglas como «para y di qué falta
  decidir».
- **Verificar es más rápido.** El runner ya no espera 50 ms después de cada orden que terminó: con
  las dos tuberías cerradas espera al proceso, que vuelve en cuanto acaba, y no un intervalo fijo.
  El `prepare` de `python-uv` compila el bytecode de lo que instala (`--compile-bytecode`, con
  `PYC_INVALIDATION_MODE=UNCHECKED_HASH`, así que el hash del entorno se repite al reconstruirlo con
  el mismo lock), antes del hash del entorno, y cada pytest de la verificación ya no recompila
  pytest y sus plugins; el proyecto, que no se instala, sigue sin bytecode, y verificar sigue sin
  escribirlo. Un caso de `repro` tarda entre un 34 y un 37 % menos, medido. A cambio, `prepare`
  tarda más (0,18 → 0,37 s en el proyecto de los casos, con la caché caliente) y el entorno ocupa
  más (170 → 220 MB).
- **Un run empezado con la 0.35.x no se reanuda con esta versión**: la huella de la configuración
  cambia (el perfil pasa a `python-uv@0.5`, con otro `prepare` y otro entorno, y el modelo y el
  esfuerzo de cada papel entran en ella). Integra la rama del run y lanza `lictor run --new`.
- **El rechazo del driver nombra todos los escenarios sin test, no el primero.** Con escenarios
  pendientes en varios ficheros, cada rechazo nombraba uno y el reintento arreglaba solo ese: dos
  runs seguidos acababan con 10 sin implementar nada. Ahora el mapeo junta en un solo mensaje cada
  escenario con varios casos, cada escenario sin test y cada test con un problema propio, una
  línea por clase de problema, y el reintento lo lee dentro de `limits.error_max_chars`. Con el
  driver sellado, el implementador también lee los demás escenarios con varios casos, por su
  nombre, y los demás problemas.
- **El prompt del driver empieza por la lista de escenarios pendientes, por fichero**, con su ID y
  su nombre, antes de los `.feature` enteros. `doctor` la mide con el resto del prompt.
- **Un run sin nada pendiente no llama a ningún agente.** Con todos los escenarios en verde para
  su texto de ahora y ninguno retirado, el run no escribe driver: pasa la aceptación sobre HEAD y
  acaba con 0 solo si todos los verdes pasan, diciendo «Nada pendiente: … No se ha llamado a
  ningún agente.» y que esta ejecución no ha añadido commits a su rama. Si la rama tiene commits
  que el checkout no tiene, dice cuántos y que se integren; `lictor retire` lo ofrece solo para un
  worktree de Lictor. Un verde roto en HEAD acaba con 10 («Un verde no pasa en HEAD.» sin sello).
  Antes, en un worktree nuevo, sin sello, escribía y sellaba un driver para nada.
- **El presupuesto se comprueba también antes de cada llamada del driver** (enmienda de
  ADR-0023): si la invocación ya lo gastó, el run se pausa antes del driver con salida 60, y el
  mensaje dice que se detuvo antes de llamarlo.
- **`run --new` juzga el driver de HEAD antes de llamar a ningún agente** (enmienda de ADR-0025).
  Si ningún verde se reabre, nada se retira y los ficheros del driver de HEAD nombran cada
  escenario pendiente, el rojo juzga ese driver tal como está, sin llamada: el intento 0, fuera
  de `max_driver_attempts`. Es el juicio de un driver nuevo, entero y desde cero. Si lo sella, no
  hay commit de driver: `driver.sealed` dice `no_driver_commit: true`, no atribuye ninguna interfaz a
  HEAD y nombra los ficheros del driver cambiados desde el último commit de un run, y el informe
  también. Si lo rechaza, la llamada del driver lo repara con ese rechazo: su copia es el driver
  juzgado, y no cambia los tests que decide una persona. Un verde que no pasa en el intento 0
  acaba con 10, como con el driver sellado. El informe, la terminal y el motivo de un driver
  agotado lo llaman «driver de HEAD (sin agente)». Antes, cada `run --new` llamaba al driver
  aunque HEAD ya tuviera sus tests. Los remedios que prometían que `--new` reescribe el driver
  dicen ahora que lo vuelve a juzgar.
- **`python-uv@0.4` ya no existe: usa `python-uv@0.5`**, que añade los controles `structure` y
  `suite` y compila el bytecode de lo que instala `prepare`.
- **El control `api` de `python-uv` no cuenta un módulo tapado por un paquete**: el import llega
  al paquete, así que borrar el módulo no rompe ningún nombre público.
- **La consolidación del final está encendida por defecto**: un run que guardó algún verde y
  dejó algo abierto hace hasta dos llamadas más al agente de refactor antes de terminar. Se apaga
  con `{"refactor": {"consolidation": {"attempts": 0}}}`. `refactor.consolidation` entra en
  la huella: cambiarlo impide reanudar un run empezado con el otro valor.
- **La CI de una pull request de Lictor corre solo en Linux.** macOS marcaba su camino crítico
  (una parte de `repro` tardaba 18-20 min, Linux acaba en 10-15) y su cola (mediana de 9,7 min,
  hasta 48,5). Ahora las puertas y `repro` en macOS corren al empujar a `master`, y la suite
  completa de cada noche y de cada release sigue corriendo las seis plataformas. `master` ya no
  repite los jobs de Linux: el ruleset exige la rama al día con `master` antes de integrar, así que
  la pull request ya los pasó sobre el árbol que llega. Una pull request en borrador corre solo la
  capa rápida (puertas de Linux con Python 3.12 y dependencias, unos 3 min), y la entera corre al
  marcarla lista (`ready_for_review`). «CI passed» exige a cada capa sus jobs y que el resto se
  salte; en `master`, un fallo de macOS la hace fallar, y en un borrador falla siempre, tras
  comprobar la capa rápida, para que su éxito no deje integrar la PR antes de la CI completa. `ci_budget.py full-suite-jobs` pasa a
  llamarse `apart-jobs`, porque también mide los jobs de macOS de `master`. «Dependencias y
  secretos» deja `master` y entra en la suite completa: una alerta publicada tras la última pull
  request se ve a la mañana siguiente, y una release no publica sobre ella.

### Corregido

- **Las ejecuciones del rojo que juzgan solos los tests nuevos vuelven a ir solas en proyectos
  sin marcas de pytest-bdd.** `lictor_targets` elegía los tests por las marcas, y un proyecto
  cuyo `pytest_bdd_apply_tag` devuelve `True` (para `--strict-markers`) no deja ninguna: cada
  ejecución «sola» corría la aceptación entera. Ahora Lictor le pasa la identidad de cada test tal
  como la dio el informe del rojo (`classname` y `name`), y las marcas quedan de respaldo; la
  prueba del final del run hace lo mismo con su informe. `driver.measured` anota en `crowded`
  cada ejecución que debía ir sola y corrió más tests (la prueba del final, en
  `lictor.assertion.crowded.v1`), y el terminal y el informe lo dicen.

## [0.35.0] - 2026-12-11

### Añadido

- **Proyectos con varios paquetes: workspaces de uv en `python-uv@0.4` (ADR-0027).** Con una
  tabla `[tool.uv.workspace]` en el `pyproject.toml` raíz, cada miembro cuyo `src/` tiene algún
  fichero es una raíz del código (`portal/src`, `cli/src`), leída como la lee uv: `members` y
  `exclude` por componente de la ruta, sin carpetas ocultas, y con los mismos rechazos (una carpeta
  que encaja sin `pyproject.toml`, un workspace anidado). Los controles, las rutas que el agente
  puede escribir, las rutas de código, las `hints` del perfil y las instrucciones del driver
  nombran todas las raíces: `mypy` las revisa todas, `coverage` mide cada una, la verificación las
  pone en el path detrás de las dependencias y registra la metadata de cada miembro. `prepare`
  instala las dependencias de todos los miembros y ningún miembro, como sin workspace no instala
  el proyecto. El `pyproject.toml` de cada miembro queda protegido. Un miembro nuevo cambia la
  huella de la configuración.
- **`{source}` en `lictor.json`**: vale por todas las raíces. En una orden, una palabra por raíz
  (`--cov={source}` da `--cov=portal/src --cov=cli/src`); en una ruta, una entrada por raíz
  (`"generated": ["{source}/*/migrations"]`); en un texto, la lista. Se puede usar en el `run`,
  `adds`, `agent_run` y `agent_fix` de un control, `acceptance.run`, `paths.writable`,
  `protected` y `generated`, `code_paths`, `hints` y el texto de `scoped_hints`; en otro sitio, o
  con un perfil sin raíces, `lictor.json` no carga y sale con 10 nombrando el campo. `lictor init`
  escribe las `hints` con `{source}`, para que un miembro nuevo entre solo, y las muestra con las
  raíces.
- **«Raíces del código» en `doctor` y al empezar un run**, en un proyecto con workspace: ✓ con
  las raíces; ⚠ con un miembro sin código en `src/` todavía; ✗ con un miembro con código suelto
  fuera de `src/`, con un paquete de primer nivel en dos raíces (salvo un paquete de espacio de
  nombres en todas), y con un miembro del que una raíz que es un proyecto no depende, ni ella ni
  su grupo `dev`, directamente o por otro miembro: fuera de Lictor uv no lo instalaría. Los avisos
  de «Dependencias de la verificación» nombran el miembro.

### Cambiado

- **El perfil pasa a `python-uv@0.4`.** **Migración:** `python-uv@0.3` se retira; en
  `lictor.json`, cambia `"profile": "python-uv@0.3"` por `"python-uv@0.4"`. Sin workspace, las
  rutas, las órdenes y los controles son los mismos que con la 0.3 (un test lo compara con lo que
  resolvía la 0.34.0); cambian `prepare` (`uv sync --frozen --all-packages
  --no-install-workspace --no-cache`, que sin workspace instala lo mismo) y el texto de las
  instrucciones del driver, que nombra las raíces en vez de `src/`.
- **La auditoría de dependencias acepta, con fecha de caducidad, avisos sin versión corregida.**
  `scripts/audit_dependencies.py` lista cada excepción con su paquete, su versión y su motivo;
  cuando la versión bloqueada cambia, la auditoría falla y pide quitarla. La primera es orjson
  3.13.0 (PYSEC-2026-4403 a 4406), que aún no tiene versión corregida.
- **La CI da a las puertas de macOS presupuesto y corte propios** (7 y 18 min; Linux sigue en 3 y
  8): macOS tardaba 6,5-7,5 min y el corte de 8 lo cortaba a veces con todos los tests pasados.

## [0.34.0] - 2026-12-10

### Añadido

- **`scoped_hints`: indicaciones con alcance por carpeta o fichero de `features/`.** Una lista de
  `{paths, text, roles}`: cada texto llega solo al agente que trabaja en un escenario de esas
  rutas (el implementador y el refactor de ese escenario; el driver, si escribe alguno de ellos) y,
  con `roles: ["driver"]`, solo al driver. Lo integrado ya no llega al driver. `hints` sigue siendo
  el texto común, y la indicación con alcance gana a la común cuando chocan. `doctor` dice el
  tamaño de cada texto y avisa de una ruta que no contiene ningún `.feature`. En un proyecto real,
  `hints` había llegado a 52 183 caracteres, con las pistas de diez fases en cada prompt.
- **La cuarentena dice cuándo el Entonces nunca se movió del rojo (S69).** Si todos los intentos
  que llegaron a la aceptación fallaron en el Entonces igual que en el rojo del driver (mismo paso,
  misma línea, mismo mensaje), la cuarentena, `report.md` y la última línea del run lo dicen y dan
  el remedio de `driver_declarado`: puede que el Entonces lea algo que ningún paso escribe. Solo lo
  lee la persona; al agente no se le dice nada. Al sellar, `lictor.driver.measured.v1` cuenta los
  tests que fallan con la firma de su rojo con cada constante de los stubs (sin firma en el rojo,
  no cuentan), sin avisar todavía. Un fallo en el stub, en cualquier paso, o fuera de todo paso no
  tiene firma.
- **`doctor` avisa de dos carpetas de tests que darían el mismo nombre de módulo** (`python-uv`).
  Con el modo de importación por defecto de `pytest`, `tests/unit/test_x.py` y
  `tests/acceptance/test_x.py` paran `pytest` a secas. Solo cuentan las carpetas que `pytest` a
  secas recoge en la raíz (bajo su `testpaths`, si lo tiene). El aviso nombra las carpetas y las dos
  salidas: `--import-mode=importlib` en la configuración de `pytest`, o un `__init__.py` en las
  carpetas de tests que no sean del driver. No cambia el código de salida y Lictor no toca el
  `pyproject.toml` del proyecto. El ejemplo `prestamos-biblioteca` y la skill del perfil usan
  `importlib`; un caso de repro prueba el oráculo entero en ese modo.
- **Tests de la persona que esperan al escenario que trae su pieza (ADR-0026; S32, S73, S77).**
  Cada orden de los controles corre con `LICTOR_DUE`, los ID de los escenarios que ya deben
  cumplirse (en un intento, los verdes y el suyo); la aceptación no la recibe, y el agente recibe
  la de la verificación que lo juzga. Un test de la persona que salta con `lictor: espera a <ID>`
  mientras su ID no está en la variable espera a ese escenario: no cuenta como salto para
  `max_skipped`, el implementador de ese escenario lo oye y su intento no se acepta hasta que
  pase, y el driver lee los que esperan a lo que escribe. Falla su control si salta cuando ya le
  tocaba, si su escenario no está en `features/` o se retiró, o si la marca está mal escrita.
  Antes de dar por verde sin agente un escenario al que espera (un colateral, uno que ya se
  cumplía, uno que se prueba o se afirma al final, `lictor register`), Lictor vuelve a correr
  esos controles con él en la lista; si el test no pasa, el escenario queda pendiente y lo
  implementa su agente. Al final, uno que nadie implementará en el run para con 10 y dice qué
  hacer. `report.md` tiene una sección «Tests de la persona», `status --json` la clave
  `person_tests`, y las salidas 10, 11 y 30 nombran los tests que esperan a cada escenario sin
  verde. La skill explica el patrón; la de `python-uv` lo enseña con su herramienta, y la de
  `generic` avisa de que no está comprobado con sus reporteros.

### Cambiado

- **`hints` y cada texto de `scoped_hints` tienen un tope de 10 000 caracteres**, rechazado al
  cargar `lictor.json`, con lo que hay que hacer: repartir el texto en `scoped_hints`.
- **`lictor check` lee la historia de git para saber qué escenarios ya tocan.** Con trabajo
  abierto, los casos que esperan a un escenario que aún no está en verde se cuentan por control
  sin cambiar el código de salida; con todo en verde, todo test corre. En un clon superficial no
  ve los verdes: no fija `LICTOR_DUE`, lo dice, y corre todos los tests de la persona. Lo mismo
  si los escenarios no cargan.
- **`lictor register` corre los controles JUnit que bloquean** siempre que hay algo que
  registrar, aunque el proyecto no tenga tests de la persona: una primera pasada con la lista de
  los verdes busca los tests que esperan. Si uno de esos controles no deja un informe que se
  pueda juzgar (la suite cae, se corta o un módulo no carga), no registra nada y lo dice; si la
  pasada cambia el estado o el entorno (`L0-estado`, `L0-entorno`), tampoco.
- **Más ID de escenario de los que caben en una variable (128 KiB) paran el arranque** antes de
  gastar nada.
- **Un run empezado con la 0.33.x no se reanuda con la 0.34.0**: el campo nuevo y el survey del
  perfil cambian la huella de la configuración. Integra la rama del run y lanza `lictor run --new`.
  El perfil sigue en `python-uv@0.3`.

## [0.33.1] - 2026-12-09

### Corregido

- **El reintento del driver tras un rechazo de `mapeo` ya no lee como fallos los rojos
  esperados.** El prompt de reparación listaba bajo «El intento anterior falló» el
  `NotImplementedError` de los demás escenarios, que es el rojo que deben tener, y empujaba al
  agente a «arreglarlos». Antes de asociar cada test a su escenario no se juzga ninguno: el
  agente lee solo el problema de la asociación y que ningún test se juzgó todavía, y los casos
  que fallaron quedan en `error.txt`. Un driver sellado los sigue mostrando a la persona.
- **`python-uv`: un test que `pytest` a secas importaría con el nombre de otro hace fallar
  `unit`.** El implementador escribió `tests/unit/test_abonos.py` junto al
  `tests/acceptance/test_abonos.py` del driver: cada carpeta pasaba por separado, como las
  ejecuta Lictor, y `uv run pytest` sin argumentos se paraba al recoger («import file mismatch»).
  Un plugin nuevo del perfil, `lictor_module_names`, añade a cada ejecución salvo la aceptación un
  test que falla con los dos ficheros y qué cambiar. Con `--import-mode=importlib` en la
  configuración del proyecto no hace nada. El perfil sigue en `python-uv@0.3`: solo falla lo que
  `pytest` a secas ya fallaba. Un proyecto que ya tenga en HEAD dos tests con el mismo nombre de
  módulo (su CI los ejecutaba por carpetas y no lo veía) verá fallar `unit` en el arranque, antes
  del primer intento: renombra uno de los dos o pon `--import-mode=importlib` en su configuración
  de `pytest`.
- **Lo que una persona no afirma cuenta como pendiente en todas partes.** Tras `lictor run
  --assert` con un escenario sin afirmar, el total decía «1 sin probar, 0 pendientes» y la salida,
  que «queda pendiente». Como decide la ADR-0025, queda pendiente: el total de la terminal,
  `lictor status` y `report.md` lo cuentan entre los pendientes y dicen cuántos están «sin
  probar» (la persona aún no ha respondido) o «sin afirmar» (no lo afirmó). `report.md` ya no
  tiene la línea «Escenarios sin probar»: va en «Escenarios pendientes».
- **`lictor register` acepta los IDs separados por comas**, como `lictor run --assert`:
  `register PLZ-005,PLZ-006` buscaba un escenario llamado «PLZ-005,PLZ-006».

### Cambiado

- **La CI ejecuta los casos `repro` en cuatro partes.** Una parte de macOS de tres tardaba
  22-25 min y a veces llegaba al corte del job.

### Documentación

- Las enmiendas de ADR de la 0.31.0 a la 0.33.0 quedan aceptadas (ADR-0004, ADR-0006, ADR-0010,
  ADR-0011 y ADR-0022). La enmienda de la 0.33.0 de la ADR-0011 pasa a una ADR propia, la ADR-0025:
  el driver se juzga por test, y una persona afirma lo que Lictor no puede probar. Los textos de la
  ADR-0004 que la 0.33.0 había dejado atrás quedan puestos al día.

## [0.33.0] - 2026-12-09

### Añadido

- **Un escenario que Lictor no puede probar espera a una persona al final del run.** Un test que
  pasa y que Lictor no puede probar que compruebe el resultado (un resultado de la interfaz que no
  se puede alterar, un perfil sin impostor de la interfaz o un escenario reabierto que sigue
  pasando) ya no para el run con 10. El driver se sella sin él y, con todo lo demás hecho, el run
  vuelve a ejecutar la aceptación sobre HEAD: registra lo que el impostor de la interfaz prueba
  ahora y se pausa con 11 para el resto, nombrando cada test y por qué. La persona responde con
  `lictor run --assert <ID>` (repetible o con comas; `--yes` sin terminal) o `--no-assert`, nunca
  el agente que orquesta. Lo afirmado entra en un commit con `Lictor-Asserted-By` y `Lictor-Run`,
  con el test, el commit en que pasó y lo que dijo la interfaz; lo no afirmado queda pendiente, el
  run acaba con 10 y el siguiente en ese worktree vuelve a preguntar. Un test que ya no pasa, que
  no existe, que no comprueba el resultado o que es de dos escenarios no se pregunta: 10 con la
  causa. La misma respuesta otra vez no hace nada, otra distinta sale con 10 sin escribir nada, y
  una que un kill dejó solo en el diario se aplica al relanzar. Enmienda de la ADR-0011.
- **Cada verificación vigila los tests que esperan afirmación como verdes.** Un intento de
  implementación o de refactor que rompe uno se rechaza («el test de SID, que el código ya
  cumplía, deja de pasar»); si acaba en cuarentena, el motivo lo nombra primero. Los prompts del
  implementador y del refactor los nombran para que no los rompan.
- **`driver_declarado`: un implementador que culpa al driver sellado va a una cuarentena propia**
  (salida 30, no 11), con las rutas que nombra y lo que hace la persona: integrar la rama del run,
  corregir el driver en el checkout sin tocar el escenario y lanzar `lictor run --new`. Si un verde
  posterior lo saca de cuarentena, el run sale con 0 y dice que el driver no se lo impedía.
- **El diario, la terminal, `report.md` y `status` cuentan lo no probado y la afirmación.** Nuevos
  eventos `lictor.assertion.decided.v1` y `lictor.scenario.asserted.v1`; `driver.rejected` y
  `driver.sealed` llevan el veredicto y la causa de cada test, y `driver.sealed` y
  `driver.checked` los que quedan por afirmar, con `to_assert.txt` para la persona. La terminal
  avisa con ⚠ al sellar y dice la pausa; `report.md` cuenta «Escenarios sin probar», marca
  «pendiente (sin probar)», «pendiente (sin afirmar)» y «verde (afirmado)», dice quién afirmó cada
  verde en el run, y separa un verde afirmado por una persona, en un run o con `register`, de uno
  registrado a mano; `status` dice «pausada al final, espera tu afirmación»
  con las dos órdenes, y `status --json` gana `awaiting_assertion`, `asserted_by_person` y los
  verdes `asserted`.
- **La skill explica la pausa de afirmación**: qué leer con la persona, las dos salidas, y que el
  agente que orquesta nunca elige `--assert` ni `--no-assert` por ella.
- **El reintento del driver repara su intento.** Antes cada intento partía de HEAD con solo el
  error condensado, y en un proyecto real un intento rechazado por una marca `skip` hizo que el
  siguiente reescribiera 78 tests. Ahora la copia del siguiente intento tiene el árbol del
  rechazado, también tras un `L0-*`, y su prompt (`{bloque_de_reparacion}`, que sustituye a
  `{bloque_de_error}`) dice que lo repare y qué rutas le quitó Lictor porque no puede escribirlas:
  qué escenarios aceptó el rojo en el último intento que juzgó, como información y no como un
  veredicto que se conserve (cada intento se juzga entero); el error con cada test, primero las
  regresiones; que no cambie los tests que decide una persona; y, tras un `mapeo` o una aceptación
  caída, que puede rehacer un fichero entero sin cambiar esos tests. Parte del proyecto tal como
  está, y el prompt dice por qué sin culpar al agente, si el estado de la ejecución o el entorno de
  verificación cambiaron fuera de su copia (`L0-estado`, `L0-entorno`), si el intento no cambió
  nada, si dejó una copia ilegible o si git ya no tiene su árbol entero; entonces no le pide
  conservar tests que su copia puede no tener, sino escribirlos de nuevo, y Lictor los vuelve a
  juzgar. Lo que no puede escribir se sigue midiendo contra HEAD, y L0 sigue cortando: un árbol
  que L0 rechaza no pasa por el rojo. Una llamada que no gasta intento, y un kill dentro de la
  reparación, la repiten desde el mismo árbol. Enmienda de la ADR-0011.
- **El diario mide cada intento del driver como reparación**, para decidir `max_driver_attempts`
  con pasadas reales: `lictor.driver.measured.v1` gana `repair` (el árbol del que partió, los
  ficheros que cambió sobre él, lo que aceptaba el último intento juzgado, lo que acepta este y
  las regresiones), y `agent.started` del driver gana `repairs` y `from`.

### Cambiado

- **El rojo de un driver nuevo se juzga test a test.** Antes paraba en la primera fase que
  rechazaba, y un solo test que el impostor no podía probar rechazaba el driver entero. Ahora cada
  test queda aceptado, por corregir o por afirmar; solo un problema del driver entero (el entorno,
  una aceptación caída, el mapeo, tests sin escenario, un control, un verde que deja de pasar)
  corta las fases. Con tests por corregir hay otro intento, y su error dice cada test con su
  causa, primero lo que el intento anterior aceptaba y este ya no; al agotar los intentos sale con
  10, nombrando las causas de cada intento. Los tests por afirmar nunca gastan un intento.
- **El error de un rechazo del driver acota los hechos de cada test** cuando no cabe entero: a la
  cuarta parte de `error_max_chars`, con su principio y su final, donde suele estar la aserción.
  Una traza larga ya no deja a los demás tests en «y N más».
- **Lo que no se probó viaja con el sello.** `seal.json` nombra los tests con los que el driver se
  selló sin probarlos: el rojo del driver sellado nunca los registra como colaterales, ni en este
  run ni en otro que conserve el sello. Enmienda de la ADR-0004.
- **`lictor register` pide un test.** Ejecuta la aceptación sobre HEAD en el entorno de
  verificación (sin él sale con 40): registra sin preguntar lo que prueba el impostor de la
  interfaz, y pide afirmar el resto. Un escenario sin test, con uno que falla, que no comprueba el
  resultado o que es de dos escenarios no registra nada, ni los demás; uno sin test remite a
  `lictor run`. Sus commits llevan `Lictor-Run: register-<id>`. Adoptar un proyecto con código va
  ahora por `lictor run`, que pregunta al final. Enmienda de la ADR-0006.
- **El código de salida 11 puede ser la pausa del final**, además de la del conflicto del driver.
  Si sigue lo dicen su motivo y `lictor status` (`awaiting_assertion` en `--json`).
- **El 10 cuenta lo que la persona no afirmó**, después del 11 y del 30, y toda salida anterior al
  final nombra los tests por afirmar que aún no se han preguntado.
- **`status --json` cambia `held` por `excluded`**, que da por escenario si lo retuvo la persona
  (`held`) o espera afirmación (`to_assert`). No se reanuda una ejecución de una versión anterior.
- **El grafo pasa a 16 nodos** con `assert_scenarios` y `commit_assertions`; la guarda de la
  reanudación acepta sus commits vacíos solo con su nodo pendiente y nombrando lo que el checkpoint
  permite.
- **La mutación de Lictor va en dos partes, cada una con su 95 %.** La pasada entera llegó a
  16 680 mutantes y al corte de 900 s de su control. `scripts/mutation_score.py --shard K/N` reparte
  los módulos de `[tool.mutmut]` enteros, equilibrados por los nodos de sus funciones, y cuenta solo
  los mutantes de su parte; cada parte es un control de `lictor.json` (`mutation-1`,
  `mutation-2`) y un job de la CI («Mutación (parte N de 2)»), con el mismo `min_score` sobre sus
  propios mutantes. Si cada parte llega, llega la pasada entera.

### Corregido

- **Un escenario reabierto que sigue pasando ya no para el run con 10** pidiendo
  `lictor register`: se pregunta a la persona al final, con todo lo demás hecho.
- **El prompt del driver y el «Nivel de prueba» de `doctor`** ya no dicen que un escenario que el
  código ya cumple, sin impostor de la interfaz, rechaza el driver hasta agotar sus intentos.
- **Un problema de todo el driver tan largo como el límite del rechazo se dice solo**, sin pasarse
  del límite con «… y N más»; y `status` de una pausa por conflicto cuyo registro no se puede leer
  ya no escribe «driver :».

## [0.32.0] - 2026-12-09

### Añadido

- **Un driver que se sella con un conflicto en escenarios pendientes detiene el run hasta que
  decida una persona.** Si el conflicto que declaró el driver sellado nombra un escenario pendiente
  que sigue sin pasar tras la comprobación del rojo, el run se detiene con 11 justo después del
  sello, antes de implementar nada, y se puede reanudar. La decisión llega solo con
  `lictor run --conflict dismiss` (seguir como en la 0.31.0) o `--conflict hold --hold <ID>...`
  (retener escenarios pendientes: no se implementan ni entran en verde como colaterales, y el run
  acaba con 11 nombrándolos). Relanzar sin `--conflict` repite la pausa sin gastar nada; la misma
  decisión otra vez no hace nada, y otra distinta sale con 10 sin escribir nada. Una decisión que un
  kill dejó solo en el diario está tomada: el relanzamiento la aplica, con la misma opción o sin
  ninguna. Corregir el `.feature` sigue siendo
  `lictor run --new --branch <nombre> --replace`. Un conflicto entre reglas no detiene el run, por
  decisión. Enmienda de la ADR-0004.
- **El diario, la terminal, `report.md` y `status` cuentan la pausa y la decisión.** Nuevo evento
  `lictor.conflict.decided.v1`; `run.stopped` lleva la pausa, el conflicto y los pendientes, y
  `run.resumed` la decisión. `report.md` se reconstruye en cada pausa: el destino del conflicto en
  «Conflictos declarados» pasa de «pausa con 11» a la decisión, «Resumen» gana «Decisión de la
  persona» y «Escenarios retenidos», la tabla dice «pendiente (retenido)» y la sección «Retenidos»
  dice desde qué árbol verificado pasa ya su test. `status` dice que la ejecución espera tu
  decisión, con las dos órdenes, y `status --json` lleva `awaiting_decision` y `held`.
- **Un verde de implementación dice qué reescribió de lo que había antes del run.** Como el
  refactor desde la 0.28.0: las líneas anteriores a la base del run que cambia, sin los ficheros
  generados, y de qué escenario eran por el trailer `Scenario:` de su commit. La terminal avisa con
  ⚠ y marca el código de un escenario que nombró el conflicto del driver; `report.md` gana
  «Código anterior reescrito por la implementación» y, en «Resumen», «Código del conflicto
  reescrito».
- **El prompt del driver pide nombrar en `scenarios` todo escenario pendiente que el conflicto
  impide cumplir**, aunque el choque sea con una regla o con el driver, y dice que el run se detiene
  para que decida una persona.
- **La skill explica la pausa del 11**: qué leer, las tres salidas, y que el agente que orquesta
  nunca elige `--conflict` por la persona.

### Cambiado

- **El código de salida 11 puede ser una pausa.** Además de un final (conflicto del agente, del
  driver sin sellar o escenarios retenidos), ahora es una pausa reanudable cuando el driver se selló
  con un conflicto en escenarios pendientes. Si sigue lo dicen su motivo y `lictor status`
  (`awaiting_decision` en `--json`).
- **Un run con escenarios retenidos acaba con 11**, aunque todo lo demás esté en verde, y su motivo
  los nombra después de los conflictos de especificación y antes de las demás cuarentenas.

## [0.31.0] - 2026-12-09

### Añadido

- **Un driver que se sella con un conflicto declarado lo dice en todas partes.** Antes el conflicto
  se perdía si el intento se sellaba: el run salía con 0 y solo el stream del agente guardaba el
  texto. Ahora va al diario (`agent.finished` y `driver.sealed` llevan `conflict`), a la terminal
  (⚠ al sellar), a `report.md` (línea «Conflicto del driver» en el resumen, sección «Conflictos
  declarados» con el destino de cada declaración y «verde (conflicto declarado)» en la tabla) y a
  la línea final de toda salida posterior al sello, pausas incluidas. El código de salida no
  cambia; la pausa para que la persona decida llega en la 0.32.0.
- **Un paso sin definir es una causa propia de rechazo del driver** (`paso_sin_definir`). El plugin
  del perfil busca la definición de cada paso del escenario antes de ejecutar el primero, así que
  un stub anterior ya no la tapa en el rojo; nombra todos los pasos sin definir del escenario y el
  driver se rechaza antes de probar los impostores.
- **Una cuarentena ya no es definitiva dentro del run.** Un escenario en cuarentena es candidato a
  verde colateral en cada verificación que pasa, de implementación o de refactor, con las mismas
  garantías que uno pendiente. Si el código de un verde posterior lo cumple, sale de cuarentena
  sin llamar al agente; `scenario.green` lleva `quarantined` con su motivo, la terminal lo dice en
  una línea propia y `report.md` lo lista en «Salieron de cuarentena». El código de salida cuenta
  solo las cuarentenas que quedan: si salieron todas, el run sale con 0 y las nombra.
- **Un fallo que el perfil sabe arreglar se arregla una vez y se verifica entero.** Si el primer
  control que bloquea un intento tiene `agent_fix`, Lictor ejecuta los arreglos de los controles
  que cuentan en un clon limpio del candidato, en el entorno de verificación, y verifica de nuevo
  el árbol arreglado como un candidato nuevo con el trailer `Lictor-Fixed`. El arreglo se descarta
  si cambia ficheros que el intento no tocó, si una orden falla o si no cambia nada; nunca hay un
  segundo arreglo. `report.md` cuenta los intentos salvados y lista cada arreglo en «Arreglos de
  Lictor», con lo que tocaba de más uno descartado. El driver queda fuera.
- **`doctor` dice el límite de turnos de cada papel** en «Turnos por llamada».
- **`status --json`** da en `reasons` solo lo que sigue en cuarentena.

### Cambiado

- **La declaración de conflicto lleva un objeto JSON en la misma línea**:
  `LICTOR: SPEC_CONFLICT {"scenarios": [...], "rules": [...], "driver": [...], "reason": "..."}`.
  Lictor la clasifica por su forma, nunca por el sentido de sus palabras. Un conflicto del driver
  solo para el run si nombra un escenario pendiente, reglas o una ruta del driver; uno que solo
  nombra verdes, uno vacío o una línea sin la forma pedida se juzgan como cualquier intento y nunca
  salen con 11: al agotar los intentos salen con 10, con lo declarado junto a su intento. Para el
  implementador su escenario va implícito: `scenarios` nombra los otros, basta con `reason`, y lo
  para todo salvo una declaración con las tres listas y el motivo vacíos.
- **`backend.max_turns` es un límite por papel**: `{"driver": 100, "implement": 80, "refactor": 40}`
  por defecto, y basta con dar los que cambian (`{"implement": 60}`). Un número solo se rechaza con
  un mensaje que da la forma nueva. Cambiarlo ya no impide reanudar: sale de la huella de la
  configuración, como el presupuesto.
- **Un turno es una llamada al modelo**, la unidad que corta el backend. Se cuenta en el stream y
  no con `num_turns`, que cambiaba de unidad según cómo acabara la llamada (un driver de «98 de
  80» había hecho 50 llamadas). El diario lo guarda en `turns`; «Turnos del agente» avisa nombrando
  la clave de cada papel que se acercó al límite.
- **El refactor tras cada verde solo se llama si las medidas encuentran algo en lo que cambió su
  escenario**: una función por encima del límite de complejidad o un clon. Sin hallazgos se omite
  sin gastar nada, y `scenario.refactored` dice `skipped` con el motivo y lo que había fuera,
  contado. Un perfil sin controles que midan el código no refactoriza nunca; un control que no
  llegó a medir sigue llamando al refactor. El progreso, `report.md` («omitido (sin hallazgos)»,
  «omitido (sin medidas)», a 0 $) y `status --json` lo cuentan aparte. Enmienda de ADR-0010.
- **Lo que reescribe un refactor fuera de su escenario se separa por la base del run.** Las líneas
  de escenarios anteriores del mismo run solo se cuentan; se marcan las anteriores a la base,
  también las del driver, como «código integrado en `<ref>`» con `api.base` o «código anterior a
  este run» sin ella. El aviso ⚠ del progreso solo sale por estas.
- **Las pistas del refactor de los perfiles** piden solo lo que se mide (complejidad, código
  repetido) y separan cómo refactorizar; sale «ninguna función de más de 30 líneas», que nada
  medía.
- **El prompt del driver** avisa de tres trampas: el «no encontrado» de un Dado con los stubs
  sustituidos, un stub dentro de una función que ya recorre un verde, y un paso pendiente sin
  definición; y dice que no se escribe la línea de conflicto si no lo hay. Las indicaciones del
  perfil `python-uv` piden desenvolver los `ExceptionGroup`.
- **La skill** ya no deduce del código de salida si un run sigue: remite al motivo que imprime y a
  `lictor status`. La tabla de códigos añade el 1 y corrige el 10 (puede ser una pausa
  reanudable) y el 40 (una pausa del agente se reanuda; uno al arrancar termina el run). Añade qué
  hacer con un run terminado, con `info/exclude` y con el código que ya cumple escenarios antes de
  redactarlos.
- **El formato del ancla pasa a 4**: una ejecución a medias de una versión anterior se reemplaza
  con `--new`.

### Corregido

- **`.git/info/exclude` ya no es de Lictor.** Otra herramienta que crea sus worktrees dentro del
  repositorio lo escribe, y eso paraba el arranque con 10 y deshacía su línea. Ni se vigila ni se
  restaura, y el resultado del agente ya no depende de él: solo lo ocultan los `.gitignore` del
  árbol y el perfil. Enmienda de ADR-0022.
- **«LICTOR: SPEC_CONFLICT ninguno que declarar»**, o una declaración con todos los campos vacíos,
  ya no para el driver con 11 sin usar sus intentos, ni manda al implementador a cuarentena.

## [0.30.0] - 2026-12-04

### Añadido

- **`doctor` avisa de un paso con un carácter que no se ve.** Un espacio de anchura cero, una marca
  de orden de bytes o un carácter de control en el texto de un paso no se ven al revisar ni en un
  diff, y un editor puede quitarlos al guardar; una letra con su acento aparte (fuera de NFC) se
  confunde con la compuesta. El aviso muestra el paso con esos caracteres como escapes y propone
  escribirlos así y pedir en `hints` que el driver los convierta. No bloquea: el escenario puede
  quererlos. Mira el texto de los pasos, no sus tablas ni sus bloques de texto, y no los espacios
  que se ven como uno normal (U+00A0).

### Cambiado

- **El driver sabe que un Cuando solo llama y guarda.** Elegir un elemento del resultado por su
  clave va en un Entonces, y ningún paso pasa a una biblioteca lo que devolvió la interfaz: con los
  stubs sustituidos, el paso fallaba antes de su Entonces y el driver se rechazaba. Lo decía la
  skill, que el agente del driver no lee; ahora lo dice su prompt, que añade que el error de «no
  implementado» de un stub sin sustituir es el rojo esperado y no se captura.
- **El agente de implementación no fija la lista exacta de nombres públicos de un módulo.** Ese
  test rompía el commit del driver del hito siguiente que ampliara la interfaz, y ni el driver ni
  `"driver": false` podían evitarlo.
- **Los tres prompts dicen qué manda si `hints` remite a un fichero y se contradicen**: el
  fichero, que sigue siendo contexto del proyecto, por debajo de los escenarios y de las reglas de
  Lictor.
- **La skill** nombra `backend.max_turns` y cuándo subirlo; explica que reemplazar una ejecución
  con escenarios en verde necesita `--replace`, en el párrafo de reanudar; y añade dos puntos
  ciegos con su salida: los caracteres que no se ven en un paso y los ids que coinciden entre
  tablas. La del perfil `python-uv` dice que las deprecaciones de otras bibliotecas siguen siendo
  avisos.

### Corregido

- El registro de la 0.29.0 tenía un resto de un conflicto de fusión antes de «Añadido».

## [0.29.0] - 2026-12-04

### Cambiado

- **El agente comprueba su escenario mientras trabaja, y cada orden una vez antes de terminar.**
  En un proyecto real de 1 240 escenarios, el agente de implementación lanzó la aceptación entera
  15 veces en una ejecución, a 28,7 s cada una, y Lictor la repetía justo después. El perfil dice
  ahora cómo acotarla al test de un escenario (`acceptance.agent_select`; en `python-uv`,
  `-k test_{scenario_name}`), que va detrás de la orden de aceptación que use el proyecto. El
  prompt pide comprobar el escenario con ella, usar la aceptación entera si no selecciona nada,
  comprobar también el escenario que se rompió si el intento anterior falló en la aceptación, y
  ejecutar cada comprobación una vez antes de terminar, sin repetirla si no ha cambiado nada. El
  refactor que no cambia nada termina sin ejecutar las comprobaciones. La verificación no cambia:
  sigue ejecutando la aceptación entera. `doctor` avisa si las herramientas del agente no admiten
  la orden acotada. El selector no entra en la huella de la configuración: corregirlo no impide
  reanudar.

- **Los prompts cuentan los escenarios en verde en lugar de nombrarlos todos.** La lista crecía con
  el proyecto (unos 4 000 tokens por llamada con 1 240 escenarios). La implementación y el
  refactor oyen cuántos hay; el driver sigue nombrando los de los `.feature` que lee enteros, porque
  solo así sabe cuáles de sus escenarios ya tienen test, y cuenta los de los ficheros integrados.

- **El control rojo ejecuta menos tests en cada comprobación de un driver nuevo.** Cada ejecución
  que cambia un valor de un Dado o de un Entonces corre solo los tests que tienen ese valor, junto
  a un segundo control de esos mismos tests; antes las corría con todos los tests nuevos, y el test
  con más valores fijaba cuántas había. Las constantes de los stubs, tras la primera, corren solo
  los tests nuevos cuando un testigo (la primera constante, otra vez con ellos solos) muestra que
  cada uno acaba igual que en la aceptación entera; si alguno no, siguen con la aceptación entera y
  `driver.measured` lo nombra en `apart`. El rojo sigue entero. En un proyecto real eran 59
  ejecuciones de 65 tests y 4 de 1 383 en un control rojo de 745 s.
- **`python-uv` trae el plugin `lictor_targets`**, que deselecciona los tests de otros escenarios
  cuando Lictor se lo pide y solo si cada escenario conserva su test; el perfil lo declara en
  `oracle.targets`. El del Gherkin ya no deselecciona. Un perfil sin `oracle.targets` ejecuta todo,
  como antes.

### Añadido

- **El informe compara los turnos de cada llamada con su límite.** La sección «Turnos del agente»
  de `report.md` da, por papel, las llamadas, el máximo de turnos, el límite, cuántas llegaron al
  80 % o más, cuántas se cortaron, cuántas de ellas se perdieron (su intento no pasó la
  verificación) y lo que costaron, y cuántas veces lanzó el agente la aceptación entera. Si alguna llegó cerca del límite, avisa de `backend.max_turns`, que es el mismo para los
  tres papeles. `agent.finished` guarda `max_turns` y `whole_acceptance_runs`.

## [0.28.0] - 2026-12-03

### Añadido

- **`doctor` enseña qué cambió en un fichero de reglas desde que se revisó.** Busca el contenido
  revisado en la historia del fichero por su hash y muestra el diff con HEAD, acotado. En un clon
  superficial, o si no lo encuentra, el aviso sigue diciendo solo que cambió. `lictor.json` no
  cambia.

- **El informe dice cuánto tarda cada control.** La sección «Duración de los controles» de
  `report.md` da, por control y con la aceptación, cuántas veces se ejecutó en las verificaciones
  de la ejecución, la mediana, el percentil 95 y el máximo.

- **El agente sabe qué tests solo ejecuta la CI.** Los prompts de implementación y de refactor
  nombran los tests que ningún control ejecuta y un paso de la CI sí, con ese paso: un cambio
  del agente puede romperlos, y ni Lictor ni el agente pueden ejecutarlos.

- **El informe nombra la interfaz que creó el driver.** Con un control de API, el sello mide la
  API del commit del driver y la de su padre, y `driver.sealed` guarda `public_names`, los
  nombres públicos nuevos. `report.md` los nombra en «Interfaz que creó el driver», para que una
  persona revise la interfaz sobre la que se construyen los verdes.

- **El informe dice qué reescribió un refactor fuera de su escenario.** Dentro de un fichero que
  cambió su verde, un refactor puede reescribir código de ejecuciones anteriores o las líneas que
  escribió el driver, y ningún control lo ve. Nada se descarta por ello: `scenario.refactored`
  guarda `rewritten`, las líneas del padre que cambió o borró y que no escribió el commit del
  verde, separadas por si las escribió el driver, y `report.md` las nombra bajo el refactor.
  Con un control de API, nombra también los nombres públicos y los módulos que añade.

- **`report.md` nombra los datos de un Dado que no llegan a ningún código** («Datos de un Dado que
  no llegan al código»). Un Dado puede fijar un valor que ningún Cuando pasa a la interfaz, como el
  valor por defecto de un parámetro opcional: el escenario parece fijarlo, y una implementación que
  lo ignore también lo cumple. Tras aceptar los stubs de un driver nuevo, Lictor cambia cada valor
  de sus Dado con los stubs sin hacer nada y traza cada llamada del driver, también a los stubs: si
  ninguna cambia, ningún código lo recibió. No rechaza el driver (el código puede leerlo de otro
  sitio, como un reloj), y lo que viaja dentro de un objeto que no es de valor queda sin juzgar.
  El diario lo guarda en `given`, un campo nuevo de `lictor.driver.measured.v1`.
- **`paths.generated` y `generators` en `lictor.json`, para el código que escribe un generador**
  (ADR-0024), como las migraciones de un ORM. En esas rutas el agente puede añadir ficheros, pero
  ningún papel puede cambiar ni borrar uno que ya estaba en HEAD: `L0-rutas` lo descarta, y si el
  agente insiste dos veces, el run para y se lo pide a una persona. Un refactor ya no puede
  reescribir una migración aplicada. Su código no cuenta en la complejidad ni en la duplicación.
  Las órdenes de `generators` las puede ejecutar el agente, con lo que les añada detrás, sin
  escribir `agent_tools`. `doctor` recuerda que el lint y el formato siguen leyendo esas rutas y
  que excluirlas es decisión de la persona. Los dos campos son nuevos y opcionales: un
  `lictor.json` de la 0.27.0 carga igual.

### Cambiado

- **`python-uv@0.3`: lo que quitará la próxima versión mayor de pytest hace fallar los tests del
  proyecto.** Un plugin nuevo del perfil, `lictor_deprecations`, convierte en error
  `PytestRemovedIn<N+1>Warning` (N es la versión mayor de pytest que se ejecuta) en todas las
  órdenes de verificación salvo la aceptación. Un test del agente que use algo que pytest va a
  quitar falla en `unit`, y no al actualizar pytest o en una CI con `-W error`. Los
  `filterwarnings` del propio proyecto siguen mandando. **Migración:** `python-uv@0.2` se retira;
  en `lictor.json`, cambia `"profile": "python-uv@0.2"` por `"python-uv@0.3"`. Nada más cambia:
  si tus tests ya pasan con `-W error::pytest.PytestRemovedIn<N+1>Warning`, pasarán igual.
- **Un refactor que solo añade capas se descarta** (enmienda de ADR-0010). La complejidad total
  del proyecto, la suma de la de todas sus funciones, no puede subir en un refactor salvo que
  baje el código repetido o la complejidad por encima del límite. Cada ayudante suma 1, así que
  tres capas de indirección que no quitan nada se descartan en `L0-regresión`, y una extracción
  que quita un clon pasa. El prompt del refactor dice la regla con el total del verde.
- **La duplicación ya no cuenta los datos declarativos** (enmienda de ADR-0014). Fuera de las
  funciones, una racha de asignaciones de literales, nombres o colecciones de ellos (los miembros
  de un enum, un bloque de constantes, una tabla cuyas entradas no se repiten) ni cuenta ni une
  un clon, como ya pasaba con las tablas que repiten una forma. Dentro de una función todo sigue
  siendo lógica. Solo quita clones: un refactor ya no tiene en `in_clones` lo que no se puede
  bajar sin empeorar los datos.

### Corregido

- **Un conflicto declarado ya no se juzga con un intento que no se pudo verificar.** Si el entorno
  de verificación no se pudo preparar o la aceptación no terminó, el driver que declaró un
  conflicto salía con 11 y el implementador iba a cuarentena por el conflicto, ocultando la causa.
  Ahora ese intento sigue el camino que tendría sin el conflicto: el implementador gasta el intento
  y, si se agotan, la cuarentena dice «intentos agotados»; el driver sale con 10, la causa de cada
  intento y el conflicto como no juzgado.
- **Un test del driver que pasa con los stubs sin hacer nada ya no se da por probado.** Si su
  Entonces leía código que ya existía, el impostor de la interfaz lo daba por probado, aunque una
  implementación vacía también lo cumple (un escenario de «no pasa nada»). Ahora se sella como
  aceptado sin comprobar, y `report.md` lo nombra en «Tests aceptados sin comprobar».

## [0.27.0] - 2026-12-03

### Añadido

- **`max_skipped` en un control JUnit**: los casos saltados que `lictor check` admite. Un test
  que se salta mientras no existe la pieza que comprueba no falla nunca: si la pieza no llega, el
  control daba verde hasta el final. Con `"max_skipped": 0`, `lictor check` falla y nombra cada
  test saltado con su motivo. Los intentos de un run, el commit del driver y la comprobación de
  HEAD de `doctor` y de un run nuevo siguen admitiendo cualquiera.
- **`report.md` cuenta los casos omitidos de cada control JUnit** («Casos omitidos»), en la última
  verificación que lo ejecutó, con el nombre y el motivo de los diez primeros. El diario los guarda
  en `skipped_cases`, un campo nuevo del registro de cada control; uno anterior se sigue leyendo.
- **`report.md` avisa de los tests del driver que prueba un solo valor** («Tests que prueba un
  solo valor»): los que solo uno de los valores que Lictor pone en lugar de los stubs hace fallar
  en un Entonces, típico de un Entonces negativo salvado por una aserción auxiliar. El veredicto no
  cambia; la nota de los tests aceptados sin comprobar dice ahora que una implementación vacía
  también los cumple.

- **Una ruta de `paths.protected` puede estar dentro de `paths.writable`**: un fichero de la
  persona entre los del agente (una migración que solo hace algo en otro motor de base de datos),
  que ningún papel puede cambiar. `L0-rutas` lo rechaza en cada intento y en el refactor, el commit
  del driver lo descarta, y «Lo que los controles no ven» lo cuenta como de la persona. Antes
  `lictor.json` no cargaba con ese solape.

- **`paths` en `lictor.json` se escribe clave a clave**: `"paths": {"protected":
  ["tests/architecture/"]}` protege una ruta más sin copiar las del perfil. `protected` se suma a
  la del perfil; `writable` y `driver`, si se escriben, la sustituyen. Una copia entera, como la
  que pedía la skill, resuelve igual. Una ruta que protege el perfil ya no se puede quitar: dejarla
  fuera de `protected` no la desprotege, y escribirla en `writable` sale con 10 y un mensaje que
  nombra al perfil.

- **`doctor` avisa de dos pasos del mismo tipo cuyos patrones casan con la misma línea**: con los
  valores entre comillas como huecos, el texto de uno es el principio del otro, y el patrón del
  corto también casa con el largo. El test fallaría por un error de su propio paso, y Lictor lo
  tomaría por un driver defectuoso. Es un aviso, no bloquea.

- **`doctor` avisa de lo que costaría intentos del driver**: los controles que bloquean y que
  añadió la persona, que corren también sobre el commit del driver y tienen que tolerar sus stubs
  (o llevar `"driver": false`); y lo que `hints` o `conventions.text` piden y el perfil prohíbe en
  lo que escribe el agente (un `skipif`, un `# noqa`), que `L0-supresiones` rechazaría.

- **Un presupuesto por invocación de `lictor run`**: `limits.budget` en `lictor.json`
  (`cost_usd`, `minutes`) y `--max-cost` y `--max-minutes` en la orden, que mandan sobre él. Al
  pasarlo, el run termina el escenario en curso y se pausa con un código de salida nuevo, **60**;
  `lictor run` reanuda con otro presupuesto igual. Cambiar el presupuesto no impide reanudar
  (ADR-0023).

- **`lictor run` avisa al reanudar de los commits que la ejecución no ve**: los que la rama de
  origen ganó desde que empezó, y cómo incorporarlos (`--new --branch`). La skill explica qué ve
  una reanudación.

- **`doctor` dice en qué orden un run toma los ficheros con escenarios pendientes**, en
  «Escenarios»; la skill explica por qué importa y cómo partir un fichero.

- **`report.md` dice, por fichero `.feature`, cuántos escenarios se implementaron**, cuántos
  salieron en verde colateral, en cuarentena o pendientes, y su coste («Por fichero»), con el coste
  por escenario implementado. Avisa del fichero que sale casi entero colateral tras su primer
  escenario.

- **`doctor` cuenta aparte los tests que solo ejecuta la CI** («Tests de la CI»), con la orden de
  la CI que los ejecuta, en vez de darlos como un punto ciego que aceptar: lo que se verifica
  fuera de Lictor (otro motor de base de datos, un servicio) es normal. Los que no ejecuta nadie
  siguen siendo un aviso.

### Cambiado

- **El driver puede declarar un conflicto entre dos reglas** (`LICTOR: SPEC_CONFLICT`), como el
  implementador: si su intento no se puede sellar, la ejecución sale con **11** a la primera, con
  el conflicto, sin gastar los intentos que quedan. El código 11 tiene así una fuente nueva; su
  significado no cambia.
- **Un driver que agota sus intentos sale con 10 diciendo la causa de cada intento**, no solo la
  del último, y la nota de `"driver": false` sale si un control rechazó cualquiera de ellos. Antes
  solo salía si el último fallaba por un control.

- **El prompt del driver nombra los `.feature` integrados en vez de llevarlos enteros**: un fichero
  con todos sus escenarios en verde, y ninguno reabierto, va en una línea con su ruta y dónde
  están ya sus pasos. Con varios hitos integrados el prompt pasaba de la mitad del contexto del
  modelo. `doctor` mide ahora el prompt del próximo driver, con los escenarios como están en git, y
  su aviso ya no pide acortar los escenarios.

- **El refactor ya no persigue los clones de datos declarativos**: su prompt pide quitar la lógica
  repetida y dice que las tablas literales, los cuerpos de enumeraciones y las constantes no son un
  objetivo. `refactor_hints` de `python-uv` ya no manda sacar lo extraído a un módulo nuevo, y pide
  no añadir ayudantes de un solo uso ni capas que solo llaman a otra.

- **Los prompts de los tres papeles dicen que Bash admite una orden por llamada**: una tubería,
  `;` o `&&` se deniegan aunque cada parte esté permitida, y cada denegación gasta turnos.

- **La skill cuenta lo que un proyecto real tuvo que descubrir gastando intentos**: un paso, un
  valor; el Cuando no busca dentro del resultado; un Entonces negativo comprueba también algo que
  cambia; el dato de un Dado no es el valor por defecto; `hints` no repite lo que dice su fichero;
  lo opcional no se hace; lo que ningún escenario prueba (la capa sin escenarios, una
  transacción). En `python-uv`: ruff y los `.md`, los controles que corren sobre los stubs del
  driver (`"driver": false`), los valores que prueban el driver, proyectos con ORM, tests de un solo
  motor de base de datos y qué control va en cada etapa.

### Corregido

- **`lictor doctor` fuera de un repositorio git dice que no lo es**, en vez de «Error interno» con
  la orden de git, y comprueba igual la configuración, los escenarios y lo demás que no necesita
  git (por ejemplo, en una copia hecha con `git archive`).
- **`doctor` rechaza un escenario o unos antecedentes que empiezan por `*`**, que pytest-bdd no
  carga, como ya hacía con «Y» y «Pero»: el primer paso tiene que ser un Dado, un Cuando o un
  Entonces.
- **Los procesos de pytest-xdist encuentran el proyecto antes que cualquier otro plugin** de
  `python-uv`: `lictor_project_path` añade `src` en un *wrapper* del primer hook, que corre antes
  que el `tryfirst` de un plugin de framework que importa los ajustes del proyecto. Cada
  trabajador heredaba la variable que un `conftest.py` pone, la importaba sin `src` y caía.
- **Un control de pytest cuyos trabajadores de pytest-xdist caen ya no pasa como «sin tests».**
  Sin ningún trabajador vivo, pytest acababa con el código 5 y `unit` lo contaba como una suite
  vacía: daba ✓ sin haber ejecutado nada, y solo un mínimo de `coverage` lo delataba. Cada
  trabajador que cae con un error es ahora un caso fallido del informe JUnit, con su causa.
- **`report.md` cuenta cada llamada al agente, y su coste.** Dos llamadas del mismo intento que lo
  conservan (un límite de uso, un error del agente) se tomaban por un mismo evento repetido: solo
  contaba la última, con su coste. Las llamadas cuyo proceso no llegó a arrancar se cuentan
  aparte en el informe («más 2 que no arrancaron»), y el terminal ya no las suma a las llamadas.
- **El rojo del driver solo acepta un `NotImplementedError` que sale del código** (`code_paths`,
  sin `code_exclude`), no de cualquier ruta que el agente escribe: en `python-uv`, un ayudante de
  `tests/unit/` que lo lanzara daba un rojo válido sin ninguna interfaz en `src/`. Un perfil sin
  rutas de código sigue usando `paths.writable`.

## [0.26.0] - 2026-11-29

### Añadido

- **`lictor run --new --branch <nombre>` reemplaza la ejecución de esa rama**: guarda antes su
  evidencia en `.lictor/retired/` y lo dice en una línea. Si su rama tiene commits que ninguna otra
  rama tiene, se niega salvo con `--replace`, que los descarta y dice el commit con que
  recuperarlos; un worktree con cambios sin confirmar nunca se reemplaza. Así sale de una ejecución
  que ya no se puede reanudar (un `lictor.json` arreglado en otro commit, una versión nueva de
  Lictor) sin pasos a mano.
- **`lictor retire <nombre> --abandon`** retira una ejecución sin terminar, guardando su evidencia.
- **`lictor doctor` y un run nuevo miden el prompt del driver** antes de la primera llamada, en el
  peor caso (todos los escenarios en verde y el error de un rechazo a `limits.error_max_chars`), y
  avisan si pasa de la mitad del contexto del modelo.

### Cambiado

- **Una sola decisión dice si una ejecución se puede reanudar**, la misma guarda que aplica la
  reanudación, y la usan `run`, `run --new`, `retire` y `status`. `status` distingue «sin
  terminar, se puede reanudar» de «sin terminar, no se puede reanudar: <causa>» y dice la orden que
  sigue (también en `--json`: `resumable`, `resume_refusal`); `retire` ya no remite a
  `lictor run --branch` cuando esa reanudación se va a rechazar.
- **Un agente cuyo proceso no llega a arrancar** detiene la ejecución (salida 40) diciendo el error
  del sistema, y con `E2BIG` los tamaños de la línea de órdenes y del prompt. Ya no se reintenta:
  el reintento fallaba igual.

### Corregido

- **El prompt llega al CLI del agente por la entrada estándar**, no como argumento de `claude -p`.
  Linux no admite un argumento de más de 128 KiB, y el prompt del driver lleva todas las
  características de `features/`: un proyecto con varios hitos integrados salía con 40 en la
  primera llamada («Argument list too long»), sin gastar nada.

- **`lictor conventions --reviewed` ya no reescribe `lictor.json` entero**: cambia solo el valor de
  `conventions.reviewed`, o lo añade tras el último miembro, y deja el resto como lo escribió la
  persona (controles alineados en una línea incluidos).

## [0.25.0] - 2026-11-28

Lo que salió de usar Lictor en un proyecto Django real.

### Añadido

- **Un escenario en verde que sale de `features/` se retira, y el run siguiente lo dice.**
  `doctor` lo avisa; el driver nuevo lo oye y quita su test; su commit lo registra en
  `Lictor-Retired`, y `report.md` lo lista en «Escenarios retirados». `features/` es el contrato
  acumulado: lo ya integrado se queda y se vuelve a ejecutar en cada intento. Si la persona quitó
  el test con el escenario, el commit del driver lo registra igual; un escenario retirado que
  vuelve es nuevo.
- **`lictor_with_src`**, un lanzador del perfil `python-uv` para una herramienta que importa el
  proyecto fuera de pytest (import-linter): añade `src` al final del camino de importación.
- **`"agent": false`** en un control de `lictor.json`, para no concederle al agente su orden.
- **`doctor` avisa de un plugin de pytest instalado que cambia el orden de los tests**
  (`pytest-randomly`): carga en todas las órdenes de pytest de la verificación.

### Cambiado

- **La orden de cada control que bloquea en cada intento se le concede al agente tal cual**, con
  una regla exacta: un control añadido ya no necesita copiar el `agent_tools` del perfil
  (ADR-0018, enmienda). La orden del agente dice aparte las órdenes exactas. Una orden con
  comodines (`*`, `?`, `[`) no se concede.
- **`.git/config` se vigila por claves** (ADR-0022): lo que un editor escribe bajo una rama, y las
  secciones de otras ramas, no es manipulación ni se deshace; lo demás se nombra por su clave, y
  la misma regla vale para el ancla de reanudación, que pasa al formato 3. Las claves que git lee
  de otra rama quedan sin vigilar: es un límite conocido.
- **`lint` y `format` de `python-uv` miran todo el proyecto**, según la configuración de ruff, no
  solo `src`. `types` sigue en `src`.
- **La evidencia de un run se copia al checkout en cada salida** (ADR-0005, enmienda), también
  por un error o una interrupción y desde su propio worktree; `retire` la sustituye por la del
  momento, y de un worktree que ya no existe dice dónde está o que se perdió.
- **El resumen de `report.md` reparte las llamadas por todos los papeles**, la implementación
  incluida: el reparto suma el total.

### Corregido

- **`lictor check` ya no falla la aceptación antes del primer run**: sin ningún fichero en
  `paths.driver` ni ningún verde en git, dice «sin driver todavía». En un clon superficial la
  ejecuta como antes y dice por qué.
- **Un clon superficial se puede verificar**: el clon limpio no traía el commit
  (`--update-shallow`), y `check`, `doctor` y un run acababan en un error interno en la CI.
- **Un mínimo de cobertura no bloquea un proyecto que aún no tiene código**: en HEAD y en `check`,
  sin ningún verde en git y con tests que acabaron bien, es un aviso; en un intento sigue
  fallando.
- **Un corte de pytest-timeout no cuenta como rojo válido en la aceptación**: Lictor la marca con
  `LICTOR_ACCEPTANCE` y el plugin del perfil deja sin temporizador sus tests; la corta Lictor.
- **`doctor` rechaza un escenario o unos antecedentes que empiezan por «Y» o «Pero»**, que
  pytest-bdd no carga.
- **Las instrucciones del driver de `python-uv` piden patrones con tipo**, que no crucen comillas:
  un `{x}` sin tipo casaba también con un paso más largo.

## [0.24.0] - 2026-11-28

### Añadido

- **El impostor básico de stubs, para un perfil sin plugin (ADR-0021).** El driver escribe, en la
  línea de cada stub, sus dos constantes: `panic("lictor: no implementado") // lictor-impostor:
  return 1 | return 2`. Lictor corre la aceptación con cada una y rechaza, reintentable, el test
  que pasa con las dos: el que no compara nada y el que solo mira que el resultado no está vacío.
  Las constantes no pueden ser el cero de su tipo (salvo un booleano) ni nulas, y una función que
  no devuelve nada lleva una sola (`return`). Un test que falla con las dos sin haber llegado a un
  stub, o un driver sin stubs, se acepta sin comprobar y el sellado lo avisa con ⚠, `status` lo
  cuenta y `report.md` dice por qué.
- **El nivel de prueba «resultado leído»** (ADR-0020, enmienda): con un impostor de stubs y sin el
  oráculo entero. `generic` está en él.
- **`lictor doctor --fresh`**, que rehace el entorno de `doctor` en vez de reutilizar el anterior.
- **`"driver": false` en un control de `lictor.json`**: el commit del driver no lo pasa antes del
  sello, para un control que un driver correcto no puede pasar. El sellado y `report.md` lo dicen.

### Cambiado

- **`generic@0.2`**, con el impostor básico. `generic@0.1` queda retirado: sus stubs no llevan las
  constantes.
- **El commit del driver pasa los controles que bloquean cada intento antes del sello** (G3), como
  cualquier otro commit de Lictor, sin aplicar mínimos de puntuación. Un driver que no los pasa se
  rechaza, reintentable, con la salida del control, y su orden le pide los arreglos (formatear) como
  al implementador. Un solo rechazo junta los motivos del impostor y de los controles.
- **Un `t.Run` al que llega una constante se rechaza antes del sello** (G1), reintentable, en vez de
  sellarse y gastar los intentos del implementador.
- **`lictor doctor` conserva su entorno** en `.lictor/doctor-env/` de una vez a la siguiente (G5): en
  kitlegal, de 149 s a 100 s; el resto son los tests con `-race` del proyecto. Con `prepare`, se
  rehace cuando cambian la configuración o el árbol de HEAD. Un run sigue construyendo el suyo, y
  `retire` también borra el de `doctor`.
- **`lictor init` ya no añade `.lictor/` al `.gitignore`** (G6): `.lictor/` lleva el suyo propio desde
  la 0.19.0 (F53). Solo añade lo que el perfil dice que dejan sus herramientas; con `generic`, nada.
- **La receta de Go, Node y Python de `generic`** pide los stubs con la marca y sus constantes, y en Go
  un centinela del paquete para una función que solo devuelve `error`.

## [0.23.2] - 2026-11-28

### Cambiado

- **La receta de Go no usa `t.Run`** (G1): cada subtest sale en el informe como otro caso con el
  mismo ID, y un escenario es un solo caso. Las filas de una tabla del Gherkin se recorren con un
  bucle dentro del mismo test. Antes la receta pedía el `defer` «también dentro de cada `t.Run`».
- **La receta de Go añade `GOFLAGS=-modcacherw`** (G7): sin él Go deja la caché de módulos de solo
  lectura dentro del worktree, y no se podía retirar.
- **`lictor retire` retira una ejecución que no llegó a empezar**: antes se negaba y pedía un
  `lictor run`, que la habría empezado y gastado.

### Corregido

- **Un worktree a medio borrar ya no se toma por una ejecución que sigue** (G8). Si no se podía
  leer su configuración, contaba como reanudable: `retire` se negaba y proponía un `lictor run`
  que gastaría. Ahora dónde está cada ejecución se lee sin su configuración. Una rota o retirada a
  medias nunca se reanuda: `run` avisa de ella, y con `--branch` sale con 10 y dice qué hacer;
  `status` la cuenta sin fallar. `retire` marca la ejecución antes de borrar nada y con la marca
  termina el retiro a medias. Sin ella, solo borra lo que es de Lictor, y antes mira qué queda. Un
  worktree desenlazado porque se movió el checkout no se toca: se repara con `git worktree repair`.
- **`retire` quita lo que una herramienta dejó de solo lectura en su entorno** (G7), como la caché
  de módulos de Go, devolviendo el permiso de escritura solo dentro de lo suyo. Lo mismo al
  reconstruir el entorno y al barrer los temporales, que antes dejaban restos sin avisar.
- **Un escenario que el driver sellado da en varios casos para el run con 10** (G1), tras dos
  verificaciones seguidas, en vez de gastar todos los intentos de todos los escenarios. El mensaje
  de «varios casos» dice por qué pasa y cómo se arregla.

## [0.23.1] - 2026-11-27

### Cambiado

- **El job «Cadenas: Go y Node» corre con Node 24 y con Node 26**, la LTS de mantenimiento y la
  activa: una receta de la skill fallaba solo con la 24.
- **Lo que solo declara el perfil se rechaza con una sola frase**, «solo lo declara el perfil, y
  ningún proyecto lo escribe», también `oracle`, `driver_exempt_paths`, `status`, `detect` y los
  campos de `verification` que antes daban el error de pydantic en inglés. La lista sale de los
  modelos, así que un campo nuevo del perfil se rechaza igual.
- **Las reglas de las órdenes que nombran una lista tienen su frase sin ella**: sin supresiones,
  sin rutas vedadas, sin verdes, sin nada protegido fuera del driver. Ya no salen «No añadas
  supresiones: ninguna.» ni «Los escenarios ninguno ya funcionan».

### Corregido

- **Un `code_exclude` que excluye todo el código de HEAD** (`*.go`) dejaba la puerta del refactor
  sin nada que mirar, sin aviso. Ahora es ✗ «Rutas de código» en `lictor doctor` y al empezar un
  run, con exit 10. Un proyecto que aún no tiene código ahí queda «no comprobado» en `doctor`, y
  la puerta `L0-alcance` lo juzga sobre el árbol de su primer verde.

## [0.23.0] - 2026-11-27

### Añadido

- **El nivel de prueba, calculado (ADR-0020).** Una función del dominio lee las defensas resueltas
  y dice qué vale un verde: **resultado probado** con todo el oráculo de `python-uv` (impostores de
  stubs, clases de cada fallo, enlace con el escenario e impostor de la interfaz), **básico** con
  menos. Junto al nivel salen los huecos que Lictor sabe calcular, cada uno con su frase: un rojo
  sin clase, el enlace por nombre, un escenario ya cumplido sin prueba, el valor del Gherkin sin
  pesar, un entorno sin hash, ninguna supresión, ningún control que bloquee, nada que lea qué ve
  cada control, un control cuyo plugin el entorno no carga. Lo dicen `lictor doctor` («Nivel de
  prueba», con ⚠ si hay huecos, sin cambiar el código de salida), el arranque del run, `lictor
  status` (también en `--json`) y `report.md` (en «Resumen» y en «Lo que este nivel no
  comprueba»). `run.started` lo guarda como códigos.
- **El perfil `generic@0.1` (`alpha`)**, para cualquier lenguaje que deje un informe JUnit (Go,
  Node, Python sin `uv` o sin `src/`). Nunca se detecta: `lictor init --profile generic`, que dice
  en su salida lo que hay que escribir (`paths`, `acceptance`, `code_paths` y `agent_tools`). Su
  skill trae las recetas de Go, de Node y de Python, con las trampas medidas. Su nivel es básico:
  **un test que no compara nada da un verde**, y la skill pide leer una vez el driver sellado. Lo
  cierra el impostor básico de la 0.24.0.
- **`code_exclude`** en `lictor.json`, con globs (`*_test.go`), para un perfil que no declara
  `code_paths`: los tests unitarios junto al código dejan de ser código para la puerta del refactor
  (`L0-alcance`).
- **«Órdenes del agente» en `lictor doctor`**: avisa de un control que bloquea, o de la
  aceptación, que `agent_tools` no deja ejecutar al agente, o que no tiene orden que darle porque
  su informe `{out}` va como argumento suelto. `doctor` dice además si el perfil no es estable
  («perfil 'generic@0.1' (alpha)»).
- **El job de la CI «Cadenas: Go y Node»**, solo en Linux (Go 1.26, Node 24, `gotestsum` v1.13.0):
  los casos `toolchain`, con un arnés propio y un oráculo que no usa Lictor.

### Cambiado

- **Las defensas, en tres clases.** `suppressions`, `banned_patterns`, `forbidden_paths` y
  `code_paths` de `lictor.json` **se suman** a las del perfil (antes, un `lictor.json` que las
  escribía no cargaba). `verification.prepare` y `acceptance.driver_hints` son **exclusivas**: el
  proyecto las escribe solo si su perfil no las declara. El resto (el oráculo, `survey`, los
  plugins, `refactor_hints`…) sigue siendo solo del perfil. Cambia `config_fingerprint`: un run de
  una versión anterior no se reanuda.
- **`paths`, `acceptance` y `detect` son opcionales en un perfil.** Lo que falte, entre ellos y
  `code_paths`, se nombra de una vez al cargar, con exit 10.
- **La orden del driver pide, en todos los perfiles, stubs que fallan con el «no implementado» del
  lenguaje y nunca devuelven un valor**, y que el driver recoja ese fallo en cada test si en su
  lenguaje para el proceso de tests (un `panic` de Go). Un test cuyo escenario espera un error
  comprueba cuál. Sin impostor de la interfaz, dice que un escenario que el código ya cumple lo
  registra una persona.
- **Un perfil no puede declarar `oracle.impostors` sin `red_kinds`.**

### Corregido

- **Lo que engañaba sin el plugin de `python-uv`:** «Medidas del driver» daba «falla sin una
  aserción del driver» de un test que fallaba por su aserción (ahora, el estado del JUnit); «Tests
  aceptados sin comprobar» decía que se comprobaron todos; «Cambios que ningún control ejecutó»
  decía que el run no movió la rama, cuando sí la movió; «Entorno de verificación listo» sin
  entorno; `doctor` daba por comprobadas las dependencias sin nada que comprobar; el refactor oía
  que pasar menos tests lo descarta, sin un control que los cuente; las órdenes del implementador y
  del refactor decían «No añadas supresiones: .» sin ninguna.
- **Un driver nuevo cuyo informe no tiene caso de ningún escenario** (uno de Go que no compila)
  recibe en el reintento la salida de la aceptación, con el error del compilador. **Con el driver
  sellado, un escenario sin caso** ya no se lee como un test mal nombrado: «la aceptación se cortó
  antes de ejecutar N tests».
- **Un perfil sin marcadores de `detect` se detectaba en cualquier proyecto.**

## [0.22.0] - 2026-11-27

### Añadido

- **El código lee la metadata de su propio paquete en la verificación (F82, ADR-0019).** El
  proyecto sigue sin instalarse, a propósito, pero el plugin que pone `src` en el path registra en
  memoria, dentro de pytest, la distribución que instalarlo dejaría: el nombre, la versión y los
  entry points (menos `pytest11`), leídos del `pyproject.toml` del clon sin ejecutar nada por el
  nuevo módulo del perfil `lictor_metadata.py`. La versión puede ser estática o dinámica en un
  literal (hatch `path`, setuptools `attr` o `file`, flit), normalizada como la escriben los
  backends. Solo se registra si `uv` instalaría el proyecto (`[build-system]`, y `tool.uv.package`
  no es `false`) y si el entorno no tiene ya una distribución con ese nombre; una versión de git no
  se registra. En agentix, `__version__ = version("agentix")` dejaba `unit` con 24 errores de
  recogida y «Los controles pasan en HEAD» en ✗; ahora pasa, con 2652 tests. En pyverifactu, su
  grupo `verifactu_py.certificate_providers` salía vacío sin que nada lo dijera; ahora se ve.
- **«Dependencias de la verificación» dice si la metadata del proyecto está:** ✓ con su nombre, su
  versión y sus grupos; ✓ «sin metadata del proyecto» si no es un paquete (sin `[build-system]`),
  donde tampoco la tendría instalado; o ⚠ con la razón («la versión sale de git») y qué hacer. Es un aviso: un código que no lee su metadata no pierde nada. Un run nuevo repite los
  avisos de esa comprobación al empezar (`run.started` los guarda en `dependencies`).

### Cambiado

- **En `lictor check` de Lictor, su `__version__` deja de ser `0+desconocida`:** es el primer
  proyecto que lee su metadata. Cambia `config_fingerprint`, porque cambia el contenido de
  `verification.files`: un run de una versión anterior no se reanuda.
- **`importlib-metadata` entra en el grupo de desarrollo de Lictor**, solo para que la CI pruebe que
  el backport recibe una distribución de su propia clase. No cambia las dependencias del paquete.

- **La autoverificación de la CI va en dos jobs a la vez: L1, L2 y L4 por un lado y la mutación
  (L5) por otro.** El paso único tardaba 10 min y se cortaba a los 12: en un runner un 20–40 % más
  lento se cortó tres veces en seis runs, siempre durante la mutación y sin dejar su log. Cada
  job tiene su presupuesto (6 y 10 min) y su corte (15 y 18 min el paso, 17 y 20 el job), con la
  regla de AGENTS.md. Los `timeout_s` del `lictor.json` de Lictor quedan por debajo del corte de su
  paso (`coverage`, el de por defecto, 600 s; `mutation`, 900 s), así que un control colgado lo
  corta Lictor, con su log y su veredicto, y `--keep-going` sigue. Un test lo comprueba leyendo
  `ci.yml`. Los dos jobs dicen qué runner les tocó (`lscpu`). No cambia el paquete: solo la CI y
  el `lictor.json` del repositorio, así que un `lictor check` local corta `coverage` a los 600 s.

## [0.21.0] - 2026-11-26

### Cambiado

- **El refactor mejora lo que cambió su escenario (F84).** En la 4a de pyverifactu, 9 de 21
  refactors cambiaron código que su escenario no tocó, y 8 de ellos porque la orden les nombraba la
  complejidad y los clones de todo `src`. Ahora la orden nombra solo las funciones por encima del
  límite con alguna línea que cambió el verde y los clones con algún sitio en esas líneas, y cuenta
  el resto en una línea; los objetivos de calidad se acotan a lo que cambió el escenario. Lo que no
  se puede empeorar sigue siendo de todo el proyecto. Enmienda de la ADR-0010.
- **El informe de complejidad lleva `end_line`** por función: uno sin él no es válido (ADR-0013).
  El checkpoint guarda todos los clones del verde, no solo los 20 que se imprimen (ADR-0014).
- **Las órdenes del agente salen de los controles (F83, ADR-0018).** `agent_commands` desaparece:
  el agente comprueba su trabajo con cada control que bloquea en cada intento (su `agent_run`, o su
  `run` sin el informe) y con la aceptación, así que un control que el proyecto cambia llega al
  agente tal cual. En la 4a de pyverifactu, `lint` leía más que la orden fija del perfil y se
  perdieron un intento y un refactor. La orden dice qué admite Bash por los prefijos de
  `agent_tools` y lista las comprobaciones una por línea. **Incompatible:** un `lictor.json` con
  `agent_commands` sale con exit 10, y también uno que cambia el `run` de un control (o el `adds`
  de `coverage`, o el `run` de `unit` que lee) y hereda el `agent_run` o el `agent_fix` del perfil:
  hay que escribirlos, o `null`.
- **La orden de formatear es el `agent_fix` de `format`,** y solo se da mientras ese control
  bloquea en cada intento: con `format` apagado nadie formatea, y el refactor no cae en
  `L0-alcance` por reescribir ficheros ajenos. Sale de `refactor_hints`.
- **`refactor_of` es obligatorio** en los nodos del refactor: si falta, el run sale con un error
  interno en lugar de comparar con un HEAD que, tras un colateral, es un commit vacío.
- **Un Entonces que no puede leer lo alterado prueba su test si lo lee donde compara el valor del
  escenario (F85, enmienda de la ADR-0016).** En la 4a de pyverifactu, COR-006 fue a la persona como
  `solo_el_valor`: su Entonces parseaba el XML que devuelve el código, y alterado ya no se podía
  leer. Ahora un modo en que el Entonces falla con un error cuenta como cazado si se rompió en la
  sentencia que compara un valor del escenario, o en una que la alimenta (definición y uso). Un
  Entonces así sin ningún valor del escenario es `ilegible`, final y para la persona, en lugar de
  reintentarse con un mensaje falso. Sobre las pasadas medidas, sin falsos probados nuevos: COR-005,
  COR-006, ENR-001, ENR-002 y RES-001 ×2 quedan probados.
- **`menos` sobre un texto** quita el último carácter y, si era un blanco, también el último que no
  lo es: quitar solo el `\n` final no cambiaba lo que lee un test que parsea o limpia el texto.
- **`api.base` sin control `api`** sale con exit 10 al cargar: no compara nada, y una referencia que
  no existe paraba el run igualmente. **Incompatible.**
- **`lictor check --base` sin control `api`** compara igual «Cambios que ningún control ejecutó» y
  dice que la API no se compara, en lugar de saltarse las dos cosas en silencio.
- **Los fallos con el mismo error se agrupan también por su sitio:** dos aserciones distintas con el
  mismo mensaje ya no se juntan en la orden.

### Añadido

- **`L0-alcance`: una puerta del refactor.** Tras `L0-rutas`, descarta el refactor que modifica,
  mueve o borra un fichero de código que ya existía y que su escenario no cambió, salvo el otro lado
  de un clon que la orden le nombra; los ficheros nuevos y los tests unitarios pueden seguir al
  código. El verde se queda, como en cualquier descarte.
- **`agent_fix` en los controles:** la orden con la que el agente deja hecho lo que un control
  comprueba, validada contra `agent_tools` como `agent_run`.
- **`lictor.statement`**, una propiedad de `lictor_outcome`: las sentencias en que se lanzó el fallo
  de un paso, desde la del paso, con lo que alimenta cada una.
- **`code_paths` en el perfil** (`python-uv`: `src/`): dónde está el código, solo del perfil y en la
  huella. Un `lictor.json` que lo declare sale con exit 10, y también uno cuyo `paths.writable` no
  alcance ninguna de esas rutas, porque la puerta no comprobaría nada.

### Corregido

- **`lictor.frame` y `lictor.origin` ya no toman por del proyecto una ruta relativa,** como la que da
  un módulo compilado de su fuente (`src/lxml/parser.pxi`): un `NotImplementedError` de una
  extensión así podía contar como el rojo de un stub.
- **Al reanudar un run, el progreso ya no repite el ⚠ de la API** de lo que se rompió antes de la
  pausa, y los totales cuentan también lo de antes.
- **El final de un run no se rompe si git falla** al leer «Cambios que ningún control ejecutó»: el
  informe da la razón.

## [0.20.0] - 2026-11-25

Lo que la 0.19.0 dejó a medias y la repetición de la fase 4a de pyverifactu necesita para leerse:
qué rompió el trabajo entero y qué cambió sin que ningún control lo ejecutara. Medido en los clones
de la 0.19.0 antes de diseñar, revisado por Fable con sus hallazgos de peso comprobados
ejecutándolos (`.audits/qa/0-19-1/`). `lictor.json` gana un campo (`api.base`) y el diario un
evento: un run a medias no se reanuda.

### Añadido

- **`api.base`: la base de la API pública es la rama a la que se integra.** Con `"api": {"base":
  "origin/main"}`, cada run compara la API con el punto en que HEAD salió de esa rama
  (`merge-base`), no con su propio arranque: la segunda tanda de un trabajo ve lo que rompió la
  primera. Sin el campo, como antes. `lictor check` la usa sin `--base`, y `--base` compara también
  desde el punto en que lo verificado se separó de esa referencia. Entra en la huella de la
  configuración.
- **«La API frente a su base», en `doctor` y al arrancar un run.** Con `api.base`, compara HEAD con
  ella antes del primer intento: una referencia que no existe o sin antepasado común (un clon
  superficial: trae más historia) es ✗ del proyecto; con `api` en `block`, una rotura que HEAD ya
  tiene y nadie aceptó también, porque cada intento fallaría haga lo que haga el agente; en
  `measure` es un aviso. Lo que ya estaba roto queda en `run.started` (`api_start`), y el progreso
  solo avisa (⚠) de lo que un verde rompe de nuevo.
- **«Cambios que ningún control ejecutó».** Al terminar un run que movió su rama, `report.md` lista
  lo que cambió desde su arranque que ningún control ejecuta, con la regla del contrato de arranque
  sobre el árbol final: tests que ningún control ejecuta o que solo ejecuta `lictor check`, ficheros
  que importan el código y ningún control lee, Python fuera del código que nadie lee, lo que no es
  Python, y los borrados aparte. Un test que un control nombra y del que su JUnit no tiene ningún
  caso (un `-m "not integration"`) cuenta como no ejecutado: en la fase 4a eran tres ficheros de
  `tests/integration` que el arranque daba por cubiertos. `lictor check` con base dice lo mismo
  desde ella. Son hechos: no bloquean ni cambian el código de salida.

### Cambiado

- **`lictor check` dice por qué falla cada control**, bloquee o mida: bajo su línea, la razón (los
  nombres rotos de la API, las funciones complejas, los casos fallidos) y dónde está entera
  (`.lictor/check/<id>.error.txt`; la de la API, con todas sus roturas). Ya no repite al final el
  primer fallo.
- **Los fallos iguales se cuentan una vez.** El error que lee el agente, y el de «Los controles
  pasan en HEAD», agrupan los casos con el mismo mensaje y la misma última línea del detalle: «24
  casos con el mismo error», con todos los nombres que quepan y la causa
  (`PackageNotFoundError`). Antes, 24 veces «collection failure» y la causa fuera del límite.
- **El veredicto de `api` da solo los hechos.** La frase de `LICTOR: SPEC_CONFLICT` sale de él: el
  implementador la oye en sus medidas, y solo cuando `api` bloquea; que una rotura aceptada se
  apunta en `api.accepted` lo lee la persona en `check`, no el agente.
- **«Los controles pasan en HEAD» no ejecuta `api` cuando hay `api.base`**: lo compara «La API
  frente a su base», una sola vez.

## [0.19.0] - 2026-11-25

Lo que estorbó llevar la fase 4a de pyverifactu a su repositorio (PR #1 de verifactu-py) y lo que
sale al pasar `doctor` por otros proyectos reales (agentix, bookwright, local-llm-bench). Medido en
clones de los cuatro antes de diseñar, revisado por Fable con sus hallazgos comprobados
ejecutándolos (`.audits/qa/0-19-0/`). Cambia el perfil (dos controles nuevos) y `lictor.json` (dos
campos nuevos): un run a medias no se reanuda.

### Añadido

- **Reglas del proyecto (`conventions`, F79).** `lictor.json` acepta `conventions.text`: las reglas
  de código del proyecto (idioma, bibliotecas, capas…), hasta 4000 caracteres. Llegan a los
  agentes del driver, del implementador y del refactor como «Reglas del proyecto», con un orden fijo
  para cuando chocan: las reglas de Lictor > los valores del escenario > `hints` > `conventions` >
  `refactor_hints`. Al driver se le dice que los nombres del código siguen esas reglas, no el idioma
  del Gherkin. `lictor doctor` avisa (⚠) de cada `AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md` o
  `.github/copilot-instructions.md` de HEAD sin revisar o que cambió desde la revisión, por hash de
  contenido. `lictor conventions` enseña las reglas y el estado de cada fichero, y
  `lictor conventions --reviewed` los da por revisados. La skill extrae con la persona solo las
  reglas de código. `report.md` las imprime y dice que no se verifican.
- **Control `api` (L1, `measure`; ADR-0017, F80).** Mide la API pública alcanzable desde los
  módulos públicos de `src` (reexportes, `__all__`, herencia, constantes, campos, miembros de
  `Enum`, y de cada invocable sus parámetros y si es `async`) con `python_uv/lictor_api.py`, sin
  dependencias, y la compara con el commit en que empezó el run. Mover una definición y
  reexportarla no es rotura. En `block` el intento falla nombrando lo roto; en `measure` el
  implementador oye una frase fija y el verde que rompe algo sale con ⚠. En pyverifactu da
  exactamente lo que rompió la fase 4a: 4 símbolos eliminados y `register` sin `--blockchain`.
  `api.accepted` en `lictor.json` acepta roturas por nombre. `report.md` tiene «API pública», con
  dónde se cita cada nombre roto fuera de `paths.writable`; `lictor check --base <rev>` compara.
- **Control `format` (L1, `block`, F75):** `uv run ruff format --check src`, y
  `uv run ruff format src` el primero de `agent_commands`. Un proyecto que no lo usa escribe
  `{"id": "format", "enabled": false}`.
- **«Los controles pasan en HEAD».** `doctor` y un run nuevo ejecutan una vez en HEAD los
  controles que bloquean, antes de ningún agente: lo que falla ahí es del proyecto (✗, 10), con su
  error y dónde está su salida. En agentix lo da `unit` (el paquete lee su propia metadata y no está
  instalado en el entorno de verificación, F82); en pyverifactu antes del arreglo, `format`.
  Un control cuyo programa no se encuentra no se ejecuta ahí: ya lo dice «Comandos de
  verificación», como de la máquina (40).
- **La CI del proyecto frente a los controles (F76).** `doctor` y un run nuevo leen
  `.github/workflows/` y `.pre-commit-config.yaml` (con PyYAML) y avisan, con fichero y línea, de lo
  que la CI comprueba con `pytest`, `ruff check`, `ruff format` o `mypy` y ningún control hace, o
  hace en menos ficheros. Un paso se acepta en `blind_spots.accepted` como `"fichero: comando"`.
- **`lictor retire` guarda la evidencia (F56)**: `journal.jsonl`, `report.md` y `runs/` del run van
  a `.lictor/retired/<nombre>-<run>/` del checkout antes de retirar el worktree, con
  `retention.keep_retired` (10). Si no se puede copiar, no se toca nada y sale con 40.
- **La duración del rojo (F52).** `driver.sealed`, `driver.rejected`, `driver.checked` y
  `driver.measured` llevan `duration_ms` y `phases` (rojo, stubs, interfaz, Gherkin: ejecuciones y
  duración). La línea del sello lo dice, y `report.md` suma el rojo y tiene «Comprobaciones del
  rojo».

### Cambiado

- **El `pythonpath` del proyecto vuelve, al final del path (F77).** `lictor_project_path` lo lee
  del fichero que pytest eligió y lo añade tras `src`, detrás de las dependencias: en agentix
  recogía 13 ficheros menos de `tests/unit`. En pytest 7/8 bloquea el plugin `python_path`, que
  fallaba sin fichero de configuración antes de la 8.1.
- **Los plugins se marcan para reescribir antes de importarse (F81)**, como hace pytest con los
  suyos: con xdist y `filterwarnings = ["error"]` la suite no arrancaba.
- **`--cov` ya no ciega la inspección (F78):** se lee como opción de valor opcional sobre `addopts`
  y el comando. En bookwright salen los 1052 tests que tapaba. Dos casos nuevos dan 10 (✗ en
  «Dependencias de la verificación»): un `--cov` al final de `addopts`, que se come la ruta del
  comando, y un `--cov` en `addopts` con un mínimo de cobertura, con el que la aceptación nunca
  pasaría.
- **`.lictor/` lleva su propio `.gitignore` con `*` (F53):** `run` ya no avisa de su propio
  cerrojo como cambio sin confirmar, y `git worktree remove` acepta el worktree.
- El refactor se descarta en `L0-regresión` si rompe algo de la API pública que su verde no rompía.
- Nueva dependencia: `PyYAML`.

## [0.18.0] - 2026-11-25

Un escenario cuyo resultado es un objeto se prueba, y el Entonces tiene que leer el valor de su
escenario (enmienda de los objetos de valor de la ADR-0011, y ADR-0016). En los 317 escenarios de
las pasadas, juzgados como si fueran nuevos, el impostor probaba 284; ahora prueba 307. De los
otros, 9 van a la persona con un mensaje cierto en lugar de reintentarse con uno falso, y uno
(VER-005), que recibe un valor del escenario y no lo usa, se rechaza diciéndolo. Ningún test
correcto se rechaza.

### Añadido

- **El impostor de la interfaz altera objetos de valor** (F62): una dataclass, un `NamedTuple`, un
  modelo de pydantic v2, una clase de attrs y un miembro de un `Enum` que no sea `Flag`. Todos los
  campos a la vez, en una copia de la misma clase construida sin ejecutar su código. Lo que vuelve
  a la interfaz vuelve real, también un objeto mutable que el driver no ha tocado.
- **Una excepción que solo provocó un valor alterado no prueba nada**: `provocada`, final. El
  impostor numera las llamadas del driver y dice cuáles lanzaron en el control y cuáles tragó o
  sustituyó en cada modo.
- **El impostor del Gherkin** (`python_uv/lictor_gherkin.py`, ADR-0016). Un Entonces que recibe
  un valor del escenario y no lo lee nunca (un hecho de su bytecode, sin más ejecuciones) se
  rechaza como `ignora_el_valor`, con reintento, diciendo el paso y el valor. Un test que la
  interfaz no prueba pero que lee cada valor de su escenario (un fichero, la salida de una orden,
  lo que recibió un doble) va a la persona como `solo_el_valor`, final, con dónde lo lee y sin
  invitar a registrarlo. Solo corre sobre lo que la interfaz no prueba.
- **Las medidas del driver dicen qué pesó en cada veredicto**: `interface`, `provoked` y `gherkin`
  en `lictor.driver.measured.v1`, y una columna «Gherkin» en «Medidas del driver» de `report.md`.

### Cambiado

- `interface_impostor` del perfil tiene `gherkin`, la variable del impostor del Gherkin
  (`LICTOR_GHERKIN` en `python-uv`), y `lictor_gherkin` está en sus `plugins` y `files`.
- Un test cuyo resultado es una clase que no es de valor, o `[0]` de una lista de uno, y que lee el
  valor de su escenario, ya no se reintenta con un mensaje que no puede cumplir: va a la persona.
- En los stubs, `solo_el_valor` se rechaza como `a_traves` (`sin_codigo`), y `provocada` con su
  propio mensaje.

## [0.17.0] - 2026-11-24

El impostor de la interfaz en código adoptado (ADR-0011, enmienda de las corrutinas y las
librerías). En `pyverifactu`, de 51 escenarios que el código ya cumpliera, el impostor probaba 7 y
a 38 les decía en falso que no llamaban a la interfaz; ahora prueba 22, y de los que no puede probar
dice por qué. En los 254 escenarios síncronos de las otras pasadas no cambia ningún veredicto.

### Añadido

- **El impostor de la interfaz envuelve las corrutinas** (F69). Una API `async` que el código ya
  cumple se prueba como una síncrona: el resultado se altera al terminar el `await`. El llamador es
  quien crea la corrutina (`asyncio.run(f())`, `gather`, `create_task`), no el bucle que la avanza, y
  una corrutina que nunca se espera no cuenta como llamada.
- **Un test que solo ejecuta una orden a través de una librería tiene su desenlace, `a_traves`**
  (F74). Si el proyecto llama a la interfaz después de que el driver entrara en él por una librería
  (typer guarda la orden antes de que el impostor la envuelva), el impostor no puede alterar nada:
  el rechazo es final al primer intento, sin gastar el segundo, y la persona lee por qué librería
  pasó y cómo registrarlo. En los stubs, un test así se rechaza.
- **Las medidas del driver dicen qué llegó a la interfaz por una librería**: `via`, `handed` y
  `libraries` en `lictor.driver.measured.v1`, y una columna en «Medidas del driver» de `report.md`.

### Cambiado

- **Lo que el driver devuelve a la interfaz vuelve a ser el valor real.** Un Entonces que pedía una
  huella y se la pasaba a la interfaz recibía la huella alterada, y un test correcto acababa en
  `no_aserta`. Solo para valores inmutables: una lista que el driver cambió es suya.
- **Una función que el driver le pasa a una librería** (`pytest.raises(E, f, x)`, `anyio.run(f)`)
  sigue en `no_llama`, reintentable, pero el mensaje dice qué librería la llama y que la llame desde
  el paso.

### Corregido

- **Los módulos del perfil `python-uv` cargan con Python 3.9.** `lictor_impostor.py`,
  `lictor_outcome.py` y `lictor_complexity.py` no se podían importar con 3.9, así que en un proyecto
  con 3.9 la aceptación no arrancaba y el control `complexity` fallaba. Una prueba lo comprueba con
  la gramática de 3.9 y, donde hay un 3.9 instalado, importándolos.

## [0.16.0] - 2026-11-23

El contrato de arranque (ADR-0015): antes del primer run, `lictor doctor` dice lo que falta y lo que
los controles no ven. En `pyverifactu`, lo que vio a mano la revisión de la fase 4a lo dice ahora
`doctor`, más dos cosas que la pasada no vio.

### Añadido

- **`doctor` y cada run nuevo comprueban las dependencias de la verificación** (F66). La aceptación
  del perfil `python-uv` necesita `pytest-bdd`: sin él, el run se paraba en el rojo o en `L0-rutas`
  después de gastar la llamada del driver. Y cada programa que un control lanza con `uv run` tiene
  que estar en el entorno: un `ruff` fuera del lock hacía fallar `lint` en cada intento, y un
  `pytest` fuera del lock usaba el de la máquina, con otro intérprete.
- **«Lo que los controles no ven»** (F67, F70), en `doctor`, al empezar cada run y en `report.md`:
  tests que ningún control ejecuta, tests que solo ejecuta `lictor check`, tests o ficheros que
  carga el run y que el agente no puede cambiar (un `conftest.py` que importa el código, con los
  nombres que importa), y código que usa el proyecto y que ningún control lee. Lo lee un módulo del
  perfil (`lictor_survey.py`) sin importar ni ejecutar nada del proyecto; cuando no se puede saber qué
  ejecuta un control, lo dice en lugar de avisar en falso. No para nada.
- **`blind_spots.accepted` en `lictor.json`**: las rutas que la persona acepta que no se vean. Sus
  avisos solo se cuentan.
- **La skill de `python-uv` explica cómo adoptar un proyecto con código**, aviso por aviso.

### Cambiado

- **`lictor doctor` y `lictor run` salen con 10 cuando falta una dependencia de la verificación.**
  El código no es nuevo (es del proyecto), pero un proyecto así antes pasaba `doctor` con 0 y el run
  fallaba más tarde.

## [0.15.1] - 2026-11-23

La 0.15.0 no llegó a publicarse: la suite completa, que la publicación exige antes de subir nada, se
cortó dos veces en macOS a los 90 minutos sin ningún test fallado. Esta versión publica lo mismo que
la 0.15.0 (su sección, más abajo, dice qué cambia) con la suite completa arreglada.

### Corregido

- **La suite completa vuelve a repartir los `repro` entre los procesos.** Con el reparto por defecto
  de pytest-xdist cada proceso empieza con un bloque de tests seguidos, y los `repro` se recogen los
  primeros: cuando crecieron los tests unitarios, el bloque del primer proceso los abarcó todos, y en
  macOS se ejecutaban uno detrás de otro mientras los otros dos procesos esperaban. En diez días el
  trabajo pasó de 36 a más de 90 minutos. Ahora corre con `--dist worksteal`, y la suite completa
  tiene su propio `Presupuesto`, que avisa de un trabajo de más de 60 minutos: faltaba, y por eso no
  avisó nada.

## [0.15.0] - 2026-11-22 [NO PUBLICADA]

Lo que la primera adopción de un proyecto real (pyverifactu, 45 escenarios) mostró que fallaba: un
stub en `__init__` rechazaba el driver entero, y el refactor se descartaba por subir una o dos líneas
sin cubrir que no podía ver o por juntar supresiones que ya había. En la tanda siguiente, de cinco
refactors no se descartó ninguno (antes, 5 de 16): todos midieron con la medida nueva y dos
corrigieron a mitad una subida de cobertura.

### Corregido

- **Un stub en `__init__` ya no rechaza el driver entero** (F68, enmienda de la ADR-0012). Los
  impostores de stubs ponían `True` o un doble donde el stub lanzaba `NotImplementedError`, y un
  `__init__` que devuelve algo distinto de None lanza `TypeError` al construir el objeto: ningún
  test llegaba a su Entonces. Ahora cada constante pasa por `lictor_doubles.stub()`, que en un
  `__init__` devuelve None. En la primera pasada de adopción el agente había renunciado a las
  clases para esquivarlo.

- **El refactor sabe cuánto dejaba sin cubrir el verde** (F71, enmienda de la ADR-0010). En la
  primera adopción de un proyecto, 4 de 16 refactors se descartaron por una o dos líneas o ramas sin
  cubrir de más, sin poder verlo. El prompt da ahora las del verde y qué hacer si suben, y
  `python-uv` mide con `lictor_coverage.py`, que cuenta como Lictor y dice en qué funciones sube.
  La guarda no cambia.
- **Mover o juntar supresiones ya no descarta** (F72). `L0-supresiones` exige, al implementador y al
  refactor, que las supresiones de lo añadido quepan en las de lo quitado, por su texto exacto: un
  refactor que juntó tres `# noqa` en uno se descartaba. El driver fresco sigue igual.

### Al actualizar desde la 0.14.0

- **Un run empezado con la 0.14.0 no se reanuda:** cambian las constantes del perfil, el
  `agent_run` de `coverage`, una regla de `agent_tools` y dos ficheros del entorno de verificación,
  que entran en la huella. Empieza uno nuevo con `lictor run --new`.
- **Un `lictor.json` que reescribe el `agent_run` de `coverage`** sigue con su orden, que no cuenta
  las ramas ni compara con el verde: pásala al módulo, por ejemplo
  `"uv run python -I -B {lictor_files}/lictor_coverage.py tests/unit -q"`.

## [0.14.0] - 2026-11-21

Un control de duplicación que mide en cada verificación sin bloquear, dice al refactor qué clones
dejó su verde y le impide dejar más código repetido (ADR-0014, F65). En tres pasadas de la calculadora acaba
sin ningún clon, y los dos que aparecieron los quitó el refactor a la primera.

### Al actualizar desde la 0.13.0

- **Un run empezado con la 0.13.0 no se reanuda:** el perfil cambia (un control, un fichero en el
  entorno de verificación, una regla de `agent_tools` y `refactor_hints`) y entra en la huella.
  Empieza uno nuevo con `lictor run --new`.

### Añadido

- **Control `duplication` en `python-uv`** (L1, `measure`). Lo mide un módulo del perfil,
  `lictor_duplication.py`, que lee `src` sin importarlo ni ejecutarlo y vale con Python 3.9 o
  posterior: no hay dependencia nueva. Un clon es un trozo de 50 tokens o más que se repite en dos
  sitios, con los nombres y los literales cambiados de forma coherente dentro de cada función; no
  cuentan los comentarios, el formato, las importaciones, las firmas, los docstrings ni las tablas
  (entradas de un `dict`, listas de campos o de argumentos). `report: "duplication"` es nuevo en
  `lictor.json`.
- **El refactor recibe los clones que dejó su verde**, estén en el fichero que estén, primero los de
  los ficheros que cambió el escenario, con los tokens en clones que no puede superar, o que no hay
  ninguno, y una orden para medirlo él.
- **`verify.finished` guarda `duplication`** (`clones`, `in_clones`, `code_tokens`), y `report.md`
  y `lictor check` lo dicen en una frase («2 clones, 250 de 1800 tokens en clones»).

### Cambiado

- **Un refactor que deja más tokens en clones que su verde se descarta** en `L0-regresión`. Ni el
  formato ni cambiar el nombre de una variable dentro de una función mueven el número.
- **`refactor_hints` pide compartir un recorrido repetido** (que una parte use el resultado de la
  otra, o una base común) en lugar de extraer trozos sueltos.
- **Con `mode: block`, el implementador sabe que no puede haber código repetido** y cómo medirlo.
- **El refactor mide la complejidad con la orden sola, antes de editar y al terminar.** En la
  pasada de la 0.13.0, dos refactors la encadenaron con `&&` tras la aceptación, que falla con
  escenarios pendientes, y no llegó a ejecutarse. Con la línea nueva, en dos pasadas más, ninguno la
  encadenó y 6 de los 7 aplicados midieron antes y después.

## [0.13.0] - 2026-11-21

Un control de complejidad que mide en cada verificación sin bloquear, dice al refactor qué
funciones dejó su verde por encima del límite y le impide dejar más (ADR-0013, F60).

### Al actualizar desde la 0.12.0

- **Un run empezado con la 0.12.0 no se reanuda:** el perfil cambia (un control, un fichero en el
  entorno de verificación, una regla de `agent_tools` y `refactor_hints`) y entra en la huella.
  Empieza uno nuevo con `lictor run --new`.

### Añadido

- **Control `complexity` en `python-uv`** (L1, `measure`, `limit: 10`). Lo mide un módulo del
  perfil, `lictor_complexity.py`, que lee `src` sin importarlo ni ejecutarlo: no hay dependencia
  nueva y existe en todo proyecto. La definición es fija y está en `refactor_hints`: 1, más cada
  `if`, `elif`, ternario, `for`, `while`, `except`, `case` (salvo un `case _` final), `for` o `if`
  de una comprensión y operando de un `and`/`or` tras el primero; las funciones anidadas cuentan
  aparte. Da lo mismo que radon y lizard en el código de las pasadas, y más que ruff `C901`, que no
  cuenta `and`/`or` ni ternarios. `report: "complexity"` y `limit` (el máximo por función, que un
  proyecto cambia por `id`) son nuevos en `lictor.json`.
- **El refactor recibe las funciones que su verde dejó por encima del límite**, estén en el fichero
  que estén, con su valor, o que no hay ninguna, y una orden para medirlo él
  (`{lictor_files}`, una copia del módulo fuera del proyecto durante la llamada).
- **`verify.finished` guarda `complexity`** (`limit`, `over`, `excess`, `peak`), y `report.md` y
  `lictor check` lo dicen en una frase («1 función supera 10 (la peor, 12)»).

### Cambiado

- **Un refactor que deja más complejidad por encima del límite que su verde se descarta** en
  `L0-regresión`: ni la suma de lo que superan el límite ni lo que lo supera la peor función pueden
  subir. Mejorar sin llegar al límite se acepta.
- **El prompt del refactor ya no dice «tienes un solo intento»:** dice qué descarta un refactor y
  que un descarte no le cuesta nada al escenario. El motivo de `L0-regresión` pasa a «El refactor
  deja peor que el verde lo que miden los controles».
- **Con `mode: block`, el implementador recibe el límite y la orden para medirlo.**

## [0.12.0] - 2026-11-21

Los impostores de stubs exigen una aserción de un Entonces, con dos dobles que dejan llegar al test
a ella (ADR-0012). El impostor de la interfaz altera fechas. Cambian veredictos y mensajes.

### Al actualizar desde la 0.11.0

- **Un run empezado con la 0.11.0 no se reanuda:** el perfil y sus plugins cambian y entran en la
  huella. Empieza uno nuevo con `lictor run --new`.

### Cambiado

- **Un test pendiente nuevo se acepta solo si alguna constante le hace fallar una aserción del
  driver en un Entonces.** Antes bastaba con que fallara de cualquier forma, y un test sin `assert`
  que leía `.total` de lo que devolvía un stub se sellaba (falla con `None` por `AttributeError`).
- **Dos dobles se añaden a `None` y `True`** (`python_uv/lictor_doubles.py`): a un atributo, un
  índice, una llamada o una operación responden con otro doble, y no son iguales a nada. `ONE` es
  verdadero y se itera una vez; `EMPTY` es falso y vacío. Son finitos: pasado cierto nivel, o
  demasiadas operaciones en un test, lanzan su propio error. En 347 tests pendientes de 37 drivers
  reales, sin ellos la regla nueva rechazaba 9 correctos; con ellos, ninguno.
- **Un test que no depende de lo que devuelven los stubs lo juzga el impostor de la interfaz**,
  sobre el árbol con los stubs en `return None` y sin envolverlos. Es el de una orden llamada desde
  un Dado (F64), que antes rechazaba el driver con un mensaje que empujaba a comprobar tipos en los
  Dados. Va también ahí un test que pasa con `None` y con `True`, que ningún doble distingue de
  `r in (None, True)`. Si la interfaz no encuentra nada que alterar, se acepta y se anota
  (`stub_unchecked` en `driver.sealed`, «Tests aceptados sin comprobar» en `report.md`).
- **Los mensajes de rechazo nombran cada test** y dicen qué pasó: una aserción fuera del Entonces,
  un valor con el que pasa, o el error que no le deja llegar a su aserción, con su paso y su línea.
  Ninguno pide comprobaciones en los Dados.
- **Formas correctas que ahora se rechazan, y se pueden reescribir:** convertir lo que devuelve la
  interfaz a otro tipo (`Decimal()`, `asdict`, `json.dumps`, una expresión regular), `x not in r`
  y desempaquetar el resultado. Al agotarse los intentos, el mensaje se lo dice a la persona.
- **Una ejecución de una constante que se cae no cuenta**, en lugar de rechazar el driver. Si se
  caen todas, sí lo rechaza.
- **El impostor de la interfaz altera fechas**, un día más o menos (parte de F62). Un escenario
  que ya se cumplía y cuyo Entonces compara una fecha deja de ir a la persona.
- **`oracle.impostors.replacements`** pasa a una lista de `{code, name, double}`, y la variable del
  impostor de la interfaz lleva `stubs`.
- **`lictor.driver.measured.v1`**: la medida de cada stub lleva su desenlace, lo que dijo la
  interfaz y el veredicto, en lugar de `rule_c`.

## [0.11.0] - 2026-11-20

El impostor de la interfaz altera las colecciones con elementos de su forma y por el principio
(enmienda de las colecciones de la ADR-0011). Cambian veredictos y el mensaje de `no_aserta`.

### Al actualizar desde la 0.10.0

- **Un run empezado con la 0.10.0 no se reanuda:** los plugins del perfil cambian y entran en la
  huella. Empieza uno nuevo con `lictor run --new`.

### Cambiado

- **Una lista o tupla cambia por el principio, con un elemento de su forma.** En `mas` se antepone
  el último, alterado si es un número, un texto o una colección; en `menos` se quita el primero. Un
  diccionario gana en `mas` una clave con un valor así. Antes el centinela entraba en la lista: un
  test correcto que leía un atributo de cada elemento fallaba por un error (`no_aserta`), y uno que
  leía el primero sobrevivía. En la biblioteca, los probados pasan de 136 a 162 de 187, los
  `no_aserta` de 13 a 1 y los que sobreviven de 14 a 0.
- **`x[-1]` ya no se prueba** con una lista de números o textos: `menos` quita el primero. Es un
  límite conocido, como el primer elemento de una lista de uno.
- **El mensaje de `no_aserta` dice qué pasó:** la excepción, el paso, el fichero y la línea, y el
  modo, y que el otro valor lo pone Lictor y el test no debe tratarlo aparte. Con solo el fichero,
  el agente real movía sus pasos fuera de él en vez de arreglar el test.
- **El centinela se llama `AlteredByLictor`**, para que un error que tropieza con él diga de dónde
  viene.

### Añadido

- **`lictor.line`**, la línea del último frame del fallo dentro del proyecto, en `lictor_outcome`.

## [0.10.0] - 2026-11-20

El impostor de la interfaz aplica la regla B (enmienda de la ADR-0011): solo un Entonces prueba que
un test comprueba lo que devuelve la interfaz. Cambian veredictos y mensajes al agente.

### Al actualizar desde la 0.9.0

- **Un run empezado con la 0.9.0 no se reanuda:** el plugin y las instrucciones del driver del
  perfil cambian y entran en la huella. Empieza uno nuevo con `lictor run --new`.

### Cambiado

- **Solo prueba una aserción de un Entonces**, o el `ImpostorError` en un Cuando o un Entonces. Una
  aserción de un Dado ya no prueba un escenario «ya se cumplía»: en la biblioteca, 13 de 33
  probados lo eran así sin mirar su Entonces (F63).
- **Lo que devuelve un Dado, un fixture o el código fuera de un paso no se altera.** Lictor pasa al
  plugin los pasos que altera (`steps`, sin valor por defecto) y comprueba que lo haya cumplido: un
  modo que alteró un Dado no prueba nada.
- **`sin_alterar` es exacto:** nada alterable desde el Cuando, o solo el `None` de una orden. Es
  final, con exit 10 a la primera si ningún otro escenario se puede arreglar. Antes el `None` de un
  Dado lo escondía y el test «sobrevivía», con un mensaje falso y un reintento en balde.
- **Mensajes al agente:**
  - `fuera_del_entonces`, nuevo y reintentable, dice en qué paso falló la aserción y que la
    comprobación va en un Entonces, también la de un error.
  - `no_llama` distingue al test que solo llama a la interfaz desde un Dado.
  - `sin_alterar` solo pide no cambiar ese test. Por qué no se pudo comprobar va a la persona, en el
    rechazo final o en el último intento, y la línea final ya no dice que el test esté mal.
- **Instrucciones del driver de `python-uv`:** los Dados solo preparan, el resultado lo obtienen el
  Cuando o el Entonces, y la comprobación va en un Entonces.
- **`lictor.driver.measured.v1`** ya no mide B, que es la regla: guarda por escenario lo que probó
  la interfaz (`outcome`), las llamadas y alteraciones por paso y el paso que falla. C sigue
  medido y sin aplicarse. `report.md` lo muestra en «Medidas del driver».

### Añadido

- **`lictor.interface.altered_none`**, los resultados alterados que eran `None`.

### Quitado

- **`lictor.interface.alterable.<paso>`** y los campos `rule_b`, `today`, `alterable` y `caught` de
  las medidas.

## [0.9.0] - 2026-11-19

Lictor anota como hechos lo que solo sacaba la sonda de la pasada de la biblioteca, y mide con
ellos lo que dirían las reglas que vienen (fase 2b, paso A). No cambia ningún veredicto ni ningún
mensaje al agente, pero añade un evento y propiedades del perfil, así que sube la versión menor.

### Al actualizar desde la 0.8.0

- **Un run empezado con la 0.8.0 no se reanuda:** los plugins del perfil cambian y entran en la
  huella. Empieza uno nuevo con `lictor run --new`.

### Añadido

- **El paso en que falla cada test.** `lictor_outcome` anota `lictor.step` (`given`, `when` o
  `then`, con «Y» y «Pero» resueltos) en toda ejecución de la aceptación, `pytest.fail` incluido.
  Un `xfail` lanzado en un paso no cuenta.
- **Las llamadas a la interfaz por paso.** `lictor_impostor` anota también
  `lictor.interface.calls.<paso>` y `lictor.interface.altered.<paso>`, y en el control
  `lictor.interface.alterable.<paso>`: lo que los dos modos podrían alterar, sin alterarlo. Un valor
  cuya propia aritmética lanza no cuenta como alterable y no rompe el control.
- **`lictor.driver.measured.v1`**, una vez por rojo de un driver nuevo, antes de sellarlo o de
  rechazarlo: cómo falló cada pendiente en el rojo, cómo le fue con cada constante de los
  impostores de stubs y qué haría con él la regla C (una aserción del driver en un Entonces), y lo
  que vio el impostor de la interfaz paso a paso con lo que diría la regla B (una aserción de un
  Entonces, o su error desde el Cuando). `report.md` lo muestra en «Medidas del driver».

## [0.8.0] - 2026-11-19

Un escenario nuevo que el código ya cumple se prueba con un impostor de la interfaz, en lugar de
pedir un registro a mano (ADR-0011, F58). Cambia lo que hace un run, así que sube la versión menor.

### Al actualizar desde la 0.7.1

- **Un run empezado con la 0.7.1 no se reanuda.** El perfil `python-uv@0.2` declara
  `oracle.interface_impostor`, un plugin más y `LICTOR_*` en `reserved`, que entran en la huella:
  la reanudación sale con 10. Empieza uno nuevo con `lictor run --new`.
- **Un `lictor.json` no puede fijar ni heredar una variable `LICTOR_*`:** son del perfil.

### Añadido

- **El impostor de la interfaz.** Con un driver nuevo, un escenario nuevo que ya pasa se prueba
  antes de rechazar el driver: el plugin `lictor_impostor` del perfil altera lo que la interfaz
  devuelve al driver (el número + 1 y − 1, el booleano al contrario, un texto o una colección con
  un elemento de más o de menos, la excepción tragada o cambiada por otra). Si en los dos modos el
  test falla por una aserción suya, el código ya cumplía el escenario: queda en verde sin llamar al
  agente y sin registro a mano, en un commit vacío con `Lictor-Collateral` y `Lictor-Proof:
  interfaz`. La aceptación corre tres veces más, solo cuando hay escenarios nuevos que pasan.
- `report.md` tiene una sección «Ya se cumplían» y marca esos escenarios «verde (ya se cumplía)»;
  `lictor status` y el progreso del run los cuentan aparte (`--json`: `greens.already_met`).
- `driver.sealed` lleva `already_met` y `stub_impostors` (cuántos stubs sustituyeron los
  impostores; 0 si no había ninguno y no se ejecutaron).

### Cambiado

- **El rechazo `sin_prueba` dice lo que vio el impostor:** que el test no llama a la interfaz, que
  sigue pasando con otro valor, que falla pero no por una aserción suya, o que lo que devuelve no
  se puede alterar. Ya no afirma que el test «pasa sin llegar a la interfaz» ni pide que falle
  mientras la interfaz no esté implementada. Cuando ningún reintento puede cambiarlo (un objeto que
  no se altera, una ejecución del impostor que cae), para con exit 10 a la primera y pide decidir
  con `lictor register`, en lugar de gastar el resto de intentos del driver.
- **Los impostores de stubs no se dan por superados sin stubs.** En un proyecto con código no había
  nada que sustituir y la comprobación pasaba sin probar nada; ahora no se ejecutan y el sello lo
  dice. Un test que falla por `NotImplementedError` sin ningún stub que sustituir se rechaza.
- El prompt del driver ya no dice que cada test tiene que fallar: si el código ya cumple el
  escenario, el test pasa y Lictor lo comprueba. Pide los valores del Gherkin, nunca de ejecutar el
  código.

### Limitaciones conocidas

- El impostor prueba que el test mira el resultado, no que lo compare con el valor del escenario:
  un driver que copia en el assert lo que devuelve el código lo supera aunque ese valor esté mal.

## [0.7.1] - 2026-11-19

Un arreglo de la 0.7.0: la guarda del refactor descartaba los refactors que solo quitaban código
cubierto. Sin campos nuevos en `lictor.json`, así que sube el parche.

### Corregido

- **`L0-regresión` ya no descarta un refactor que solo quita código cubierto.** La 0.7.0 comparaba
  el porcentaje de cobertura con el del verde, y quitar código que los tests ya ejecutaban lo baja
  aunque quede sin probar exactamente lo mismo: un refactor que simplificaba se descartaba por una
  décima. Ahora se compara lo que queda sin probar, en número: no más líneas ni ramas sin cubrir
  que el verde, y, para un control de mutación, no más mutantes probados sin matar. El prompt del
  refactor lo dice así, y el error nombra cuántas quedan sin cubrir en lugar del porcentaje.
- Un run de la 0.7.0 que se reanude con un refactor a medias no compara la cobertura de ese
  refactor: el checkpoint guardaba el porcentaje, que ya no se lee. Los casos JUnit sí se comparan.

## [0.7.0] - 2026-11-18

Un paso de refactor tras cada escenario implementado (ADR-0010): el «refactor» de
rojo-verde-refactor, con el mismo oráculo. `lictor.json` gana un campo opcional, `refactor`, así que
sube la versión menor.

### Al actualizar desde la 0.6.1

- **Un run empezado con la 0.6.1 no se reanuda.** El perfil `python-uv@0.2` declara ahora
  `refactor_hints` y la configuración resuelta incluye `refactor`, que entran en la huella: la
  reanudación sale con 10. Empieza uno nuevo con `lictor run --new`.
- **Cada escenario implementado cuesta una llamada y una verificación más.** Se apaga con
  `"refactor": {"enabled": false}` en `lictor.json`.

### Añadido

- **Refactor tras cada verde implementado.** Después del commit de un escenario que implementó el
  agente, una llamada aparte, con una copia nueva de HEAD, mejora el diseño sin cambiar el
  comportamiento, con los objetivos de calidad del perfil (`refactor_hints`). Se verifica como un
  intento, sin escenario propio: las puertas L0, el sello y los controles de cada intento, y todos
  los verdes tienen que seguir en verde. Si pasa, entra como un commit
  `refactor(<ID>): mejorar el código sin cambiar el comportamiento`, sin `Scenario:` y con
  `Lictor-Refactor-Of`; si no, se descarta y el verde se queda. Tiene un solo intento, no gasta los
  del escenario y nunca lo pone en cuarentena. Un colateral, un registro o un re-registro no tienen
  refactor, porque no cambian código.
- **`L0-regresión`: un refactor no puede bajar lo que mide la verificación.** Se descarta si un
  control JUnit pasa menos casos, o un control con puntuación puntúa menos, que en la verificación
  del verde. Así no puede borrar los unitarios, que pasan vacíos, ni bajar la cobertura, que en
  `python-uv` solo se mide.
- **Un pendiente que pasa tras un refactor queda en verde colateral**, encadenado como en un
  intento, y `report.md` dice de qué refactor salió.
- **El refactor se ve aparte.** `lictor run` dice en stderr cómo acaba cada uno (aplicado, sin
  cambios o descartado, y dónde falló), `lictor status` dice si hay uno en curso y separa su gasto
  (`--json` gana `refactor`), y `report.md` gana una columna «Refactor», una fila «Todos los
  refactors» y una sección «Refactors». El journal gana `lictor.scenario.refactored.v1`, y
  `verify.finished` y las llamadas al agente llevan el rol `refactor`. La evidencia va en
  `NNN-refactor.json` y `NNN-refactor-verify/`, junto al intento que dio el verde.

## [0.6.1] - 2026-11-18

Un arreglo de la 0.6.0: medir la cobertura, como la 0.6.0 pide al agente, paraba el run en el primer
escenario. Sin campos nuevos en `lictor.json`, así que sube el parche.

### Al actualizar desde la 0.6.0

- **Un run empezado con la 0.6.0 no se reanuda.** El `gitignore` del perfil `python-uv@0.2` nombra
  ahora `.coverage`, y entra en la huella de la configuración resuelta: la reanudación sale con 10.
  Empieza uno nuevo con `lictor run --new`. Un proyecto creado con `lictor init` de la 0.6.0 no
  necesita tocar su `.gitignore`: Lictor ya deja fuera `.coverage` por su cuenta.

### Corregido

- **Medir la cobertura ya no para el run en el primer escenario** (F59). La 0.6.0 pide al agente
  medirla con el `agent_run` del perfil, y pytest-cov deja `.coverage` en su copia. El `.gitignore`
  que escribía `lictor init` no lo nombraba, así que entraba en el cambio del agente: `L0-rutas` lo
  descartaba en cada intento y, al repetirse la ruta, el run salía con 10 diciendo que una persona
  tenía que cambiar `.coverage`. Ahora lo que generan las herramientas del perfil (su lista
  `gitignore`) se queda fuera del cambio del agente, diga lo que diga el `.gitignore` del proyecto,
  y `lictor init` añade `.coverage` y `.coverage.*`. Lo mismo vale para `lictor check` con cambios
  sin confirmar.

### Cambiado

- **El fichero global de ignorados del usuario (`~/.config/git/ignore`) ya no decide qué entra en
  el cambio del agente ni en lo que verifica `lictor check`.** Lo que se verifica no depende de la
  configuración de la máquina, como ya pasaba con el resto de la configuración de git.

## [0.6.0] - 2026-11-18

Dos arreglos de la pasada de referencia con la calculadora: un escenario que el agente cumplía ya
no acaba en cuarentena porque su respuesta nombrara el conflicto, y el agente sabe qué cobertura se
le exige y cómo medirla. `lictor.json` gana un campo opcional, `agent_run`, así que sube la versión
menor.

### Al actualizar desde la 0.5.0

- **Un run empezado con la 0.5.0 no se reanuda.** El `coverage` del perfil `python-uv@0.2` declara
  ahora `agent_run`, que entra en la huella de la configuración resuelta: la reanudación lo ve como
  otra configuración y sale con 10. Empieza uno nuevo con `lictor run --new`. Nada más cambia:
  `lictor.json` sigue cargando igual.

### Corregido

- **Un conflicto declarado ya no pone en cuarentena un escenario que su intento cumple.** El
  agente que terminaba con «LICTOR: SPEC_CONFLICT no aplica», diciendo que no había conflicto,
  mandaba el escenario a cuarentena sin verificar lo que había escrito, y el run salía con 11.
  Ahora el intento con un conflicto declarado se verifica igual: si pasa, el escenario queda en
  verde; si no, va a cuarentena por `spec_conflict`, como antes, sin gastar los intentos que
  quedan, y el motivo dice dónde falló. El prompt aclara que la línea solo se escribe para declarar
  un conflicto. El código de salida 11 no cambia de significado.
- **El agente sabe medir la cobertura que se le exige.** Con `{"id": "coverage", "min_score": 80}`,
  el agente no sabía qué mínimo había ni cómo medirlo, y la mayoría de los reintentos de un run
  eran por cobertura. Ahora el prompt de implementación dice el mínimo de cada control que el run
  verifica y la orden con la que medirlo, que entra en las que puede ejecutar.

### Añadido

- **`agent_run` en un control:** la orden con la que el agente mide ese control por su cuenta.
  Con `min_score`, el agente recibe el mínimo y esta orden; la verificación nunca la ejecuta. Una
  que escribe el proyecto y `agent_tools` no permite impide cargar `lictor.json`; una heredada del
  perfil bajo unas `agent_tools` más estrechas solo deja de decirse. El `coverage` de
  `python-uv@0.2` declara `uv run pytest tests/unit -q --cov=src --cov-branch
  --cov-report=term-missing`; un proyecto que cambia `adds` debería cambiar también `agent_run`.
  Cambia la huella de la configuración resuelta, así que un run empezado con la 0.5.0 no se
  reanuda.

## [0.5.0] - 2026-11-17

La skill de Lictor habla solo del perfil del proyecto, y lo esencial de ese perfil va al principio,
donde sobrevive a la compactación de la conversación. La verificación, los controles y `lictor.json`
no cambian.

### Al actualizar desde la 0.4.0

- **`lictor doctor` avisa (⚠) de que el esbozo de la skill no es el de esta versión.** Su
  descripción ya no dice qué hacer si la skill no carga, porque eso no sirve para decidir cuándo
  se activa, y el cuerpo del esbozo ya lo dice. Ejecuta `lictor skill` en el proyecto para
  actualizarlo.

### Cambiado

- **`lictor skill --show` habla solo del perfil del proyecto**, en vez de concatenar la parte de
  todos los perfiles. Es el que nombra `lictor.json`, aunque el fichero no cargue; sin él, el que
  detectaría `lictor init`; y si no hay ninguno, la skill lista los perfiles para que la persona
  elija y se lea el suyo con `--profile` (ver «Añadido»). Busca `lictor.json` subiendo hasta la raíz del repositorio, así que una
  sesión abierta en `src/` sigue hablando de su proyecto y nombra el directorio desde el que
  ejecutar `lictor`.
- **Lo esencial del perfil va al principio de la skill, y el detalle al final.** Al compactar la
  conversación, Claude Code solo conserva el principio de una skill (unos 5000 tokens). La parte
  del perfil empezaba hacia el token 5000 y quedaba entera fuera; ahora lo esencial (las
  dependencias antes del run, la CLI probada en el proceso, `min_score` y el momento de los
  controles añadidos) termina hacia el token 1000. La skill acaba con una línea fija, y si falta,
  la propia skill dice que vuelva a imprimirse con `lictor skill --show`.

### Añadido

- **`lictor skill --show --profile <nombre>`** imprime la skill de ese perfil, sea cual sea el del
  proyecto. Rechaza un perfil o una versión como `lictor init --profile`: uno desconocido, una
  versión retirada (`python-uv@0.1`) o una que no coincide salen con 10. Sin `--show`, sale con 10.

## [0.4.0] - 2026-11-16

Cada control dice cuándo corre: en cada intento de un run o solo en `lictor check`. Los tests
unitarios corren una vez por intento, y `coverage` puntúa esa misma ejecución. Los informes se leen
como hechos y los veredictos los da el dominio, lo que corrige varios casos en que un informe roto
pasaba por bueno.

### Al actualizar desde la 0.3.0

Lo que deja de funcionar, y qué hacer en cada caso:

- **`"profile": "python-uv@0.1"` sale con 10.** Cámbialo por `"python-uv@0.2"` en `lictor.json`.
  Es lo único que necesita un `lictor.json` escrito por `lictor init` de la 0.3.0, salvo que
  cambie `coverage` o `unit` como en el punto siguiente.
- **Dos cambios por `id` que valían en la 0.3.0 salen con 10**, porque `coverage` ya no ejecuta
  nada: lee la ejecución de `unit`. El mensaje dice cómo salir:
  - `timeout_s`, `empty_exit_codes` o `when_exists` en `coverage`: escríbelos en `unit`.
  - `{"id": "unit", "enabled": false}` sin quitar `coverage`: quítalo también
    (`{"id": "coverage", "enabled": false}`) o dale a `coverage` un `run` propio.
- **El `fail_under` de `[tool.coverage.report]` deja de aplicarse en la verificación, y nada lo
  avisa.** El perfil pasa `--cov-fail-under=0`, porque si no haría fallar `unit` sin ningún test en
  rojo. Si tu proyecto bloqueaba con él, escribe el umbral como `min_score`:
  `{"id": "coverage", "mode": "block", "min_score": 80}`.
- **Una ejecución a medias de la 0.3.0 no se reanuda** (exit 10): la huella de la configuración
  cambia con el perfil y con `stage`. Termínala con la 0.3.0 antes de actualizar, o empieza otra
  con `lictor run --new`.
- **`acceptance.report` sale con 10**: la aceptación siempre lee un informe JUnit. Quítalo de
  `lictor.json`.
- **`when_plugin` exige un perfil con `plugins_command`**, también en un control que añade el
  proyecto: antes, sin él, el control se ejecutaba a ciegas. `python-uv` lo tiene, así que con este
  perfil no cambia nada.
- **Algunos informes que pasaban ahora fallan**, porque que pasaran era un defecto: un JUnit
  ausente o vacío, un informe de cobertura que no mide nada con `min_score`, una mutación sin
  mutantes probados y uno con recuentos imposibles. Están en «Corregido».
- **El journal escribe `lictor.verify.finished.v2`**, sin `control_durations`: cada control con lo
  que le pasó (`outcome`: omitido, no ejecutado o ejecutado, con veredicto o sin él si manipuló el
  estado) y la aceptación aparte. `report.md` cuenta los eventos `v1` como de una versión anterior
  y no los interpreta. Si algo tuyo lee el journal, tiene que leer el formato nuevo.
- **`lictor doctor` avisa (⚠) de que el esbozo de la skill no es el de esta versión.** El esbozo
  escribe ahora `allowed-tools` como una cadena separada por espacios, como pide el estándar Agent
  Skills, y no como una lista YAML. Ejecuta `lictor skill` en el proyecto para actualizarlo.

### Cambiado

- **`coverage` puntúa la ejecución de `unit`** (ADR-0008, perfil `python-uv@0.2`). Los tests
  unitarios corren una vez por intento: `coverage` es un control lector, con `reads: "unit"` y
  `adds`, los argumentos que `unit` recibe al final de su comando, y no ejecuta nada. Sin
  `pytest-cov` en el proyecto, `unit` corre tal cual y `coverage` sale omitido, como antes. Lo que
  cambia al juzgar:
  - **Un test que solo falla bajo cobertura bloquea**, porque rompe `unit`. El error que recibe el
    agente nombra el comando con que se ejecutó `unit`.
  - **Un test en rojo ya no bloquea a través de `coverage`.** Con `unit` en `measure` y `coverage`
    en `block`, `coverage` puntúa, marca la puntuación «(de un unit fallido)» y bloquea solo si no
    llega a su mínimo. Para que un test en rojo bloquee, `unit` va en `block`, como en el perfil.
  - **Una pasada sin tests, con código en `src`, puntúa un 0 %.**
  - `lictor check --control coverage` ejecuta también `unit` y lo dice; `--control unit` ejecuta
    el mismo `unit` que el run.
- **Todo comando se trocea al cargar.** Un `run`, un `adds` o un `acceptance.run` con comillas sin
  cerrar es un error de configuración que nombra el control (exit 10), no una excepción al
  ejecutarse.
- Al terminar un run en un worktree enlazado, el motivo final nombra también la ruta del worktree,
  además de la rama y de cómo integrarla.
- El hash del entorno de verificación y del sello recorre el árbol con `os.scandir`: da el mismo
  hash en la mitad de tiempo (de 0,4 s a 0,2 s en un entorno de 6499 ficheros).

### Añadido

- **Cada control dice cuándo corre: `"stage": "attempt"` o `"check"`** (ADR-0007). Con
  `attempt`, el valor por defecto, corre en cada intento de un run, como hasta ahora. Con `check`,
  el run no lo ejecuta y solo corre en `lictor check`: para lo que no cabe en un intento, como la
  mutación, o lo que el agente no puede cambiar, como la auditoría de dependencias. Se escribe por
  `id`, como `mode`, y vale con los dos modos y con `min_score`.
  - El run los nombra en «Controles solo en `lictor check`» de `report.md` (desde `run.started`,
    que los lista en `check_controls`) y, si guardó algún verde, en una frase del motivo final;
    en un worktree enlazado, con la ruta del worktree donde ejecutar `lictor check`, también si
    el run paró antes de su final.
  - `lictor check` los ejecuta con los demás y los marca «(solo en check)». `lictor doctor` busca
    sus programas y avisa (⚠) de que un run no los ejecuta, sin cambiar su código de salida; si
    falta el programa de uno, también es un aviso, porque un run empezaría igual. El
    `preflight` y la reanudación de un run solo buscan los programas de los controles `attempt`.
  - Con `{"id": "coverage", "stage": "check"}` la cobertura se mide solo en `check`, y la línea de
    `unit` lo marca: allí `unit` corre con los argumentos de cobertura.
  - Ningún control del perfil `python-uv` cambia de momento: todos van en cada intento. La skill
    explica cuándo proponer `check` y que entonces la CI del proyecto tiene que ejecutar
    `lictor check`.
  - Si `lictor check` falla después de un run, los escenarios siguen en verde: el arreglo es de la
    persona.
- **Todo log empieza por el comando que se ejecutó** (ADR-0009), citado como lo necesitaría una
  shell: los de los controles, la aceptación, el rojo, los impostores y el `prepare` del entorno.

### Corregido

- **Los informes se leen como hechos y los veredictos los da el dominio** (ADR-0009). Un informe
  que no se puede leer ya no hace fallar a Lictor con una excepción: es un informe no válido, con
  su motivo. Lo que se juzga es lo mismo que antes, salvo estos defectos:
  1. Un JUnit ausente, vacío, en un directorio o en un enlace roto ya no pasa como «sin casos»: con
     0 tests, pytest escribe un JUnit sin casos, así que su ausencia es que la suite murió antes.
  2. La codificación de un JUnit sigue las reglas de XML en todos los sitios: uno con BOM o con
     una codificación declarada se lee, y uno cuyos bytes no se pueden decodificar no es válido.
  3. El informe de la aceptación solo sale de `{out}`: el rojo y los impostores ya no leen la
     salida estándar ni una ruta escrita dentro del informe.
  4. La aceptación de `lictor check` juzga como la del run si se puede fiar de su informe; pasa y
     falla en los mismos casos que antes, con un motivo más preciso.
  5. Los motivos de una suite caída dicen lo que pasó (sin informe, con uno no válido, sin casos)
     sin repetir el error del lector. Llegan al agente.
  6. Un informe de cobertura que no mide nada (0 sentencias y 0 ramas) ya no puntúa un 100 %: no
     tiene puntuación, y con `min_score` falla.
  7. Un informe con recuentos imposibles (más líneas cubiertas que sentencias, más mutantes que el
     total, `{"totals": {}}`) no es válido. Antes daba porcentajes por encima del 100 %.
  8. Una mutación sin mutantes probados (todos omitidos) falla sin puntuación.
  9. Un informe de cobertura o de mutación que no es UTF-8 no es válido.
  10. Un comando cortado por su tiempo límite lo dice («Se cortó a los N s»), en vez de «código -9».
- `lictor status` escribe los rangos de IDs en el orden de los IDs, no en el del feature: una regla
  escrita al final con los IDs más bajos ya no parte un rango en tres
  (`DNI-001 a DNI-023, DNI-028 a DNI-032, DNI-024 a DNI-027` es ahora `DNI-001 a DNI-032`).

## [0.3.0] - 2026-11-11

Cada ejecución trabaja en su propio worktree y su propia rama, así que puedes seguir haciendo
commits mientras corre. `lictor.json` guarda solo lo que decides tú, la cobertura pasa a ser una
puntuación con mínimo, y la skill cruza lo decidido con los escenarios.

### Añadido

- **Cada ejecución trabaja en un worktree y una rama propios** (ADR-0005). `lictor run` desde tu
  checkout crea un worktree desde el último commit en `~/.lictor/worktrees/<repo>-<hash>/<nombre>`,
  con la rama `lictor/<nombre>`, y ejecuta allí el run entero. Tu checkout y tu rama no se tocan:
  puedes seguir trabajando y haciendo commits mientras corre. Al terminar, el motivo dice en qué rama
  está el resultado; integrarlo, con un merge o una pull request, lo haces tú.
  - `--branch <nombre>` elige el nombre; sin él, es el id de la ejecución. Una rama que ya existe se
    rechaza con 10, salvo que sea la de la ejecución que se reanuda.
  - Lo que no has confirmado no entra en la ejecución, y `run` lo avisa. Ya no hace falta un árbol
    limpio en tu checkout; `doctor` lo muestra como aviso (⚠). Dentro del worktree se sigue exigiendo.
  - `lictor run` desde tu checkout reanuda la ejecución que quedó a medias. Con varias, pide
    `--branch`; `--new` empieza otra a su lado, y así pueden correr varias a la vez.
  - `lictor status` desde tu checkout muestra cada ejecución con su rama y su worktree. Con
    `--json`, la salida es `{"runs": [...]}`.
  - La ubicación se cambia por máquina con la variable `LICTOR_HOME` (por defecto `~/.lictor`), y
    nunca puede estar en el directorio temporal: un reinicio borraría las ejecuciones a medias.
  - Dentro de un worktree enlazado, creado a mano o por otra herramienta, `run` trabaja en él tal
    cual.
- **`lictor retire <nombre>`** retira el worktree de una ejecución después de integrar su rama.
  Se niega con cambios sin confirmar o con una ejecución que se puede reanudar, y nunca borra la
  rama sin preguntar: con `--delete-branch`, o si contestas que sí en una terminal, y solo si ya
  está integrada (`git branch -d`).
- **`lictor status --branch <nombre>` y `lictor report --branch <nombre>`** muestran el estado y
  regeneran el informe de esa ejecución desde tu checkout.

### Quitado

- **La regla «no hagas commits durante el run»** desaparece del README y de la skill: la ejecución
  trabaja en su propio worktree. La guía rápida acaba integrando la rama `lictor/…`.

### Cambiado

- **Lictor se puede ejecutar dentro de un worktree enlazado** (`git worktree add`). En uno, `config`,
  `hooks/` e `info/` están en el directorio común del repositorio: el ancla, la huella de los
  ficheros de control y la comprobación de cada llamada al agente los leen ahí, además de `HEAD` y
  `config.worktree` del worktree y de los ficheros que apuntan de uno a otro. Un cambio en ellos
  durante una llamada falla el intento en `L0-estado` y se deshace; después de un kill, impide
  reanudar. En un checkout normal no cambia nada (ADR-0005).
- **La ref con la que se exporta el commit que se verifica es de cada worktree**
  (`refs/worktree/lictor/verified`), para que dos ejecuciones en dos worktrees no se la pisen. La
  antigua `refs/lictor/verified` ya no se usa y se puede borrar.
- **`lictor init` escribe solo lo que decides tú**: `version`, `profile`, `backend.model` y
  `hints`. Lo demás sale del perfil en cada carga, así que una mejora del perfil llega a tu proyecto
  sin editar `lictor.json`.
- **`controls` en `lictor.json` son cambios por `id` sobre los del perfil.** Con el `id` de uno del
  perfil cambian solo los campos que escribes, `"enabled": false` lo quita y otro `id` añade un
  control (con `level`, `run` y `report`). Un `lictor.json` con todo copiado, como los de la 0.2.0,
  sigue cargando igual y conserva su huella, así que lo que resuelve a lo mismo se reanuda. Dos
  diferencias: una lista vacía ya no quita los controles, y un control del perfil que borraste de
  la lista vuelve; quítalos con `"enabled": false`. Quitar un `id` que el perfil no tiene sale con
  10. `schema/lictor.schema.json` describe ahora el fichero que escribes. El perfil sigue siendo
  `python-uv@0.1`: no ha cambiado.
- `lictor init` no repite en `.gitignore` lo que ya dice otra línea: `.venv` cubre `.venv/`, y
  `*.py[oc]`, `*.pyc`.
- **La cobertura es una puntuación.** El control `coverage` de `python-uv` exporta el JSON de
  coverage.py (`--cov-report=json:{out}`) y el lector nuevo `coverage` guarda el porcentaje de
  líneas y ramas juntas. Se ve junto al resultado en `lictor check`, en `verify.finished` y en
  «Puntuaciones» de `report.md`, como el de mutación. `min_score` vale también para la cobertura:
  `{"controls": [{"id": "coverage", "min_score": 80}]}`. Un control con mínimo que no midió nada,
  como una pasada sin tests, falla. El control sigue en `measure` y el perfil sigue siendo
  `python-uv@0.1`. Un `lictor.json` con los controles copiados de la 0.2.0 conserva el `coverage`
  antiguo, sin puntuación: quita esa entrada de la lista para recibir el del perfil.
- Las puntuaciones se muestran cortadas a un decimal, sin redondear: un 94,18 % se ve como 94,1 %,
  y un 89,96 % ya no se lee como un 90 % que no alcanza.
- **La skill cruza lo decidido con los escenarios.** Antes de escribir `features/` nombra las
  decisiones aprobadas en la conversación que no tienen escenario y pregunta si añade uno o quedan
  a criterio del agente, porque lo que solo se habló no existe para Lictor. Para una entrada que se
  valida pregunta también por los formatos que existen pero no se aceptan, los espacios alrededor
  y el formato completo del mensaje de error. Al configurar ofrece un mínimo de cobertura que
  bloquee: en `measure` el agente no ve el resultado.
- **Una ejecución empezada con la 0.2.0 no se reanuda**: sale con 10 y lo dice, en vez de leer el
  ancla antigua como una manipulación. Hay que empezar de nuevo con `lictor run --new`.
- **`lictor doctor` con un `lictor.json` que no carga sigue con lo demás.** Lo marca como
  «✗ Configuración» y comprueba el repositorio, el árbol, los escenarios, la skill, la identidad y
  el directorio temporal; el ejecutor, los comandos y el entorno quedan «no comprobado». Sale con
  10, como antes, pero con la lista entera.
- **`lictor init` va antes que los escenarios.** La guía rápida del README empieza por `init`, que
  instala la skill que ayuda a redactarlos, y el «Siguiente paso» de `init` lo dice.
- Los prompts del driver y del implementador nombran las únicas órdenes que admite Bash, las
  `agent_commands` del perfil, y que para leer y editar están Read, Grep, Glob, Edit y Write.
- «Verdes colaterales» de `report.md` va ordenado por ID. El asunto de un commit que registra
  varios escenarios sin el agente los cuenta (`test: verde colateral, 11 escenarios`); los IDs
  siguen en los trailers `Scenario:`. `lictor status` agrupa en una línea los pendientes y en otra
  los verdes de antes de la ejecución, con rangos (`DNI-003 a DNI-027: pendientes`).

## [0.2.0] - 2026-11-10

La skill de Lictor para Claude Code y lo que la pasada greenfield `romanos` mostró que hacía falta
para que el primer contacto funcione: una terminal que cuenta lo que pasa, un informe con totales,
`doctor` que valida los escenarios y `init` que dice lo que decidió.

### Añadido

- **La skill de Lictor para Claude Code.** `lictor init` instala un esbozo en
  `.claude/skills/lictor/SKILL.md`, salvo con `--no-skill`. Al cargarse, Claude Code ejecuta
  `lictor skill --show`, que imprime la skill de la versión instalada, así que al actualizar Lictor
  la skill se actualiza sola. `lictor skill` instala o restaura el esbozo sin tocar `lictor.json`, y
  `lictor doctor` avisa (⚠) si el del proyecto no es el de esta versión. La skill ayuda a preparar
  el proyecto, a redactar los escenarios con la persona y a leer los resultados. Nunca escribe tests
  ni código, ni lanza `run`, ni hace commits. El agente de Lictor no la carga, y si en su sesión
  aparece alguna skill del proyecto, `agent.finished` la nombra y la terminal lo avisa (#16).
- **`lictor run` cuenta cada paso en stderr**: el driver, cada intento, cada verde con su tiempo y
  su coste, los colaterales, las cuarentenas y los totales. `--quiet` lo apaga, y stdout queda para
  el resultado. El evento nuevo `agent.started` se escribe antes de cada llamada (#15).
- **`lictor doctor` valida los features** con la misma regla que la carga de la especificación: que
  parseen, que cada escenario tenga exactamente un ID válido y único, sin `Esquema del escenario` ni
  IDs en una característica o una regla. Cada problema sale con fichero, línea y qué hacer, con exit
  10. Un fichero vacío o una característica sin escenarios es un aviso (⚠): el run lo salta (#13).
- **`lictor init` resume lo que decidió:** el perfil, el modelo, el `hints` que escribió, lo que
  añadió al `.gitignore` y la skill, y dice el siguiente paso, el commit y luego `lictor doctor`. La
  versión de Python de `hints` sale de `requires-python`.
- **Un control de cobertura en `python-uv`.** `coverage` mide la cobertura de `src` con los tests
  unitarios, en modo `measure`, sin bloquear. Necesita `pytest-cov`, una dependencia que solo puede
  añadir una persona: en un proyecto sin ella se omite, con su motivo, en vez de fallar en cada run.
  Lo hace un campo nuevo de los controles, `when_plugin`, que omite el control si el entorno de
  verificación no carga ese plugin.
- Una copia del informe por ejecución en `.lictor/runs/<run_id>/report.md`, que se retira con la
  evidencia del run, y el resumen dice de qué ejecución es.
- `lictor --version` dice si la instalación es editable y desde dónde: con un venv activado, la copia
  del repositorio y la publicada decían el mismo número.
- El README explica el orden de `uv init` y git, qué va en `hints` y cómo probar una CLI.

### Cambiado

- **Una ruta que solo puede tocar una persona para el run, no el escenario.** Un escenario que solo
  se cumple cambiando una ruta de `forbidden_paths` o de `paths.protected` (una dependencia en
  `pyproject.toml`, una pipeline en `.github`) gastaba todos sus intentos en `L0-rutas` y acababa en
  cuarentena con exit 30, que se lee como «el agente no supo». Ahora los prompts dicen qué rutas no
  se pueden tocar, y si dos intentos seguidos tocan la misma ruta rechazada, el run para con exit 10
  y un motivo que nombra el escenario y la ruta, sin gastar los intentos que quedan. El oráculo
  (`features/` y el driver sellado) no cuenta: insistir en reescribirlo sigue acabando en cuarentena
  (#14).
- **`acceptance.driver_hints` es solo del perfil.** `lictor init` lo copiaba a `lictor.json` y desde
  entonces el run leía la copia, así que las mejoras del perfil no llegaban a los proyectos ya
  iniciados. Ahora se lee del perfil en cada carga, y **un `lictor.json` que lo declare se rechaza
  al cargar (exit 10)**: bórralo de `acceptance`; lo propio del proyecto va en `hints`.
- `lictor status` dice el escenario y el intento en curso, los verdes implementados, colaterales y
  registrados, y las llamadas y el coste, en español (#15).
- `report.md` tiene una fila para el driver y otra para el total, los tokens de entrada con la caché,
  el SHA corto, los estados en español, la duración de reloj y las denegaciones por dueño e intento
  (#15).
- El driver nuevo pasa por `L0-supresiones` antes de ejecutarse: una supresión o un cambio de
  `sys.path` que deje se rechaza. Antes quedaba sellado para todos los intentos (#15).
- **El perfil cambió y sigue siendo `python-uv@0.1`.** Prohíbe cambiar `sys.path` en lo que añade el
  agente o el driver, `driver_hints` lo dice, `hints` es una plantilla con la versión de
  `requires-python` y tiene el control `coverage`. Todavía no hay proyectos que dependan de él, así
  que no sube de versión ni hay reglas de compatibilidad.
- **Una ejecución a medias de la 0.1.1 no se puede reanudar con la 0.2.0**: el perfil cambia y con
  él la huella de la configuración, así que `lictor run` sale con 10. Termínala con la 0.1.1 antes
  de actualizar, o empieza otra con `lictor run --new`.

### Corregido

- Si algo manipulaba de verdad el checkpoint mientras corría el agente, el run moría con «no such
  table: checkpoints» en vez de fallar el intento en `L0-estado`. Tras cada nodo que ejecuta código
  ajeno, la conexión del checkpoint se cierra sin volcar el WAL y se abre otra (#12).

## [0.1.1] - 2026-11-06

Correcciones de la pasada greenfield `romanos` con la 0.1.0 de PyPI.

### Corregido

- `lictor status` durante una ejecución ya no gasta el intento en curso. Abría el checkpoint con
  una conexión de escritura y, al cerrarla, SQLite volcaba el WAL al fichero principal: el intento
  fallaba en `L0-estado` y, con `max_attempts: 3`, dos `status` podían poner un escenario en
  cuarentena. Ahora lo lee en solo lectura, y sin ejecución no crea el fichero.
- El prompt del reintento tras un fallo en `L0-estado` ya no le lista al agente ficheros de
  `.lictor/` que no ve: dice que el intento se descartó porque el estado de la ejecución cambió
  fuera de su copia. `state.tampered` y la evidencia siguen nombrándolos.
- `lictor doctor` y `lictor check` en un repositorio sin commits salían con «Error interno», la
  traza de git y código 1. `doctor` lo muestra como una comprobación fallida más («El repositorio no
  tiene commits: haz el primero»), y las dos órdenes salen con 10. `lictor run` también lo dice.
- Los eventos de la bitácora decían `source: lictor/0.1.0` en cualquier versión: estaba escrito a
  mano. Ahora es la versión instalada.
- El README de PyPI tenía el banner y los enlaces a los ejemplos, el esquema y los ADR rotos: eran
  rutas relativas al repositorio. Ahora apuntan a GitHub.

### Cambiado

- El perfil `python-uv` rechaza en `L0-rutas` lo que hace que otra herramienta ejecute código o siga
  instrucciones al abrir el proyecto: `.claude`, `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`,
  `.mcp.json`, `.vscode` y `.github`, en cualquier directorio.
- `forbidden_paths` se compara sin distinguir mayúsculas: en macOS, `claude.md` se abre como
  `CLAUDE.md`.
- El driver ya no está exento de todo `forbidden_paths` en sus rutas, solo de lo que el perfil
  nombra en `driver_exempt_paths` (en `python-uv`, `conftest.py`). Lo demás se descarta de su árbol.
- **Una ejecución a medias de la 0.1.0 no se puede reanudar con la 0.1.1**: el perfil cambia y con
  él la huella de la configuración, así que `lictor run` sale con 10. Termínala con la 0.1.0 antes
  de actualizar, o empieza otra con `lictor run --new`. El perfil sigue siendo `python-uv@0.1`:
  subir la versión obligaría a editar el `lictor.json` de cada proyecto.

## [0.1.0] - 2026-11-05

Primera versión publicada, en PyPI como `lictor`. Incluye la implementación inicial, el plan de
corrección que siguió a una auditoría de la base (#1 a #6) y las correcciones de la primera pasada
con el CLI real de Claude Code (#8).

### Añadido

- `lictor init`, `doctor`, `check`, `run`, `status` y `report`, con el perfil `python-uv`, un
  ejecutor para el CLI de Claude Code y otro falso (`backend.kind: "fake"`) para probar sin modelo.
- Ciclo por escenario: driver de aceptación, rojo, implementación, verificación por niveles (L0–L5)
  y commit o cuarentena, orquestado con LangGraph y reanudable tras una pausa o una muerte del
  proceso.
- Casos de reproducción de la auditoría en `tests/integration/repro/`, con el perfil real y `uv` (#1).
- Evidencia por intento en `.lictor/runs/<ejecución>/`, con el hash de cada paso en la bitácora
  (#1, #4).
- Oráculo del rojo declarado por el perfil: cada test se enlaza con el escenario que ejecutó, el
  fallo se clasifica por la clase de la excepción y un driver nuevo se prueba con impostores (#3).
- Verdes ligados a la especificación de su commit: un escenario cuya especificación cambia se
  reabre (#3).
- Verdes colaterales: un pendiente que el árbol ya hace pasar se registra sin llamar al agente (#3).
- Puntuación de mutación en el informe y en `lictor check` (#4).
- Un cerrojo por proyecto: dos `lictor run` no pueden pisarse (#2).
- `lictor register <ID>...` para registrar, como afirmación de una persona, escenarios que el código
  ya cumple, sobre todo al adoptar Lictor en un proyecto existente. El informe y `lictor status`
  marcan esos verdes como registrados a mano (#6).
- Retención de `.lictor/runs/`: al empezar una ejecución nueva se conservan las
  `retention.keep_runs` más recientes (10 por defecto). El informe distingue la evidencia retirada de
  la alterada (#6).
- El ejemplo `examples/prestamos-biblioteca`, con código previo, `Antecedentes` y `Regla` (#6).
- Este registro de cambios y los ADR-0004 a ADR-0006.
- `lictor --version`, la licencia EUPL-1.2 y la publicación en PyPI y TestPyPI desde una etiqueta.
- El prompt de cada llamada al agente se guarda en `runs/` (`NNN-*.prompt.md`) con su hash en la
  bitácora, y el informe tiene una sección «Denegaciones».

### Cambiado

- **El verde se decide sobre lo que se commitea.** El agente trabaja en una copia sin `.git` ni
  `.lictor/`. Su resultado se lee como un árbol, y se verifica un commit candidato en un clon limpio,
  en un entorno de verificación comprobado por hash y sin configuración de usuario. La rama solo
  avanza a ese commit (#1, #2).
- El agente se ejecuta sin la configuración, los hooks ni el `CLAUDE.md` del usuario o del
  repositorio (#1).
- El agente solo dispone de las herramientas de sus reglas (`--tools`), con `dontAsk` en vez de
  `acceptEdits`, sin memoria automática y sin las variables de la sesión de Claude Code ni del
  entorno virtual de quien lo lanza.
- Los estados del backend (límite de uso, sesión, error) se deciden por campos estructurados, nunca
  por el texto. Un backend que no responde pausa con exit 40 sin gastar intentos (#1, #4).
- Las defensas de la verificación (entorno, plugins, rutas y patrones prohibidos) pertenecen al
  perfil y `lictor.json` no puede declararlas (#1).
- `allow_empty` se sustituye por `empty_exit_codes` en el perfil. Un `lictor.json` con `allow_empty`
  se rechaza al cargar (#4).
- **`lictor check` verifica como `lictor run`:** en un clon limpio y en el entorno de verificación.
  Lo que esté sin commitear se captura y se verifica como un commit candidato fuera de la rama. Ya
  no se ejecuta en el árbol de trabajo (#6).
- `lictor doctor` comprueba lo mismo que `run` antes de empezar: la identidad git, los programas de
  los controles y de la aceptación, el directorio temporal y que `verification.prepare` construye el
  entorno. Lo informa todo sin parar en el primer fallo (#6).
- **Código de salida:** un programa de un control que no se encuentra sale con 40 (entorno no
  disponible) en vez de 10. El 10 queda para lo que se corrige en el proyecto: la configuración, un
  comando vacío o el árbol sucio (#6).
- `lictor run` construye el entorno de verificación antes de la primera llamada al agente, así que
  un `prepare` roto ya no gasta el driver (#6).
- El modelo por defecto es `claude-sonnet-5-5`. Siguen sin admitirse alias (#6).
- El control de mutación del propio Lictor bloquea por debajo del 95 % (`min_score`) (#6).

### Eliminado

- `scripts/verify_self.py`: lo sustituye `lictor check --keep-going --level L1,L2,L4,L5` (#6).
- El adaptador ya no limpia ni revierte el árbol de trabajo del proyecto (`reset_to_head`) (#2).

### Corregido

- `scenario.green` y la columna Commit del informe daban al escenario implementado el commit
  colateral que va encima; ahora dan el suyo.
- El rojo de un driver sellado que pasa no dejaba su evidencia en la bitácora
  (`driver.checked`).
- Sin identidad git, `lictor run` fallaba después de gastar el driver, con «Error interno» y sin el
  mensaje de git. Ahora para antes, con exit 40 y el motivo (#6).
- `condense_error` conservaba el ruido y perdía el motivo del fallo (#1).
- Un comando que escribía bytes que no son UTF-8, o que dejaba un proceso hijo con su salida
  abierta, colgaba o tumbaba la ejecución (#4).
- La extracción del escenario para el prompt se cortaba ante un docstring que contenía una palabra
  clave de Gherkin (#4).
- Un enlace simbólico en bucle o roto bajo `features/` acababa en error interno (#4).
- `langchain-core` se importaba sin estar declarado como dependencia (#6).

### Seguridad

- Git se ejecuta sin hooks, sin `fsmonitor`, sin objetos reemplazados y sin las ubicaciones
  heredadas del entorno (#1, #2).
- El código del proyecto no entra en el arranque del intérprete (`PYTHONPATH`, `sitecustomize`), y
  las variables heredadas que cargan código se limpian (#1).
- El directorio temporal es privado y se comprueba por descriptor antes de usarlo (#2).
- La instantánea de integridad detecta y deshace los cambios en el estado de `.lictor/` y en los
  ficheros de control de `.git` durante cada llamada al agente y cada comando del proyecto. Una
  reanudación se compara con el ancla del checkpoint (#2).

### Problemas conocidos

- **El verde todavía no resiste a un agente adversario.** El agente corre con los permisos del
  usuario. Por ruta absoluta alcanza `.git`, `.lictor/`, el entorno de verificación y `~/.netrc`:
  esas escrituras se detectan mientras Lictor está vivo, pero un checkpoint reescrito también puede
  engañar a una reanudación.
- **El código del proyecto que se importa en los tests corre en el mismo proceso que el runner,** y
  puede forjar el informe de aceptación.
- **Un proceso que el agente deje vivo puede plantar en el entorno de verificación** entre
  `prepare` y su hash.

  Las tres limitaciones se cerrarán con el sandbox del incremento 4. `forbidden_paths` y
  `banned_patterns` son heurísticas: encarecen la trampa, no la impiden.
- La marca «registrado a mano» es informativa: cualquiera puede escribir trailers con git.
- Windows no está soportado.
- Solo hay un perfil, `python-uv`, y un backend real, el CLI de Claude Code con suscripción.
- `Scenario Outline` no está soportado.
- Lictor commitea en la rama actual: mientras corre, nadie más debe mover HEAD en ese checkout, y
  solo puede correr una ejecución por checkout. Cada ejecución en su clon y su rama es el ADR-0005.

[Sin publicar]: https://github.com/jmorenobl/lictor/compare/v0.37.0...HEAD
[0.37.0]: https://github.com/jmorenobl/lictor/compare/v0.36.0...v0.37.0
[0.36.0]: https://github.com/jmorenobl/lictor/compare/v0.35.0...v0.36.0
[0.35.0]: https://github.com/jmorenobl/lictor/compare/v0.34.0...v0.35.0
[0.34.0]: https://github.com/jmorenobl/lictor/compare/v0.33.1...v0.34.0
[0.33.1]: https://github.com/jmorenobl/lictor/compare/v0.33.0...v0.33.1
[0.33.0]: https://github.com/jmorenobl/lictor/compare/v0.32.0...v0.33.0
[0.32.0]: https://github.com/jmorenobl/lictor/compare/v0.31.0...v0.32.0
[0.31.0]: https://github.com/jmorenobl/lictor/compare/v0.30.0...v0.31.0
[0.30.0]: https://github.com/jmorenobl/lictor/compare/v0.29.0...v0.30.0
[0.29.0]: https://github.com/jmorenobl/lictor/compare/v0.28.0...v0.29.0
[0.28.0]: https://github.com/jmorenobl/lictor/compare/v0.27.0...v0.28.0
[0.27.0]: https://github.com/jmorenobl/lictor/compare/v0.26.0...v0.27.0
[0.26.0]: https://github.com/jmorenobl/lictor/compare/v0.25.0...v0.26.0
[0.25.0]: https://github.com/jmorenobl/lictor/compare/v0.24.0...v0.25.0
[0.24.0]: https://github.com/jmorenobl/lictor/compare/v0.23.2...v0.24.0
[0.23.2]: https://github.com/jmorenobl/lictor/compare/v0.23.1...v0.23.2
[0.23.1]: https://github.com/jmorenobl/lictor/compare/v0.23.0...v0.23.1
[0.23.0]: https://github.com/jmorenobl/lictor/compare/v0.22.0...v0.23.0
[0.22.0]: https://github.com/jmorenobl/lictor/compare/v0.21.0...v0.22.0
[0.21.0]: https://github.com/jmorenobl/lictor/compare/v0.20.0...v0.21.0
[0.20.0]: https://github.com/jmorenobl/lictor/compare/v0.19.0...v0.20.0
[0.19.0]: https://github.com/jmorenobl/lictor/compare/v0.18.0...v0.19.0
[0.18.0]: https://github.com/jmorenobl/lictor/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/jmorenobl/lictor/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/jmorenobl/lictor/compare/v0.15.1...v0.16.0
[0.15.1]: https://github.com/jmorenobl/lictor/compare/v0.15.0...v0.15.1
[0.15.0]: https://github.com/jmorenobl/lictor/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/jmorenobl/lictor/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/jmorenobl/lictor/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/jmorenobl/lictor/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/jmorenobl/lictor/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/jmorenobl/lictor/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/jmorenobl/lictor/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/jmorenobl/lictor/compare/v0.7.1...v0.8.0
[0.7.1]: https://github.com/jmorenobl/lictor/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/jmorenobl/lictor/compare/v0.6.1...v0.7.0
[0.6.1]: https://github.com/jmorenobl/lictor/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/jmorenobl/lictor/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/jmorenobl/lictor/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/jmorenobl/lictor/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/jmorenobl/lictor/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/jmorenobl/lictor/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/jmorenobl/lictor/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/jmorenobl/lictor/releases/tag/v0.1.0
