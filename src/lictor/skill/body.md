Lictor implementa escenarios Gherkin con un agente y los verifica de forma determinista. Tú
ayudas a la persona antes y después de un run. **La persona decide el contrato; Lictor escribe
los tests y el código.**

## Límites

- No escribas tests, ni el driver (`paths.driver` de `lictor.json`), ni código de la aplicación.
  Si la persona lo pide, explica que el driver lo escribe y lo sella Lictor, y que si el código
  ya existe y cumple escenarios, Lictor escribe sus tests y lo prueba por su cuenta cuando puede;
  lo que no pueda probar se lo pregunta a la persona cuando acaba lo demás.
- No lances `lictor run`: es largo, gasta cuota y la persona tiene que verlo. Dale el comando.
- No hagas commits ni lances `lictor register`: propón el comando y explica qué afirma.
- No contestes por la persona una pausa que espera su decisión o su afirmación (`--conflict`,
  `--assert`, `--no-assert`): explícale qué decide y dale la orden.
- No toques `.lictor/`. No escribas ni cambies `features/` ni `lictor.json` sin enseñar antes el
  texto y que la persona lo apruebe.
- Lo que se puede comprobar sin un modelo lo comprueba `lictor doctor`: lánzalo en vez de validar
  a mano.

<!-- lictor: perfil -->

## 1. Preparar el proyecto

Si el proyecto aún no tiene manifiesto, si nadie ha decidido por dónde se entra en él o si sus tests
necesitan un servicio que `lictor.json` no declara, empieza por la skill `lictor-bootstrap` (en
Claude Code, /lictor-bootstrap; si no está, `lictor skill --show --name bootstrap`): deja la base
puesta y comprobada, y vuelve aquí. Si no, sigue la parte del perfil, arriba. Vale para cualquier
perfil:

- Lo que el agente no puede tocar se decide antes del run: las dependencias, el manifiesto y el
  lockfile del proyecto, la pipeline. Esas rutas solo las cambia una persona; si un escenario solo
  se cumple cambiando una, el run para con exit 10 y la nombra.
- La interfaz pública que fijes ahora (módulo, función, firma) va luego en `hints`.

## 2. Redactar los escenarios con la persona

Propón, pregunta y **espera a que apruebe** antes de escribir el fichero.

Lo que Lictor exige, y `lictor doctor` comprueba:

- `features/<nombre>.feature`, con `# language: es` en la primera línea si va en español.
- Una etiqueta `@PREFIJO-NNN` por escenario, única en todo `features/`, y ninguna en la
  característica ni en las reglas.
- Sin `Esquema del escenario` (`Scenario Outline`): un valor por escenario, o una tabla dentro de
  un escenario.

Lo que funciona:

- Los valores literales entre comillas en los pasos.
- Un comportamiento nuevo por escenario. Los que el mismo código ya cumple salen en verde sin
  llamar al agente (verdes colaterales): el coste lo marcan los escenarios que introducen algo
  nuevo, no su número, así que no ahorres escenarios por coste.
- Un rechazo comprueba el código de salida o la excepción, y un fragmento fijo del mensaje. Si
  el mensaje se traduce, un código de error del dominio (`Entonces se rechaza con el código
  "IMPORTE_NEGATIVO"`).
- Los límites: el menor y el mayor valor válidos, y el primero inválido de cada lado.
- Un paso, un valor entre comillas, o textos que no empiecen por el entero de otro paso del mismo
  tipo: con los valores como huecos, `el préstamo dura "X" días` también casa con `el préstamo dura
  "X" días y su prórroga "Y" días`. `doctor` lo avisa.
- Lo que el escenario busca dentro de un resultado («el del escenario "ABC-006"») lo elige el
  Entonces, no el Cuando: el Cuando solo llama a la interfaz y guarda lo que devuelve. Con los
  stubs, ese elemento no existe, y si el Cuando falla al buscarlo el driver se rechaza.
- Un Entonces negativo («ninguna entrada contiene…», «sigue igual») comprueba en el mismo
  Entonces algo que la acción sí cambia o que sí está, con un dato del escenario (cuántos hay).
  Sin eso, una implementación que no hace nada lo cumple, y el informe lo marca en «Tests que
  prueba un solo valor» o «Tests aceptados sin comprobar».
- Un carácter que no se ve (un espacio de anchura cero, una marca de orden de bytes) o una letra
  con su acento aparte va como escape en el texto del paso (`"Ana\u200bLuz"`), y `hints` dice que
  el driver lo convierte: escrito tal cual no se ve al revisar, y un editor puede quitarlo o
  cambiarlo al guardar. `doctor` lo avisa.
- El dato de un Dado no coincide con el valor por defecto del parámetro que alimenta (o al menos
  un escenario usa otro): si coincide, el Dado no tiene efecto visible, y una implementación que
  ignora el parámetro pasa igual.
- Una tabla de decisión cerrada (todos los pares prohibidos de una máquina de estados) es un
  escenario con una tabla que los enumera, no una regla en `hints`.

**El orden importa.** Un run toma los ficheros por ruta, en orden alfabético (`doctor` lo dice
en «Escenarios»), y dentro de cada fichero los escenarios en su orden. El primer escenario de un
fichero paga lo que su fichero necesita y los anteriores no dejaron construido. Si el primero no
puede pedir menos que una pieza entera (un modelo con su servicio), casi todo el fichero sale
después en verde colateral, sin rojo ni refactor propios: parte el fichero (uno mínimo con la pieza
y su lectura, y otro con el resto) y nómbralos para que el mínimo vaya antes (`01-base.feature`).

**`features/` acumula.** Es el contrato del proyecto, no la lista del run en curso: un escenario ya
integrado se queda y se vuelve a ejecutar en cada intento (es su no regresión). Retirar un
comportamiento es quitar su escenario en un commit de la persona: `doctor` lo avisa, y el
siguiente run quita su test del driver y lo deja escrito (si la persona quitó el test en el mismo
commit, solo lo deja escrito). Lánzalo justo después: hasta entonces, la aceptación puede no
cargar.

**Comportamiento o interfaz:**

- Lo que debe cumplirse es un escenario. Es lo único que Lictor verifica.
- Dónde vive cada función, su firma y cómo se llama desde un test es interfaz, y va en `hints`.
  `hints` llega a los prompts como contexto y nadie lo verifica: una regla escrita solo ahí
  («nunca termina el proceso») puede incumplirse sin que nada lo detecte. Si importa, que sea un
  escenario.
- En el Gherkin no va interfaz: ni módulos ni funciones.
- Si `hints` remite a un fichero de indicaciones (lo que ese fichero diga vale como si estuviera
  aquí), en `hints` va solo dónde está y qué hito es: nunca una decisión que el fichero también
  tome. Si se contradicen, el prompt dice que vale el fichero, y nada avisa del choque.
- Lo que `hints` deja como opcional («puede pasar a…») no se hace: el refactor trabaja solo en lo
  que cambió su escenario. Lo que se quiera, como escenario o como regla obligatoria.

**Lo que ningún escenario prueba**, y queda para la revisión de la persona o para sus propios
tests en una ruta protegida, con su control:

- La capa que no se prueba con escenarios (vistas, formularios, permisos en la vista): tests de la
  persona en `paths.protected` que el agente tiene que hacer pasar, cada uno atado al escenario
  que trae su pieza (abajo). Con `"max_skipped": 0` en su control, `lictor check` no admite al
  cerrar el hito un salto que no espera a ningún escenario.
- Una transacción: solo se prueba haciendo fallar lo que va después dentro de ella, y cada test ya
  corre dentro de una. Si un servicio escribe más de una fila, que lo diga `hints`, y que lo pruebe
  un test de la persona que haga fallar la segunda escritura.
- Un id que coincide con el de otra tabla: con bases de datos vacías, la primera fila de cada
  tabla suele tener el mismo id, y guardar uno en lugar del otro pasa todos los tests. Que algún
  test cree antes otras filas, para que los ids no coincidan.

**Lo obligatorio que no es un Entonces** (un unitario que pides, una regla de arquitectura, lo
que decide un README): un test de la persona, fuera de lo que escribe el agente
(`paths.protected`), en un control JUnit que bloquea en cada intento (`"mode": "block"`,
`"stage": "attempt"`), atado al escenario que trae su pieza. Pedirlo solo en `hints` no basta: un
run puede acabar en verde sin escribirlo, y lo que se escribe en un intento que va a cuarentena se
pierde con él.

- Lictor pasa a cada orden de los controles la variable `LICTOR_DUE`, con los ID de los
  escenarios que ya deben cumplirse, separados por espacios. El test salta con el motivo
  `lictor: espera a <ID>` mientras su ID no esté en la variable **y la variable exista**. Vacía no
  es ausente: en el primer run existe y está vacía, y todo test que espera salta; sin ella (la CI
  del proyecto, fuera de Lictor) todo test corre. Tras los dos puntos puedes seguir con texto
  libre: `lictor: espera a MAX-001: la tabla de tarifas`.
- Cuando su escenario ya toca, corre: el implementador de ese escenario lo oye, y su intento no se
  acepta hasta que pase. Un test que salta cuando ya le tocaba, que espera a un escenario que no
  está en `features/` o con la marca mal escrita, hace fallar su control. Antes de dar por verde
  sin agente un escenario al que espera (un colateral, uno que ya se cumplía), Lictor vuelve a
  correr esos controles con él en la lista, y si el test no pasa lo deja pendiente.
- Átalo al escenario que trae la pieza, no a uno anterior: el driver lee esos tests para fijar
  los nombres de la interfaz, y un test que espera a un escenario que nadie implementa en el run
  para el final con exit 10.
- Un test, una espera: cada test (o cada fichero, si salta entero) espera a un solo escenario.
  Si un salto que cubre muchos tests espera a A y dentro hay tests que esperan a B, mientras A no
  toca solo se ve que esperan a A: B puede pasar a verde sin agente sin que su test corra, y si A
  no se implementa en el run, B se queda verde con su test sin correr. Lictor no puede verlo.
- Cada decisión de un README o de la conversación necesita un escenario o, si no lo merece, un
  test así. Lo que solo está en prosa no lo verifica nadie.
- Explica el patrón a la persona, no en `hints`: si `hints` describe cómo se salta un test, el
  aviso de `doctor` sobre lo que el perfil prohíbe al agente puede saltar, aunque el salto sea de
  la persona.
- `lictor check` con trabajo abierto dice cuántos casos esperan a cada escenario sin fallar; con
  todo en verde, todo test corre. En un clon superficial no ve los verdes, no fija la variable y
  corre todos.

**Una regla de estructura, como test.** Una regla de arquitectura que un programa puede decidir
leyendo el código, o lo que el código construye, es uno de esos tests de la persona; el código de
cada forma está en la parte del perfil.

1. **¿Es de estructura?** Lo es si un programa la decide sin juzgar: qué importa cada módulo,
   dónde vive una capacidad, la forma del modelo, cómo se llama una clase. Si hay que juzgar («una
   responsabilidad por módulo», «los nombres dicen lo que son»), es texto.
2. **¿Ya se cumple en HEAD?** Entonces el test no lleva marca y vale desde ya, en cada intento.
   Si no se cumple, o habla de una pieza que aún no existe, espera al primer escenario pendiente
   cuya implementación no puede estar bien sin la regla (el que trae la pieza nueva, no el
   primero que toca la vieja), en el orden en que el run los toma («Orden de los escenarios» de
   `lictor doctor`). Nunca a uno verde: estaría vencido y el run no arrancaría. Si ningún
   escenario pendiente la toca, no es trabajo de este run: que la persona arregle el código antes,
   o escribe el escenario. El vehículo carga con todo el cambio, también el de lo que ya era verde.
3. **Que no dependa de cómo se llamen las cosas** que la regla no nombra. Primero lo que el código
   produce (llama a la interfaz y mira el resultado), después la introspección (que un tipo sea un
   registro inmutable, que dos tipos compartan otro, bajando por todos los argumentos de cada
   tipo), y por último los nombres. Pide lo que la regla dice, no más: que compartan uno, no que
   sea el único. Una prohibición nombra lo que retira **y existe en HEAD**; no adivina por sufijo
   cómo se llamarán las copias que aún no existen: lo nuevo se pide en positivo. Todo nombre que
   el test exige y no existe en HEAD está en el texto de la regla, o el test lo busca por su tipo.
   Buscar un nombre por todo el árbol falla en falso: el mismo nombre puede existir con razón en
   otra parte.
4. **El mensaje del fallo es lo que el agente lee.** Lictor guarda 300 caracteres del mensaje de
   cada caso y quita el centro; en ellos van también el nombre de la excepción y la comparación
   que añade el ejecutor. Primero la regla en imperativo y qué retirar, en una frase; las listas
   (los campos, la cadena de importaciones), detrás. De una herramienta, solo las líneas del
   incumplimiento, nunca su informe entero. La regla en texto vive en un solo sitio (`hints`, o el
   fichero al que remite); el mensaje la cita.
5. **Una regla por fichero, una espera por fichero.**
6. **Míralo fallar una vez** sobre código que la rompe, y pasar sobre código que la cumple, antes
   de confirmarlo: un test de estructura que no falla nunca no lo juzga nadie.
7. **La CI del proyecto** corre el test sin la variable: desde el commit que lo añade hasta el
   verde de su vehículo, está en rojo por él. Es lo esperado; díselo a la persona.
8. **Si el vehículo acaba en cuarentena** (exit 30, 10 u 11, con el test nombrado bajo su
   escenario), los otros verdes de la tanda no han pasado la regla: no se lanza la tanda siguiente
   hasta resolverlo.

**Lo que no es un escenario:** si algo solo se cumple cambiando una ruta que solo puede tocar una
persona (una pipeline, una dependencia, la configuración de una herramienta), díselo:
«eso es configuración tuya, no un escenario». Lictor no puede verificarlo y el run pararía con
exit 10. Que lo haga la persona antes del run.

**Pregunta por los huecos.** Cada caso sin escenario lo decide el agente: díselo así a la
persona, y en cada pregunta da tu recomendación y deja que decida ella.

- Toda entrada: mayúsculas y minúsculas, espacios alrededor, vacía; y el valor que es inválido
  por dos motivos (un número romano `MMMM`: ¿fuera de rango o mal formado?).
- Números escritos como texto: ceros a la izquierda (`01`), signo (`+7`, `-7`), espacios (`" 7"`),
  decimales y lo que no es un número. Las conversiones del lenguaje suelen aceptar más de lo que la
  persona espera.
- Una CLI: el código de salida de cada error y el formato completo del mensaje de error (qué
  stream, qué texto fijo, en qué idioma). La biblioteca de argumentos añade el suyo: argparse
  antepone un `usage:` en inglés, y el resultado mezcla idiomas si nadie lo decide. Qué hacen
  `--help`, una orden desconocida y los argumentos de más o de menos.
- Una entrada que se valida o se convierte: los prefijos o formatos que existen pero no se aceptan
  (un documento de otro tipo, una variante antigua del formato), y los espacios alrededor, que la
  shell no produce pero `main(argv)` o una librería sí reciben.
- Una librería: qué excepción y con qué mensaje; los tipos no válidos.

**Antes de escribir `features/`**, cruza cada decisión aprobada en la conversación con los
escenarios del borrador, y nombra las que no tienen ninguno: «Ñ, O y U no tienen escenario: añado
uno o quedan a criterio del agente». Lo que solo se decidió hablando no existe para Lictor: si no
hay escenario, el agente puede decidir lo contrario, y la verificación no lo ve. Que la persona
elija para cada una, y que quedarse a criterio del agente sea una decisión suya, dicha.

Después de escribir: `lictor doctor`, que en «Escenarios» valida los features. Arregla con la
persona lo marcado con ✗; un ⚠ (un fichero vacío, una característica sin escenarios) no impide
ejecutar, y el run lo salta.

## 3. Configurar

1. `lictor init`, si no está hecho: escribe `lictor.json`, añade `.lictor/` al `.gitignore` e
   instala los esbozos de esta skill y de `lictor-bootstrap` en `.claude/skills/`. Imprime lo que decidió: el perfil,
   el modelo, el `hints` que escribió y lo que añadió al `.gitignore`. Revisa con la persona:
   - `backend.model`: el modelo de cada papel (`driver`, `implement`, `refactor`), el mismo
     para los tres al iniciar; basta con escribir los papeles que cambian. `backend.effort`, si
     la persona lo quiere, el esfuerzo de cada papel (`low`, `medium`, `high`, `xhigh` o `max`).
     Qué esfuerzos admite un modelo, y cuál usa por defecto, depende del modelo: «—» en el
     informe es el esfuerzo por defecto de ese modelo, que no es el mismo en todos.
     «Por papel y modelo» de `report.md` da el coste de cada uno, para comparar ejecuciones.
   - `hints`: ajústalo al proyecto. Dónde vive el código, la interfaz y cómo se prueba. Lo que la
     persona quiera decirle al agente para esta tarea va aquí; caduca con la tarea.
   - `hints` llega entero a cada prompt y tiene un máximo de 10 000 caracteres. Lo que vale solo
     para unos escenarios (un bloque por hito, la plantilla de un `.feature`) va en
     `scoped_hints`: una lista de `{"paths": [...], "text": "...", "roles": [...]}`. `paths` son
     carpetas o ficheros de `features/`, por prefijo y sin comodines; un texto que vale para
     varios hitos lleva todas sus rutas, en vez de remitir de uno a otro. `roles` (`driver`,
     `implement`, `refactor`) lo limita: `["driver"]` para las notas del driver; sin `roles`, lo
     oyen los tres. Cada texto, como mucho 10 000 caracteres. El implementador y el refactor oyen
     el común y las entradas de su `.feature`; el driver, las de los ficheros que escribe; si
     chocan, gana la entrada. `lictor doctor` dice en «Indicaciones» cuánto ocupa cada texto y
     avisa de una ruta que no contiene ningún `.feature`.
   - **Reglas del proyecto** (todo lo que quieres del código y no dice un escenario). La guía
     entera, con un antes y un después de proyectos reales para cada regla, está en
     <https://github.com/jmorenobl/lictor/blob/master/docs/writing-rules.md>; aquí van el sitio de
     cada regla y las nueve reglas con su prueba, que aplicas con la persona. Al adoptar, lee con
     ella las reglas que ya tiene (`AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`, unas normas en
     `docs/`) y pásalas por las dos listas.

     **Dónde va cada regla.** Hazte las preguntas en orden; la primera que contesta «sí» decide:

     1. ¿Se ve desde fuera (una salida, un código de salida, un mensaje, un diagnóstico, lo que se
        guarda)? **Un escenario** de `features/`.
     2. ¿Ya la comprueba un control del perfil (tipos, lint, formato, complejidad, duplicación,
        nombres de fichero de sonda, patrones prohibidos)? **En la configuración del control**, no
        en texto; si no cubre lo que quieres, cambia el control en `lictor.json`.
     3. ¿La puede comprobar un programa leyendo el código (qué importa cada módulo, la forma del
        modelo, que un símbolo no exista)? **Un test de la persona** en `paths.protected`, atado al
        escenario que trae la pieza («Una regla de estructura, como test», en la sección 2).
     4. ¿Vale para todo el proyecto y dura más que esta tanda (idioma, bibliotecas, capas, estilo de
        los tests)? **El `CLAUDE.md` del proyecto**, o un fichero que importa.
     5. ¿Vale solo para esta tanda, unos escenarios o un papel? **`hints`** si vale para todo el run
        y los tres papeles; **`scoped_hints`** si es de unas rutas de `features/` o de un papel
        (`roles`).

     Las filas 1 a 3 comprueban la regla; las 4 y 5 se la dicen al agente, y una regla de la fila 3
     suele llevar también su línea de texto. El entorno del agente carga el `CLAUDE.md` (o el
     `AGENTS.md`) versionado tal como está en el commit del que parte el run, en cada llamada;
     Lictor no lo copia ni lo lee para el prompt, y el agente no puede cambiarlo ni lo que importa.
     Lo que se deja «a criterio» y las instrucciones de flujo (commit, PR, preguntar) no son reglas
     del código: en `CLAUDE.md`, en un bloque de flujo aparte, que el prompt de cada agente dice
     que no se aplica; en `hints`, nunca. Si dos ficheros se contradicen o uno está desfasado,
     pregunta cuál vale.

     **Las reglas de una pista**, para `hints`, `scoped_hints` y las reglas de código de
     `CLAUDE.md`. Los datos (dónde vive el código, la firma de la CLI) pueden describir, en su
     propio bloque; las reglas pasan las nueve pruebas:

     - **G1 · Cada regla vive en un solo sitio.** Se cumple si: buscas la regla por su palabra clave
       en `CLAUDE.md`, en lo que importa, en `hints` y en `scoped_hints`, y su texto aparece una
       sola vez. El test o el control que la comprueba no cuenta como copia.
     - **G2 · En imperativo, dirigida al agente.** Se cumple si: el verbo principal de la línea es
       un imperativo dirigido al agente. Delante solo puede llevar el sitio o la condición («En
       `tasks.py`, llama…», «Cuando escribas por segunda vez…, extrae…») o un «No».
     - **G3 · Una regla por línea, y cada bloque con su título.** Se cumple si: en ninguna línea que
       empieza por `- ` se puede cumplir una parte e incumplir otra que pediría un arreglo distinto.
       Los campos de una misma estructura y el par «haz X; no hagas Y» cuentan como una sola cosa.
     - **G4 · Comprobable: nombra el sitio, el símbolo y la forma.** Se cumple si: puedes escribir
       el hallazgo que la incumple como «`<fichero>:<línea>` incumple «`<regla>`» porque `<hecho>`»,
       y `<hecho>` se comprueba mirando el código, sin opinar. Si `<hecho>` necesita «demasiado»,
       «poco claro» o «creo», la regla no es comprobable.
     - **G5 · Si prohíbes, di qué se hace en su lugar.** Se cumple si: toda línea de regla con «no»,
       «nunca», «sin» o «ningún» tiene en la misma línea una acción en positivo. Las frases de datos
       («la traza de texto no cambia») no cuentan. La acción en positivo dice qué se usa, o dónde se
       hace, en su lugar. «Hazlo fuera», «hazlo sin» o «que funcione igual» solo dan la vuelta a la
       prohibición y no cuentan. Si no sabes la alternativa, deja la prohibición sola y dilo (en una
       reescritura, en la última columna).
     - **G6 · Si cambia algo que ya existe, nombra lo que se retira.** Se cumple si: si el código ya
       hace de otra manera lo que la regla pide, la regla nombra lo que se retira; y cada símbolo
       que manda retirar existe hoy en el código, con ese nombre.
     - **G7 · Con alcance: solo la oye quien la necesita.** Se cumple si: `hints` no menciona ningún
       hito, `.feature` ni papel concreto; ninguna entrada de `scoped_hints` se dirige a un papel en
       su texto («DRIVER:…») en vez de con `roles`; y `lictor doctor` no avisa de ninguna ruta sin
       `.feature`.
     - **G8 · Las reglas de los tests, aparte.** Se cumple si: cada línea de regla está bajo un
       título que dice si es del código o de los tests, con su carpeta; ninguna queda suelta ni bajo
       un título que valga para los dos. Las de orientación (G4) van bajo su título de orientación,
       con su carpeta.
     - **G9 · Nada opcional, nada a criterio, nada de flujo.** Se cumple si: ninguna línea de regla
       lleva un verbo modal de permiso; ninguna línea de `hints` ni de las reglas del código de
       `CLAUDE.md` da una instrucción sobre git, PR o preguntas.

     Lictor no comprueba ninguna de estas reglas en el run: lo que tiene que cumplirse siempre es un
     escenario, un test o un control.
     Una regla de preguntas (G9), como «para y di qué falta decidir», el agente la cumple
     preguntando en su respuesta, que Lictor no lee, y cada pregunta gasta un intento: Lictor ya le
     dice cómo parar, declarando el conflicto con su marca y lo que falta decidir en `reason`.
   - **El arnés del agente.** El agente de `run` trabaja con las skills, subagentes, plugins,
     MCP, hooks e instrucciones de la persona, como los tenga; Lictor solo deja fuera sus propias
     skills. Dile que las reglas `allow` que quiera para el agente van en sus ajustes de usuario
     (`~/.claude/settings.json`): las de `.claude/settings.json` del proyecto y las de
     `.claude/settings.local.json` no se aplican en un run, porque la CLI las ignora en una
     carpeta que la persona no ha aprobado y el agente trabaja en una copia nueva cada vez; sus
     `deny`, `ask` y hooks sí se aplican. Una herramienta de un servidor MCP solo corre si una
     regla `allow` de sus ajustes de usuario la nombra. `lictor doctor` dice en «Arnés del
     agente» y «Rutas del arnés» lo que llega y avisa de las reglas `allow` que no se aplicarán.
     En «Contexto de partida» dice con cuántos tokens empezó cada llamada del último run que lo
     midió, y cuántos, al menos, no eran del prompt de Lictor. No es el coste del arnés: ahí van
     también la base del backend, que no se quita, y las instrucciones; no le prometas un ahorro.
     Debajo dice qué puede quitar en su configuración: enséñaselo y que decida, no lo cambies tú.
     `lictor doctor --json` da lo mismo como dato (`start_context`; `null` es «sin medir»).
     Lo que el arnés deja en la copia sin que el agente lo pida (la memoria de un subagente con
     `memory: project` en `.claude/agent-memory/`, la caché de una herramienta) entra en el
     intento, y `L0-rutas` lo rechaza; si se repite, el run para con 10: que la persona lo ignore
     en el `.gitignore` del proyecto. Si un hook suyo reescribe órdenes, que las deje como están
     cuando la variable `LICTOR_AGENT_ROLE` está definida: si reescribe una orden que Lictor
     concede y la CLI la deniega, el run para con 40 sin gastar el intento.
   - **Puntos de entrada, servicios y base de pruebas** (`entry_points`, `services`, `base`). Con un
     punto declarado, el test de un escenario que lo nombra tiene que entrar por él. Al redactar,
     usa los literales de su `named_by` donde importe por dónde se entra. `lictor doctor` dice en
     «Puntos de entrada» qué nombra cada uno y en «Base de pruebas» si falla sin cada servicio. Cómo
     se declaran: `lictor skill --show --name bootstrap --part entradas`, y `piezas` y `base`.
   - **La rama a la que se integra** (`api.base`). Pregunta adónde va el trabajo (`origin/main`, de
     ordinario) y escríbelo: `"api": {"base": "origin/main"}`. Cada run compara la API pública con
     el punto en que el trabajo salió de esa rama, no con su propio arranque, así que la segunda
     tanda de un trabajo ve lo que rompió la primera; `lictor check` la usa también, y dice qué
     cambió desde ahí sin que ningún control lo ejecutara. Lo que la persona acepta romper va en
     `api.accepted`. En un clon superficial, `lictor doctor` pide traer más historia. Sin el
     control `api` activo, `api.base` no se acepta: quítalo, o deja el control.
   - No propongas escribir `driver_hints` (en `acceptance`) si el perfil las declara: son las
     instrucciones de su oráculo, Lictor rechaza un `lictor.json` que lo haga, y lo propio del
     proyecto va en `hints`. Si el perfil no las declara, su parte dice qué poner ahí.
   - Los `controls` salen del perfil en cada carga. En `lictor.json` solo van los cambios por `id`:
     con el de un control del perfil cambian solo los campos escritos (`{"id": "unit",
     "timeout_s": 900}`), `"enabled": false` lo quita y otro `id` añade un control, con `level`,
     `report` y `run`.
   - Un control puede leer la ejecución de otro en vez de ejecutar un comando propio: tiene
     `reads` (el control cuya ejecución lee) y `adds` (los argumentos que ese control recibe), y
     no tiene `run`. Así una misma suite corre una vez y dos controles la juzgan: uno, si los
     tests pasan, y el otro, su puntuación. Quitar el control leído, o dejarlo solo en `check`
     con su lector en cada intento, es un error que dice cómo salir; la parte del perfil dice
     cuáles son.
   - Si a la persona le importan los tests unitarios y hay un control de cobertura, ofrécele un
     mínimo. Con `"mode": "block"` y `"min_score": 80` en ese control, bloquea por debajo, y el
     agente recibe el fallo en el siguiente intento. En `measure` el porcentaje solo sale en el
     informe: el agente no ve lo que no bloquea, y medir sin umbral no cambia lo que hace. El
     número lo decide la persona, y se escribe siempre como `min_score`: un umbral que la
     herramienta lea de la configuración del proyecto no se aplica en la verificación.
   - **Turnos** (`backend.max_turns`): los que puede usar cada llamada al agente, con un límite
     por papel: `{"driver": 100, "implement": 80, "refactor": 40}` por defecto, y basta con
     escribir los que cambian. Un turno es una llamada al modelo; varias herramientas en paralelo
     son una. Una llamada cortada cuyo trabajo no pasa la verificación pierde el intento entero.
     Propón subir `driver` antes de una fase con muchos escenarios nuevos, porque escribe los
     tests de todos; y el de cualquier papel cuando «Turnos del agente» de `report.md` avisa de
     llamadas cerca de su límite. Cambiarlo no impide reanudar un run en pausa.
   - **Cuándo corre cada control** (`stage`). Por defecto, `"attempt"`: en cada intento de un
     run, y el agente recibe su fallo. Con `"stage": "run"` no corre en los intentos: el run lo
     ejecuta una vez cuando termina, sobre su último HEAD, y si falla sale con 20 sin culpar a
     ningún escenario. Propón `run` para un control lento que nunca falla en los intentos (`report.md`
     lo sugiere cuando lo mide). Con `"stage": "check"` el run no lo ejecuta y solo corre en
     `lictor check`. Propón `check` cuando el agente no necesita ver el fallo para corregir su
     trabajo: porque el control es demasiado lento para cada intento, o porque el agente no
     puede cambiar lo que comprueba (las dependencias, por ejemplo). Lo que el agente tiene que
     ver va en cada intento. Al proponer `check`, dile dos cosas a la persona:
     - hay que añadir `lictor check` a la CI del proyecto: si no, nadie ejecuta ese control, y
       cada run que guardó algún verde lo recuerda al acabar;
     - si `lictor check` falla después de un run, los escenarios siguen en verde y el arreglo es
       suyo, como una CI que falla después de fusionar.
   - **Lo que debería tardar la suite** (`budget_s`, en un control o en `acceptance`), si la
     persona quiere vigilarlo: al menos el doble de la mediana de «Duración de los controles» de
     `report.md`, y menor que `timeout_s`. Un run nunca falla por él: lo avisa y lo cuenta;
     `lictor check` con el hito cerrado falla tras dos ejecuciones por encima. «Pirámide de tests»
     de `report.md` dice cuántos tests y segundos tiene cada capa y cuáles cuestan más.
   - **Impostores a la vez** (`acceptance.parallel`, 1 por defecto, hasta 16), si la aceptación
     tarda y la máquina tiene CPU de sobra: las ejecuciones de los impostores de cada fase van a la
     vez, cada una en su clon y con su `TMPDIR`; si no comparten nada más, el veredicto es el de
     una a una. Déjalo en 1 si la aceptación usa algo fuera de su clon (una base de datos por nombre, un puerto que elige el
     test, ficheros del home) o depende del tiempo: dos ejecuciones podrían pisarse. Con más de 1,
     los `ports` de cada servicio deben nombrar todos los puertos que abre: uno que Lictor no le
     dio (el 3000 fijo de un servidor de desarrollo) lo comparten las ejecuciones fuera de su
     clon, y Lictor no lo ve. Lictor ve lo que deja rastro (una ejecución que no dice nada, un
     control que no acaba como debía), y entonces avisa con ⚠ y sigue una a una; lo que no deja rastro puede dar por probado un test
     que no lo está. Un servicio que necesita la aceptación debe declarar `ports`.
     `lictor doctor` dice cuántas van a la vez en «Impostores a la vez».
2. Pide a la persona que haga el commit: el run parte del último commit, y lo que no esté
   confirmado no entra. Conviene commitear también `.claude/skills/lictor/` y
   `.claude/skills/lictor-bootstrap/`: los esbozos los comparte el equipo y el agente de Lictor no
   los carga.
3. `lictor doctor` comprueba la configuración, el repositorio, la identidad git, el ejecutor, los
   comandos, el entorno de verificación y los escenarios. Antes del commit marca con ✗ el
   repositorio y el árbol, y no construye el entorno, pero los escenarios sí los valida.
   `lictor check` ejecuta los controles en un clon limpio, como haría un run, y además los que
   un run deja para `check`, marcados «(solo en check)».
4. Si ya hay código que cumple escenarios, se adopta con `lictor run`, como lo demás: el driver
   escribe sus tests y, si pasan, la parte del perfil dice si Lictor lo prueba por su cuenta. Lo
   que no pueda probar no se reintenta: el driver se sella sin ello y, con todo lo demás hecho, el
   run se pausa con 11 para que una persona lo afirme (ver «Una afirmación espera a una
   persona», más abajo). Hasta entonces cada verificación vigila esos tests como verdes.
   `lictor doctor` dice en «Nivel de prueba» lo que vale un verde con este perfil, y lo que no
   comprueba: díselo a la persona antes del primer run.
   Antes de redactar sobre código que ya existe, repasa con la persona qué hace ya (sus tests, el
   código) y marca en el borrador los escenarios que lo describen: si el perfil no los prueba, el
   run se los preguntará cuando acabe lo demás. `lictor register <ID>…`, lanzado por la persona en su terminal, hace
   lo mismo fuera de un run, pero solo con un test del escenario ya en HEAD y con el entorno de
   verificación: registra lo que la interfaz prueba y pide afirmar el resto; sin test, o con uno
   que falla o no comprueba el resultado, no registra nada.
5. Antes de dar el comando, compara `features/` y `hints` con las instrucciones del proyecto, y
   dile a la persona cada choque: en el prompt gana un valor literal del escenario (claves en
   español de una salida), y después `hints`, sobre las instrucciones del proyecto. Que decida qué
   cambia.
6. Dale el comando: `lictor run`, o `lictor run --branch <nombre>`.
   Va en su propio worktree y rama, `lictor/<nombre>`: la persona puede seguir haciendo commits.
   `lictor status`, en otra terminal, dice por dónde va. Tras cada verde que implementa, si las
   medidas del código (complejidad, duplicación, módulos muertos) encuentran algo en lo que cambió
   su escenario, o el escenario añadió un fichero con nombre provisional (`tmp`, `probe`,
   `scratch`, `debug`), un refactor aparte mejora el diseño sin cambiar el comportamiento, solo en
   ese código (otro fichero que ya existía lo descarta en `L0-alcance`): entra como un commit
   `refactor(<ID>)` propio o se descarta, y el verde se queda; `"refactor": {"enabled": false}` lo
   apaga. Sin hallazgos no se llama («omitido» en el informe); un perfil sin controles que midan el
   código solo refactoriza por un nombre provisional, salvo que el proyecto declare uno: las
   reglas de refactor del proyecto (en `hints` o en sus instrucciones) solo llegan al agente junto a un
   hallazgo. La última línea del run dice lo que sigue abierto del diseño del trabajo, que
   nunca bloquea un verde, o que no se midió. Al acabar, la persona integra la rama (un merge o una pull request) y
   `lictor retire <nombre>` retira el worktree. Retira antes de borrar la rama: una pull
   request integrada con `--delete-branch` puede llevarse el worktree. La evidencia del run queda
   además en `.lictor/retired/` desde que termina.
   Si una ejecución a medias ya no se puede reanudar (`lictor status` dice por qué: un
   `lictor.json` cambiado, una versión nueva de Lictor), `lictor run --new --branch <nombre>` la
   reemplaza por una nueva guardando su evidencia; con commits propios en su rama, solo con
   `--replace`, que los descarta. `lictor retire <nombre> --abandon` la retira sin más.

## 4. Diagnosticar

- `lictor status`: el escenario y el intento en curso, los verdes, las llamadas, el coste y el
  nivel de prueba del run.
- `.lictor/report.md`, en el worktree de la ejecución (`lictor status` lo dice, o
  `lictor report --branch <nombre>` desde el checkout): el informe del último run; el de cada run
  queda también en `.lictor/runs/<run_id>/report.md`, para compararlos. Las secciones que más
  dicen son «Verificaciones» (qué puerta paró cada intento), «Intentos fallidos por nivel»,
  «Cuarentenas», «Drivers rechazados», «Denegaciones» (órdenes que el agente intentó y no podía),
  «Contexto de partida» (con qué empezó cada llamada además del prompt de Lictor),
  «Verdes colaterales», «Refactors» (cómo acabó cada uno, dónde falló el descartado y qué dejó
  abierto, con el motivo que dio), «Diseño» (lo que sigue abierto en lo que escribió el
  trabajo, o por qué no se midió) y
  «Verdes registrados a mano» (afirmados en un terminal, en un run o con `lictor register`, con
  la identidad de git de quien respondió; o commits a mano) y, aparte, «Afirmados sin terminal»
  (donde el `lictor.json` del commit lo permite: nadie respondió a la pregunta). Si está
  «Decisiones del agente donde la especificación calla», léela con la persona: es lo que el agente
  eligió por su cuenta en un verde o en el driver sellado, y Lictor no lo juzga; lo que valga pasa
  a la especificación o a los documentos del proyecto, y lo que no, se corrige.
- Si hace falta más: `.lictor/runs/<run_id>/<escenario o driver>/`, con el prompt de cada intento
  (`NNN-implement.prompt.md`), la salida cruda y, por verificación, `NNN-verify/error.txt`.
  `.lictor/journal.jsonl` es la bitácora de eventos.
- Un cambio de estado de Lictor («cambiaron el estado de Lictor», `L0-estado`) nombra lo que cambió,
  y de `.git/config` sus claves. Lo que un editor con git abierto escribe bajo una rama
  (`vscode-merge-base`) no cuenta; si sale otra clave sin que ningún control la escriba, puede ser
  otra herramienta abierta sobre el repositorio: ciérrala y relanza.
  `.git/info/exclude` no cuenta: otras herramientas lo escriben al crear sus worktrees. Lo demás
  de `.git/hooks/`, `.git/info/` y las claves vigiladas de `.git/config` sí: mientras un run va,
  y sobre todo en su arranque (hasta la primera línea de un agente), que nada escriba ahí; ramas,
  commits y worktrees en otra terminal no molestan. Por ejemplo, si el arranque sale con 10 por
  eso, no se gastó nada, pero el run ha terminado (`lictor status` lo dice): se relanza con
  `lictor run --new --branch <nombre>`.

| Código | Significa | Qué hacer |
|---|---|---|
| 0 | Todo en verde | Si la última línea empieza por «Nada pendiente»: no había nada que escribir, ningún agente trabajó y esta ejecución no añadió commits a la rama; decírselo a la persona. Si el motivo dice que la rama tiene commits que su checkout no tiene (de una ejecución anterior o suyos), revisarlos con ella para que los integre; si no lo dice, no pedirle que la integre. Si el motivo ofrece `lictor retire <nombre>`, eso retira el worktree. Si no, revisar con la persona el código y el driver de la rama `lictor/<nombre>`, y que la integre. Si la última línea dice «El driver declaró un conflicto… y se selló igual», revisar antes con ella esos escenarios: «Conflictos declarados» en el informe dice qué choca y por qué. Si el informe tiene «Código anterior reescrito por la implementación», revisar esas líneas con ella: «con el que el driver declaró el conflicto» marca código de un escenario que el driver nombró |
| 1 | Error interno de Lictor | No es del proyecto: guarda la salida y `.lictor/journal.jsonl`, y avisa |
| 10 | Hay que cambiar algo del proyecto | Leer el motivo, que el run imprime; si dice que se paró antes de avanzar la rama, es una pausa: resolverlo y volver a lanzar `lictor run`. Si no: árbol sucio en el worktree, una rama que ya existe, una ejecución que ya no se puede reanudar (el motivo da la orden que la reemplaza), varias ejecuciones que reanudar sin `--branch`, configuración, un feature inválido, el sello alterado, una ruta que solo puede tocar una persona, un driver que agotó sus intentos con tests por corregir (el motivo nombra cada test y su causa), escenarios que no se afirmaron en la pausa del final (quedan pendientes: el run siguiente en ese worktree vuelve a preguntar), o un test por afirmar que ya no se puede preguntar (no pasa, no existe, no comprueba el resultado o es de dos escenarios): el motivo dice cuál y qué hacer |
| 11 | Pausa: el driver se selló con un conflicto en un escenario pendiente, y la ejecución espera una decisión de la persona (`lictor status` dice «espera tu decisión»); o, al final, con todo lo demás hecho, hay tests que pasan y Lictor no pudo probar, y la ejecución espera que una persona los afirme («espera tu afirmación»). Final: el agente declaró un conflicto de especificación, el driver uno entre dos reglas que no puede cumplir a la vez, o la persona retuvo escenarios | En la pausa del conflicto, seguir «Un conflicto del driver espera una decisión», y en la del final, «Una afirmación espera a una persona», más abajo. Si ha terminado, leer el motivo en el informe y revisar con la persona los escenarios, las dos reglas que nombra el driver o los retenidos (corregir su `.feature` antes de otro run) |
| 30 | Cuarentena: tras agotar los intentos, o (`sin_cambios`) tras dos intentos seguidos sin cambiar nada ni declarar un conflicto | Con `sin_cambios` (la clase de la cuarentena, no el nivel `L0-sin-cambios`), leer en «Cuarentenas» lo que respondió el agente: si pregunta algo, la persona lo decide en la especificación o en `hints` y lanza `lictor run --new`; ese texto sale en toda cuarentena cuyo último intento no cambió nada. «Intentos fallidos por nivel» y `error.txt`; el motivo `driver_sospechoso` apunta al driver, y `driver_declarado` dice que el agente culpa al driver sellado: la persona integra la rama del run, corrige el driver en el checkout sin tocar el escenario y lanza `lictor run --new`. Si la cuarentena dice que el intento rompió el test de un escenario que espera afirmación, mirar ese primero. Solo cuenta lo que sigue en cuarentena: una que el código de un verde o un refactor posterior hizo pasar sale sola («Salieron de cuarentena»). Un intento que solo fallaba en un control con `agent_fix` lo arregla Lictor una vez; «Arreglos de Lictor» dice cuáles salvó y, de uno descartado, qué ficheros tocaba fuera del intento, para ajustar su `agent_fix` |
| 40 | El entorno no deja ejecutar | `lictor doctor` dice qué; no es culpa de ningún escenario. Si el agente no está disponible o no se pudo lanzar su proceso, el run queda en pausa y `lictor run` lo reanuda una vez corregido (en el segundo caso el motivo trae el error del sistema, y relanzar lo repite hasta corregirlo); si falló al arrancar, antes de ningún agente, el run ha terminado |
| 50 | Límite de uso del backend | Esperar y volver a lanzar `lictor run`: reanuda |
| 60 | Presupuesto de la invocación (`--max-cost`, `--max-minutes`, `limits.budget`), entre escenarios o antes de llamar al driver | Volver a lanzar `lictor run`: reanuda con otro presupuesto igual |

**Un conflicto del driver espera una decisión.** El driver se selló diciendo que un escenario
pendiente choca con otro o con una regla, y la ejecución se detuvo antes de implementar nada. La
decisión es de la persona: **el agente que orquesta nunca elige `--conflict` por ella**, ni siquiera
con un motivo que parezca obvio. Antes de preguntarle:
1. Lee «Conflictos declarados» en `.lictor/report.md` y el texto entero del driver en
   `.lictor/runs/<run_id>/driver/NNN-driver.json`: lo que nombra en prosa también cuenta para
   `--hold`. `lictor status --json` da el conflicto, los pendientes y las órdenes en
   `awaiting_decision`.
2. Si la corrección parece del `.feature`, pruébala antes en un worktree desechable, para
   presentarle algo comprobado.
3. Explícale el choque y sus tres salidas, y espera su respuesta:
   - Seguir sin cambiar nada (el conflicto queda en el informe):
     `lictor run --branch <nombre> --conflict dismiss`.
   - Retener escenarios: `lictor run --branch <nombre> --conflict hold --hold <ID> [--hold <ID>]`.
     No se implementan ni entran en verde como colaterales; el run acaba con 11 y los nombra, y
     sus `.feature` se corrigen antes de otro run.
   - Corregir la especificación: haz un commit con la corrección del `.feature` en el checkout,
     sin integrar la rama del run, y lanza `lictor run --new --branch <nombre> --replace`. El
     driver se juzga de nuevo: si el driver de HEAD nombra todos los pendientes, tal como esté y
     sin llamar a ningún agente; si no, con otra llamada del driver. Cuesta al menos otra
     comprobación del rojo.
Relanzar sin `--conflict` repite la pausa y no gasta nada; la misma decisión dos veces no hace nada
la segunda, y otra distinta sale con 10.

**Una afirmación espera a una persona.** El run hizo todo lo demás y, al final, hay tests que pasan
en HEAD y que Lictor no pudo probar que comprueben el resultado: un resultado de la interfaz que no
se puede alterar, un perfil sin impostor de la interfaz o un escenario reabierto (solo la persona
sabe si el cambio fue de redacción). La afirmación es de la persona: **el agente que orquesta nunca
elige `--assert` ni `--no-assert` por ella, ni lanza la orden que afirma**. Una afirmación solo se
acepta respondiendo a la pregunta en un terminal: sin terminal, la orden sale con 10 y no escribe
nada. Antes de que la persona responda:
1. Lee con ella lo que imprime la pausa (o `lictor status --json`, en `awaiting_assertion`): por
   cada escenario, su test y por qué Lictor no pudo probarlo. Abre el test en la rama del run y
   comprueba con ella que mira el resultado que pide el escenario.
2. Explícale las dos salidas, prepárale la orden y espera:
   - Afirmar: la persona lanza en su terminal `lictor run --branch <nombre> --assert <ID>[,<ID>]`
     y responde a la pregunta. Entran en verde en un commit que dice que se afirmó en un
     terminal, con su identidad de git; los que no nombre quedan sin afirmar.
   - No afirmar ninguno: `lictor run --branch <nombre> --no-assert`. Quedan pendientes y el run
     acaba con 10; el siguiente en ese worktree vuelve a preguntar. Para que un driver nuevo lo
     juzgue de nuevo, `lictor run --new --branch <nombre> --replace` desde el checkout; juzga el
     test que HEAD ya tenga tal como esté, así que la persona lo cambia antes si quiere otro.
Relanzar sin opciones repite la pausa y no gasta nada; la misma afirmación dos veces no hace nada la
segunda, y otra distinta sale con 10.

**Afirmar sin terminal, solo donde el proyecto lo permite.** Un proyecto puede permitir en su
`lictor.json` que se afirme sin terminal (`assertion.unattended`); solo cuenta el `lictor.json` del
commit del que salió el run (o del HEAD de `lictor register`), y esos verdes quedan marcados
«afirmados sin terminal», nunca como respondidos en un terminal. Permitirlo es de la persona:
**nunca escribas ni commitees `assertion` en `lictor.json`, ni lo propongas como salida de una
pausa**. Dentro de un run, Lictor rechaza cualquier cambio de un intento a `lictor.json`.
Afirma tú solo si la pausa dice que el proyecto lo permite (entonces dice con qué orden)
y la persona te lo delegó a ti; si no, o si no lo sabes, haz lo de arriba. Antes de afirmar,
comprueba cada test: cambia lo que espera, míralo fallar y déjalo como estaba, sin ningún cambio
en el árbol.

**Si un run sigue o ha terminado no lo dice el código de salida.** Lo dicen el motivo que imprime
y `lictor status`. Un motivo que pide volver a lanzar `lictor run` es una pausa: el run se reanuda
donde quedó, sin repetir lo verificado. Si `lictor status` dice que ha terminado:
**un run terminado no se reanuda.** Arregla lo que diga el motivo (en un commit de la persona; un
arreglo en el worktree del run va en su rama), integra los verdes de su rama y lanza
`lictor run --new --branch <nombre>`, que solo hace los pendientes. Sin verdes que guardar,
`--new` basta.

**Reanudar no ve lo que confirmes después.** La ejecución trabaja en su worktree, desde el commit en
que empezó, y `lictor run` la reanuda ahí: un arreglo de la persona confirmado después en su rama
(un `.feature`, `hints`, la configuración) no entra, y `run` avisa de cuántos commits no ve. Para
incorporarlos, `lictor run --new --branch <nombre>` reemplaza la ejecución y guarda su evidencia.
Si la ejecución ya tiene escenarios en verde, su rama tiene commits que ninguna otra tiene y `--new`
se niega: hace falta añadir `--replace`, que descarta el código de esos verdes (la evidencia se
guarda); o integrarlos antes y lanzar de nuevo.
Un cambio en `features/` o en `lictor.json` impide además la reanudación, y el motivo lo dice.
