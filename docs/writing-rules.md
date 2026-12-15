# Cómo escribir las reglas del proyecto para Lictor

Lictor verifica los escenarios. El resto de lo que quieres del código (cómo se llama una pieza, qué forma tiene el modelo, qué capa hace qué, cómo se escriben los tests) llega al agente como texto, y el agente lo sigue o no. Esta guía dice dónde poner cada regla y cómo escribirla para que el agente la siga y una persona, o un test, pueda comprobar si la siguió.

En las revisiones de un proyecto real, el implementador cumplía en torno al 90 % de las reglas escritas. En 26 verdes de cuatro proyectos, las que incumplía se parecían: generales («una responsabilidad por módulo»), descriptivas en vez de imperativas («el modelo representa cada bucle como…»), enterradas en un texto de 8 000 caracteres, o sobre los tests mezcladas con las del código. En un caso, la misma regla, escrita en imperativo y diciendo qué retirar, la cumplió en la tanda siguiente. Es un caso, no una medida: estas reglas son lo que esos proyectos enseñan, y cuestan poco.

## 1. Dónde va cada regla

Hazte estas preguntas en orden. La primera que contesta «sí» decide.

| # | Pregunta | Si es sí, va en | Ejemplo |
|:--|:--|:--|:--|
| 1 | ¿Se ve desde fuera? Una salida, un código de salida, un mensaje, un código de diagnóstico, lo que se guarda | **Un escenario** de `features/` | «Leer una agregación que la clave no tiene es `unknown_field` en la línea del Read». Escrita como pista, un test del agente fijó otro código y nada lo vio |
| 2 | ¿Ya la comprueba un control del perfil? Tipos, lint, formato, complejidad, duplicación, los nombres de fichero de sonda, los patrones prohibidos | **En la configuración del control**, no en texto. Si el control no cubre lo que quieres (por ejemplo, los tipos sobre `tests/`), cambia el control en `lictor.json` | Con «mypy estricto en `src/` y en `tests/`» escrito como regla, un verde dejó ocho tests sin `-> None`; un control `types` que mire también `tests/` los habría parado |
| 3 | ¿La puede comprobar un programa leyendo el código? Qué importa cada módulo, que una clase sea una dataclass congelada, que un atributo o un símbolo no exista, que dos tipos compartan un campo | **Un test tuyo**, en una ruta protegida (`paths.protected`), atado al escenario que trae la pieza si la pieza aún no existe. La receta está en la skill `lictor` («Una regla de estructura, como test»), con ejemplos probados en `examples/structure-rules/` | «`Loop` es una dataclass congelada y `Step` no tiene `loop_entry`». Es la clase de regla que se rompió en los dos defectos de diseño más graves de esos proyectos, y un test la para sin modelo y en todas las pasadas |
| 4 | ¿Vale para todo el proyecto y dura más que esta tanda? Idioma, bibliotecas, capas y qué hace cada una, estilo de los tests | **El `CLAUDE.md` del proyecto** (o un fichero que `CLAUDE.md` importa) | «Marca con `gettext_lazy` todo texto que vea el usuario» |
| 5 | ¿Vale solo para esta tanda o este hito, para unos escenarios o para un solo papel? La interfaz que fija el escenario, la forma del modelo que pide, lo que hay que retirar ahora, cómo escribe el driver sus tests | **`hints`** si vale para todos los escenarios del run y los tres papeles; **`scoped_hints`** si vale para los de unas carpetas o unos ficheros de `features/`, o para un papel (`roles`) | «Representa cada bucle como una dataclass congelada `Loop`…», solo para `features/loop.feature` y `features/loop_run.feature` (`paths` va por prefijo, sin comodines) |

El destino de las filas 1 a 3 es lo que **comprueba** la regla; el de las filas 4 y 5, el texto que se la **dice** al agente. Una regla de la fila 3 suele llevar las dos cosas: el test la comprueba y una línea en `CLAUDE.md` (si dura) o en `hints` (si es de la tanda) se la dice al agente antes de que falle. Eso no es copiarla (G1): el texto está en un solo sitio. Una regla de las filas 1 y 2 no necesita texto cuando su escenario o su control ya existen: el agente recibe el escenario y las órdenes de sus controles. Mientras no existan, la regla se queda escrita, en su bloque. Si un control cubre solo una parte de la regla (el de duplicación mide los bloques grandes, no una expresión repetida), esa parte va en la fila 2 y el resto sigue bajando por las preguntas; el destino nombra las dos. Una regla de la fila 3 no deja de serlo porque dure: cómo se nombran las excepciones lo comprueba un programa (fila 3), y la línea que se lo dice al agente va en `CLAUDE.md`.

**Lo que no es una regla del código y no va en `hints`:** lo que se deja «a criterio» o como opcional («puede pasar a…»), y las instrucciones de flujo (cuándo hacer commit, abrir una PR, preguntar a una persona). El agente de Lictor no hace commits ni pregunta: declara un conflicto con su marca. Una regla como «para y di qué falta decidir» le hace gastar intentos preguntando en una respuesta que Lictor no lee. En `CLAUDE.md` el flujo sí tiene sitio, porque también lo leen tus sesiones con una persona delante: ponlo en un bloque propio con su título («Flujo de trabajo»), aparte de las reglas del código.

**Sobre `CLAUDE.md`.** Lictor ya no tiene un campo propio para las reglas del proyecto: el agente lee el `CLAUDE.md` versionado del proyecto, como lo leen tus sesiones de Claude Code, tal como está en el commit del que parte el run. Durante el run el agente no puede cambiarlo, ni tampoco los ficheros que `CLAUDE.md` importa: son rutas que solo cambia una persona. Un cambio tuyo llega al run siguiente, una vez que está en un commit. El agente lee también tu `CLAUDE.md` de usuario, el de tu máquina: lo que pongas ahí llega al run y no queda en el repositorio, así que las reglas del proyecto van en el del proyecto. El prompt de Lictor dice al agente que la tarea de Lictor va por delante de los ficheros del proyecto y que sus instrucciones de flujo (commit, PR, preguntar) no aplican dentro de un run; es una instrucción, no un control. Escribe las reglas de código de `CLAUDE.md` con las mismas reglas de esta guía: que estén ahí no las hace más comprobables.

## 2. Las reglas de una pista

Valen para `hints`, para cada entrada de `scoped_hints` y para las reglas de código de `CLAUDE.md`. Cada una dice qué pide, cómo saber si se cumple y un antes/después sacado de proyectos reales. Los «después» van en español para leerse seguidos, también cuando el original estaba en inglés; tus reglas van en el idioma en que ya las escribes.

En `hints` hay dos clases de contenido. **Los datos** dicen cómo es lo que ya está decidido: dónde vive el código, la firma de la CLI, el formato de un diagnóstico. **Las reglas** dicen cómo tiene que ser el código que el agente escribe. G2 a G9 son para las reglas; los datos pueden quedarse como frases que describen, siempre en su propio bloque (G3).

### G1 · Cada regla vive en un solo sitio

Escribe el texto de cada regla una vez: en `CLAUDE.md` (o en un fichero que importa), en `hints` o en una entrada de `scoped_hints`, según la sección 1. No la copies en otro, ni la parafrasees: dos textos de la misma regla acaban diciendo cosas distintas. Si un documento del proyecto ya la dice (unas normas de código en `docs/`), haz que `CLAUDE.md` lo importe en vez de resumirlo; si ese documento mezcla las reglas del código con otras cosas, sepáralas antes en un fichero propio. Si una regla tiene excepciones, van en la misma frase o en la línea siguiente, en el mismo sitio. Lo que ya dice un escenario no se repite como pista.

*Cómo saber si se cumple:* buscas la regla por su palabra clave en `CLAUDE.md`, en lo que importa, en `hints` y en `scoped_hints`, y su texto aparece una sola vez. El test o el control que la comprueba no cuenta como copia.

*Antes* (encina-cloud, en las reglas del proyecto):
> Una excepción por código de api.md, en core/errors.py, con el nombre de la spec (AlreadyExists, Transient…); las demás acaban en Error.

Las normas del proyecto (`docs/desarrollo/normas.md`) pedían además `LeaseLost` «con ese nombre exacto, sin el sufijo `Error`». Una revisión leyó la primera regla sin la segunda y pidió renombrarla; el agente de refactor, con el repositorio delante, se negó con razón.

*Después*, en `CLAUDE.md`:
> @docs/desarrollo/normas.md

y la regla de las excepciones, con su excepción, solo en `normas.md`.

### G2 · En imperativo, dirigida al agente

Empieza la regla por el verbo de lo que el agente hace: *Representa, Guarda, Usa, Llama, Pon, Nombra, Retira, Prueba*. No describas el estado final («el modelo representa…», «los tests son…»): una descripción se lee como algo que ya es verdad, y el agente que encuentra código que casi la cumple lo deja como está.

*Cómo saber si se cumple:* el verbo principal de la línea es un imperativo dirigido al agente. Delante solo puede llevar el sitio o la condición («En `tasks.py`, llama…», «Cuando escribas por segunda vez…, extrae…») o un «No».

*Antes* (aip-runner, `hints`, la tanda en la que el agente registró el nombre de cada bucle como alias de su primer paso):
> El modelo representa cada bucle como un nodo propio, una dataclass congelada Loop (nombre, clave de Until, tope de At_Most, Else_Fail o Else_Exit, los pasos de su cuerpo y su línea de salida), no como un alias de su primer paso; cada paso del cuerpo sabe a qué bucle pertenece, y Procedure.steps sigue listando también los pasos de los cuerpos, en orden.

*Después*:
> - Representa cada bucle como una dataclass congelada `Loop` en `src/aipr/model.py`, con nombre, clave de Until, tope de At_Most, Else_Fail o Else_Exit, los pasos de su cuerpo y su línea de salida.
> - Haz que cada paso del cuerpo apunte a su `Loop`, y sigue listando en `Procedure.steps` también los pasos de los cuerpos, en orden.
> - Resuelve un Next_Step o una rama que nombra un bucle al nodo `Loop`; no registres el nombre del bucle como alias de su primer paso.

La tercera línea dice algo que el original no decía: adónde se resuelve el nombre. G5 no la pedía, porque la primera línea ya da la alternativa al alias («un nodo propio»); se puso porque quien escribía la regla lo sabía. En una reescritura es información añadida (sección 4). El fichero (`src/aipr/model.py`) sale del código.

### G3 · Una regla por línea, y cada bloque con su título

Pon cada regla en su propia línea, empezando por `- ` (en el texto de `lictor.json`, un salto de línea es `\n`). Si una frase lleva «y», «;» o una coma entre dos cosas que se pueden incumplir por separado, son dos reglas. Agrupa las líneas en bloques con un título corto: `Interfaz:`, `Reglas del código (src/…):`, `Reglas de los tests (tests/…):`. Una regla no debe ocupar más de dos líneas; si las ocupa, casi siempre son dos.

*Cómo saber si se cumple:* en ninguna línea que empieza por `- ` se puede cumplir una parte e incumplir otra que pediría un arreglo distinto. Los campos de una misma estructura y el par «haz X; no hagas Y» cuentan como una sola cosa.

*Antes* (aip-runner, reglas del proyecto, un solo párrafo):
> Tests are fast and deterministic: the whole suite runs in seconds. Pure logic (parser, validator, gates, routing, trace formatting) is unit-tested in-process with in-memory fakes of the Protocols, never with subprocesses. Subprocesses only where a scenario needs a real script or test agent. No sleeps, no network, no real agent CLI, no dependence on the wall clock, test order or the user's home; every file goes under tmp_path. One behaviour per test, named after it; shared setup in fixtures, not copied.

Son al menos nueve reglas. Tres de ellas se incumplieron en esos proyectos, y una revisión posterior del código, con las reglas delante, solo encontró las de una.

*Después*, en `CLAUDE.md`:
> Reglas de los tests (`tests/unit/`):
> - Prueba el parser, el validador, las puertas, el enrutado y el formato de la traza en el proceso, con dobles en memoria de los `Protocol`.
> - Lanza un subproceso solo cuando un escenario necesita un script o un agente de prueba reales.
> - Haz que cada test compruebe un solo comportamiento.
> - Nombra cada test por el comportamiento que comprueba: `test_<qué>_<cuándo>`.
> - Pon la preparación que usan dos tests en una fixture de `tests/unit/conftest.py`, y úsala; no la copies.
> - Escribe cada fichero de un test bajo `tmp_path`.
> - …una línea por cada una de las demás.

El patrón `test_<qué>_<cuándo>` y el fichero `tests/unit/conftest.py` no estaban en el original: los pone quien conoce el proyecto, y en una reescritura se dicen (sección 4).

### G4 · Comprobable: nombra el sitio, el símbolo y la forma

Di dónde se aplica (el fichero, el módulo o la carpeta), qué símbolo (la clase, la función, el campo) y qué forma tiene que tener. Si la regla pide un símbolo nuevo, ponle nombre tú: el agente elegirá uno si no, y la regla ya no se puede buscar. Una regla general que no puedes concretar («una responsabilidad por módulo», «los nombres dicen lo que son») no es mala, pero no esperes que se cumpla siempre: va en `CLAUDE.md` como orientación, en un bloque propio con su carpeta (`Orientación (src/…):`), para que nadie la cuente como regla comprobable; y lo que te importe de ella, concreto, en una regla aparte.

Cuando una regla general se incumple por primera vez, ese es el momento de concretarla: ya sabes qué símbolo nombrar.

*Cómo saber si se cumple:* puedes escribir el hallazgo que la incumple como «`<fichero>:<línea>` incumple «`<regla>`» porque `<hecho>`», y `<hecho>` se comprueba mirando el código, sin opinar. Si `<hecho>` necesita «demasiado», «poco claro» o «creo», la regla no es comprobable.

*Antes* (aip-runner, `scoped_hints`, condiciones de Until):
> En el modelo, el Loop guarda su condición en una dataclass congelada con los mismos campos que la condición de una agregación (respuesta, operador, valor, barra), y Aggregate y Until comparten esa dataclass; la barra se guarda también como está escrita.

El agente guardó la condición del bucle en campos sueltos y, para reutilizar el resolutor, fabricó una agregación ficticia en el runner. La regla no nombraba la dataclass, así que «comparten» admitía muchas lecturas.

*Después*:
> - Define en `src/aipr/model.py` una dataclass congelada `Condition` con respuesta, operador, valor, barra y la barra como está escrita.
> - Usa `Condition` como el campo de la condición en `Aggregation` y en `Loop`; no guardes sus partes como campos sueltos de `Loop`.

### G5 · Si prohíbes, di qué se hace en su lugar

Una prohibición sola deja al agente sin camino y le invita a la variante más cercana de lo prohibido. Escribe primero lo que se hace y después, si hace falta, lo que no: «Haz X; no hagas Y». Las prohibiciones absolutas que no tienen alternativa (no añadir dependencias) son la excepción; casi siempre son algo que solo cambia una persona y ya lo para Lictor.

*Cómo saber si se cumple:* toda línea de regla con «no», «nunca», «sin» o «ningún» tiene en la misma línea una acción en positivo. Las frases de datos («la traza de texto no cambia») no cuentan. La acción en positivo dice qué se usa, o dónde se hace, en su lugar. «Hazlo fuera», «hazlo sin» o «que funcione igual» solo dan la vuelta a la prohibición y no cuentan. Si no sabes la alternativa, deja la prohibición sola y dilo (en una reescritura, en la última columna).

*Antes* (aip-runner, `scoped_hints` de Aggregate):
> En el modelo es un paso de tipo aggregate (dataclass congelada) con sus agregaciones (nombre, modo, fuente, operador, valor, barra y línea) y la clave de Produce, que no lleva tipo.

El agente guardó la clave de Produce con un tipo inventado, la cadena `"aggregate"`. «Que no lleva tipo» decía qué no tenía, no cómo se guardaba.

*Después*:
> - Representa Aggregate como un paso de tipo `aggregate`, dataclass congelada, con sus agregaciones (nombre, modo, fuente, operador, valor, barra y línea).
> - Guarda la clave de Produce de un Aggregate solo con su nombre, sin tipo.

### G6 · Si cambia algo que ya existe, nombra lo que se retira

Cuando la regla corrige código que ya está en el repositorio, nombra lo que hay (el atributo, la función, el atajo), di que se retira y que no se mantiene al lado, y di qué tiene que seguir pasando. Sin esto, el agente añade lo nuevo junto a lo viejo, todo sigue en verde y la regla parece cumplida.

Esta regla no se puede aplicar la primera vez que escribes una pista: lo que sobra nace en un verde. Se aplica después de un run, cuando has visto en el diff lo que el agente dejó, y antes del siguiente.

*Cómo saber si se cumple:* si el código ya hace de otra manera lo que la regla pide, la regla nombra lo que se retira; y cada símbolo que manda retirar existe hoy en el código, con ese nombre.

*Antes*: la regla de G2, que seguía igual cuando el agente ya había escrito el atajo, y no lo nombraba. En los verdes siguientes con esa regla, el atajo siguió ahí.

*Después* (aip-runner, `scoped_hints`, tal como se escribió; en esa tanda el agente retiró el atajo):
> Retira del parser y del modelo el atajo actual: el nombre de un bucle ya no se sustituye por el de su primer paso y Step deja de tener loop_entry y loop_exit; un Next_Step o una rama que nombra un bucle apunta al nodo Loop, y el runner y el validador recorren el bucle a partir de ese nodo. No mantengas el atajo al lado; los escenarios de loop.feature tienen que seguir pasando.

Con G3 serían cuatro líneas; aun así, es el modelo de esta regla.

### G7 · Con alcance: solo la oye quien la necesita

Lo que vale para unos escenarios va en una entrada de `scoped_hints` con sus `paths` (carpetas o ficheros de `features/`, por prefijo y sin comodines), no en `hints`. Lo que solo necesita el driver (cómo escribir los tests de aceptación) va con `"roles": ["driver"]`; lo que solo necesitan el implementador y el refactor (cómo escribir sus tests unitarios), con `["implement", "refactor"]`. Una regla sobre la forma del código de producción (dónde vive una pieza, cómo se llama, el modelo y sus campos) va sin `roles`: el driver escribe la interfaz sobre la que se construye cada verde, y lo que deja sellado con otro nombre u otra forma ya no lo cambia el implementador. Dentro de la regla, nombra la carpeta del código a la que se aplica (G4). `hints` llega entero a cada prompt: cuanto más lleva, más fácil es que una regla quede enterrada.

*Cómo saber si se cumple:* `hints` no menciona ningún hito, `.feature` ni papel concreto; ninguna entrada de `scoped_hints` se dirige a un papel en su texto («DRIVER:…») en vez de con `roles`; y `lictor doctor` no avisa de ninguna ruta sin `.feature`.

*Antes* (aip-runner, `hints`): un solo párrafo de 8 466 caracteres y 55 frases que empezaba por «DRIVER, lo primero:…», seguía con la interfaz de la CLI, los formatos de la traza, los códigos de diagnóstico de los bucles y, en la frase 45 de 55, la regla del modelo de G2. Las notas del driver llegaban al implementador y la regla del modelo, a todos los escenarios.

*Después*:
> `hints`: la interfaz común (dónde vive el código, la firma de `main`, los códigos de salida).
> `scoped_hints[0]`, `roles: ["driver"]`, `paths: ["features/"]`: cómo listar los escenarios sin test y escribir el de cada uno.
> `scoped_hints[1]`, `paths: ["features/loop.feature", "features/loop_run.feature"]`: las tres líneas de G2.

### G8 · Las reglas de los tests, aparte

Escribe las reglas de los tests en su propio bloque, con la carpeta a la que se aplican (`tests/unit/`, `tests/acceptance/`), separadas de las del código. Las del implementador (sus tests unitarios) y las del driver (los de aceptación) no son las mismas; las del driver van con `roles: ["driver"]`. Si una regla de los tests se puede comprobar con un programa (nombres de fichero, tipos), es un control (sección 1, fila 2).

*Cómo saber si se cumple:* cada línea de regla está bajo un título que dice si es del código o de los tests, con su carpeta; ninguna queda suelta ni bajo un título que valga para los dos. Las de orientación (G4) van bajo su título de orientación, con su carpeta.

*Antes* (aip-runner, reglas del proyecto):
> Design: one responsibility per module and function; step executors are chosen from a registry keyed by step kind (strategy), and gates are a list run in order (chain), not long if/elif chains.

Estaba escrita para el código. Un fichero de tests probaba cinco capas con el nombre de una, y la regla no decía si iba con él. Ni el implementador ni ninguna revisión lo vio. Si quieres la regla también en los tests, es otra línea, en su bloque: la decides tú, no sale sola de la del código.

*Después*:
> Reglas del código (`src/aipr/`):
> - Elige el ejecutor de un paso en un registro por tipo de paso, no con una cadena de `if`/`elif`.
>
> Reglas de los tests (`tests/unit/`):
> - Pon cada test en el módulo de tests de la capa que prueba (`test_parser.py`, `test_validator.py`, `test_runner.py`…), y nombra cada módulo por lo que prueba.

### G9 · Nada opcional, nada a criterio, nada de flujo

No escribas «puede», «si quieres», «cuando convenga», «considera»: lo opcional no se hace, y el refactor solo trabaja en lo que cambió su escenario. Si lo quieres, es una regla; si no, no lo escribas. No escribas en `hints` instrucciones de flujo («haz commit», «pregunta antes de…», «para y di qué falta»); en `CLAUDE.md` van en su bloque de flujo, fuera de las reglas del código (sección 1).

*Cómo saber si se cumple:* ninguna línea de regla lleva un verbo modal de permiso; ninguna línea de `hints` ni de las reglas del código de `CLAUDE.md` da una instrucción sobre git, PR o preguntas.

*Antes* (reglas de un proyecto, resumido):
> Si es un detalle de comportamiento, haz lo que hace Google Cloud; si no tiene equivalente, AWS o Azure. Si toca el modelo de datos o la API, para y di qué falta decidir.

*Después*: la primera parte, en las reglas del código de `CLAUDE.md` como está (es una regla, con su alternativa). La segunda no va en `hints`: el agente de Lictor ya tiene una marca para declarar lo que falta decidir. En `CLAUDE.md` se queda, en el bloque de flujo, porque tus sesiones con una persona sí pueden parar y preguntar.

## 3. Antes de lanzar el run

1. Pasa cada regla por la sección 1. Lo que sea comportamiento, conviértelo en escenario; lo que sea estructura, en test: cómo se escribe y a qué escenario se ata está en la subsección «Una regla de estructura, como test» de la [skill `lictor`](https://github.com/jmorenobl/lictor/blob/master/src/lictor/skill/body.md), y [`examples/structure-rules/`](../examples/structure-rules/) trae un módulo probado por cada forma de regla.
2. Pasa cada línea que quede por G1–G9 con su «cómo saber si se cumple». La skill `lictor` lleva las nueve reglas con su prueba y las aplica contigo.
3. `lictor doctor` dice en «Indicaciones» el tamaño de cada texto frente al máximo (10 000 caracteres) y avisa de una ruta de `scoped_hints` que no contiene ningún `.feature`. No juzga cómo está escrita una regla: eso lo haces tú, o la skill contigo.

## 4. Reescribir unas reglas que ya existen

Cuando reescribes las reglas de un proyecto con esta guía, no añadas información que no tenías: transforma la forma (G2–G9) y el sitio (sección 1). Si una regla pide un símbolo que el original no nombra (G4), una alternativa que no da (G5) o algo que retirar (G6), ponlo solo si lo sabes por el código del momento, y dilo en la última columna; un nombre que eliges tú también es información añadida. Los ejemplos de esta guía no son datos de tu proyecto: un nombre, un fichero o una excepción que saques de ellos (`Condition`, `LeaseLost`) también es información añadida. No conviertas en regla de los tests una regla escrita para el código, ni al revés: sepáralas (G8) solo si el original habla de las dos. Si una regla no se puede hacer comprobable (G4), déjala como orientación y dilo. Si dos frases del original dicen cosas distintas de lo mismo, no elijas entre ellas: escribe lo que comparten y di el choque en la última columna; lo decide la persona. Reescribe en el idioma del original: cambiar el idioma no es cambiar la forma. Si el destino es un escenario, un control o un test que todavía no existe, escribe también la regla, en su bloque. Escribe una fila por regla original:

| Original | Destino (escenario, control, test, `CLAUDE.md`, `hints`, `scoped_hints[i]`) | Reescrita (una línea por regla) | Reglas aplicadas (G…) | Añade información (no / sí: cuál y de dónde) |
|:--|:--|:--|:--|:--|

## 5. Lo que esta guía no promete

Que el agente cumple más a menudo una pista bien escrita es lo que esperamos, por lo visto en unos pocos proyectos; todavía no está medido, y en ningún caso es siempre. Nada en el run comprueba una pista: lo que tiene que cumplirse siempre es un escenario, un test o un control (sección 1). La guía ayuda a que una regla llegue clara y a que, si se incumple, se vea al revisar el diff.
