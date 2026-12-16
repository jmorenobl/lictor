Para cualquier lenguaje que deje un informe JUnit (Go, Node, Python sin `uv` o sin `src/`): perfil `alpha`, nunca se detecta, `lictor init --profile generic`.

- **El nivel de prueba es «resultado leído».** Lictor comprueba que el test de cada escenario
  falla antes del código y pasa después, en un clon limpio y con el driver sellado, y que **mira
  lo que devuelve la interfaz**: corre la aceptación con las dos constantes que el driver escribe
  en cada stub, y rechaza el test que pasa con las dos (el vacuo, el que solo mira que no está
  vacío). No comprueba que compare con el valor del escenario: un test que copia lo que devuelve
  el código pasa. Un test que no llega a un stub, o un driver sin stubs, se acepta sin comprobar,
  y el sellado lo avisa con ⚠. Díselo a la persona antes del primer run, y pídele que **lea una
  vez el driver sellado** (el commit «chore(lictor): driver de aceptación»). Mete en
  `acceptance.driver_hints` «cada test compara con el valor del Gherkin».
- **La persona escribe lo que el perfil no sabe**, con tu ayuda y su aprobación: `paths`,
  `acceptance` (la orden que deja un JUnit en `{out}`, y `failure_exit_codes`, los códigos que
  significan «fallaron tests»), `code_paths` (dónde está el código, dentro de `paths.writable`) y
  `agent_tools` (lo que el agente puede ejecutar: la aceptación y cada control, con la misma
  orden; si no, se le caen de la lista y `doctor` avisa en «Órdenes del agente»).
- **`acceptance.agent_select` acota la aceptación al test de un escenario** mientras el agente
  trabaja: va detrás de `acceptance.run` sin su informe, con `{scenario}` (el ID tal cual) o
  `{scenario_name}` (en minúsculas y con `_`). Sin él, el agente lanza la aceptación entera en cada
  comprobación, lo que en un proyecto grande cuesta minutos por llamada. No decide nada: la
  verificación ejecuta siempre la aceptación entera. Necesita una regla por prefijo en
  `agent_tools`, o `doctor` avisa.
- **`acceptance.agent_whole: false` quita al implementador la aceptación entera** y le deja la
  de su escenario, que necesita `agent_select`; sin ella no tiene efecto y `doctor` avisa. Es un
  experimento de la persona, no del perfil: si rompe otro verde lo verá la verificación y le
  costará un intento. Desde 10 s el prompt dice cuánto tarda la aceptación entera.
- **Los stubs fallan con el texto `lictor: no implementado` y llevan sus constantes**, con la
  firma del código terminado. La línea que falla va sola dentro de su función, y acaba con un
  comentario `lictor-impostor: <A> | <B>`: dos sentencias que la sustituyen devolviendo dos
  valores distintos de su tipo, **ninguno su cero** salvo en un booleano (1 y 2, `"a"` y `"b"`,
  una lista de uno y otra de dos, una estructura con cada campo lleno), nunca nulos, y que solo
  usan lo que ya usa la firma; una sola (`return`) si la función no devuelve nada. Si el fallo
  para el proceso de tests (un `panic` de Go, `process.exit`), el driver lo recoge en cada test.
  Un test que espera un error comprueba **cuál** (su clase o su mensaje). La forma de cada
  lenguaje va en `acceptance.driver_hints` (recetas, abajo).
- **Un escenario pide un valor con el que comparar.** Uno que solo pide que haya resultado («recibe
  un identificador», «el saldo es positivo») pasa con las dos constantes y su driver no se sella:
  el run para y pide un valor concreto en el escenario.
- **El nombre del test lleva el ID con un borde**: `Test_IVA_001`, `"IVA-001 …"`. Ni
  `TestIVA_001` ni un subtest con el ID.
- **Las supresiones del lenguaje** van en `suppressions` (texto, lo lee el agente) y en
  `banned_patterns` (regex, las rechaza la puerta). Sin ninguna, no se rechaza ninguna.
- **Lo que instala dependencias** (`go.mod`, `go.sum`, `package.json`, el lockfile, `.npmrc`) va en
  `paths.protected` y en `forbidden_paths`.
- **`gitignore` por cadena** (`node_modules/`, `coverage/`, `__pycache__/`): lo que deje una orden
  del agente en su copia no entra en el candidato.
- **En la raíz no se crean ficheros**: `paths.writable: ["."]` solapa con `protected`. Sí se
  pueden listar ficheros que ya existen (`"writable": ["main.go", "iva/"]`). En Go, el paquete va
  en un subdirectorio (`internal/`, `pkg/`, `iva/`).
- **Tests junto al código** (Go, Node): `code_exclude` con sus globs (`["*_test.go"]`), o el
  refactor que toque uno se descarta en `L0-alcance`.
- **Sin controles que midan el código, el refactor solo atiende nombres provisionales.** El perfil
  no declara ninguno de complejidad, duplicación ni estructura, así que tras cada verde el refactor
  se omite («sin medidas» en el informe) salvo que el escenario añada un fichero con nombre
  provisional (`tmp`, `probe`, `scratch`, `debug`) o el proyecto declare un control con
  `report: "complexity"`, `"lizard"`, `"duplication"` o `"structure"`. La última línea del run dice
  «Diseño: ningún control mide el código.» Para la complejidad en cualquier lenguaje, ofrece la
  receta de lizard (abajo).
- **Adoptar un proyecto con código:** Lictor no prueba un escenario que el código ya cumple: el
  driver se sella sin él y, al final del run, lo afirma una persona (`--assert`). Con su test ya
  en HEAD, `lictor register <ID>…` lo pide fuera de un run.

<!-- lictor: detalle -->

**Lo que `lictor doctor` dice con este perfil.** «Nivel de prueba: resultado leído», con un ⚠ por cada
hueco: cualquier fallo cuenta como rojo (también uno de compilación), el test se empareja por su
nombre, un escenario ya cumplido no se prueba, el entorno no se vigila si no hay `prepare`, ninguna
supresión se rechaza si no las escribes, y sin controles un verde solo pasó la aceptación.
«Lo que los controles no ven» y «Cambios que ningún control ejecutó» no se calculan: el perfil no
sabe leer las órdenes de tu cadena. Son hechos, no errores: no cambian el código de salida.

**`lictor.json` de ejemplo (Go):**

```json
{
  "version": "0.1",
  "profile": "generic@0.2",
  "backend": {"model": {"driver": "…", "implement": "…", "refactor": "…"}},
  "hints": "Go 1.26. El paquete iva/ expone Calcular(base float64) float64.",
  "paths": {
    "writable": ["iva/"],
    "driver": ["acceptance/"],
    "protected": ["features/", "acceptance/", "lictor.json", "go.mod", "go.sum"]
  },
  "code_paths": ["iva/"],
  "code_exclude": ["*_test.go"],
  "acceptance": {
    "run": "gotestsum --junitfile {out} -- ./acceptance/...",
    "failure_exit_codes": [1],
    "agent_select": "-run '(?i)test_{scenario_name}'",
    "driver_hints": "…(receta de Go, abajo)…"
  },
  "controls": [
    {"id": "vet", "level": "L1", "run": "go vet ./...", "report": "exit-code"},
    {"id": "unit", "level": "L2", "run": "gotestsum --junitfile {out} -- ./iva/...", "report": "junit", "empty_exit_codes": [0]}
  ],
  "agent_tools": ["Bash(go test:*)", "Bash(go vet:*)", "Bash(gotestsum:*)"],
  "suppressions": ["//nolint"],
  "banned_patterns": ["//\\s*nolint", "\\bt\\.Skip(Now|f)?\\("],
  "forbidden_paths": ["go.mod", "go.sum"],
  "verification": {
    "env": {"GOCACHE": "{env_dir}/gocache", "GOMODCACHE": "{env_dir}/gomod", "GOPATH": "{env_dir}/gopath", "GOTOOLCHAIN": "local", "GOFLAGS": "-modcacherw"}
  }
}
```

**Go:**

- Aceptación: `gotestsum --junitfile {out} -- ./acceptance/...`, `failure_exit_codes: [1]`, y
  `agent_select: "-run '(?i)test_{scenario_name}'"`: `-run` es una expresión regular, `(?i)` casa
  `Test_IVA_001` con `test_iva_001`, y las comillas evitan que la shell lea los paréntesis. Un
  driver que no compila deja un único caso del paquete: el reintento recibe el error del
  compilador.
- Entorno **sin `prepare`**: las cachés de Go cambian en cada compilación, y con `prepare` el hash
  del entorno fallaría en cada intento (`L0-entorno`). `GOCACHE`, `GOMODCACHE` y `GOPATH` van a
  `{env_dir}` en `verification.env`: heredarlas no basta, porque Go las saca de `HOME`, que es un
  directorio vacío por orden. `GOFLAGS=-modcacherw`: sin él Go deja la caché de módulos de solo
  lectura, y `git worktree remove` no puede borrar el worktree al retirarlo (solo vale para lo que
  se extrae desde entonces). Si el proyecto ya usa `GOFLAGS`, se juntan: `-mod=mod -modcacherw`.
- `driver_hints`: «Un test por escenario llamado `Test_<ID>` (con guion bajo, `Test_IVA_001`) en
  `acceptance/`. Los stubs hacen `panic("lictor: no implementado") // lictor-impostor: return 1 | return 2`,
  con la llave de la función en otra línea (gofmt la deja así). Un `error` junto a un resultado
  va `nil` en las dos constantes; una función que solo devuelve `error` usa dos centinelas del
  paquete (`var ErrX = errors.New(…)`), nunca un `errors.New` en la constante, porque el import
  no compilaría en el rojo o en la variante. Cada test empieza con `defer
  enEscenario(t)`, también dentro de cada goroutine que llame a la interfaz (ahí con
  `t.Errorf`). Sin `t.Run`: cada subtest sale en el informe como otro caso con el mismo ID, y un
  escenario es un solo caso; las filas de una tabla del Gherkin se recorren con un bucle dentro del
  mismo test, y el mensaje de cada fallo nombra la fila. El helper es `func enEscenario(t
  *testing.T) { if r := recover(); r != nil { t.Fatalf("pánico en el escenario: %v\n%s", r, debug.Stack()) } }`, sin `t.Helper()`. Cada
  test compara con el valor del Gherkin.» Con varios paquetes de aceptación, cada uno lleva su
  helper. No vetes `recover(`: el driver lo necesita.
- Una función que devuelve `error` por su naturaleza tiene un stub que hace `panic` igual: si
  devolviera un error de «no implementado», un escenario que espera un error pasaría en el rojo.
- La línea del stub con una estructura entera es larga: si el lint del proyecto mide el largo de
  línea, ese control lleva `"driver": false`, porque el commit del driver pasa los controles que
  bloquean antes de sellarse.
- Controles: `go vet ./...` (L1) y los tests unitarios con `gotestsum` (L2).

**Node:**

- Aceptación: `node --test --test-reporter=junit --test-reporter-destination={out} acceptance/*.test.js`
  (el patrón, no el directorio: con un directorio, Node 24 da un único caso y el driver se rechaza).
  Los stubs lanzan `new Error("lictor: no implementado"); // lictor-impostor: return 1; | return 2;`,
  que solo tumba su test. Coma flotante:
  `100 * 1.1 !== 110`; el test compara con un margen o en céntimos.
- Con dependencias, `prepare` las instala en el entorno:
  `sh -c 'npm ci --ignore-scripts && mkdir -p {env_dir} && mv node_modules {env_dir}/node_modules'`,
  con `env` `LNM={env_dir}/node_modules`; el entorno lleva hash y se vigila en cada orden,
  y la aceptación enlaza `node_modules` antes de correr:
  `sh -c 'ln -sfn "$LNM" node_modules && exec node --test --test-reporter=junit --test-reporter-destination="$0" acceptance/*.test.js' {out}`.
  El enlace a mano es la parte frágil. **La copia del agente no tiene `node_modules`, y permitir
  `sh -c` lo permite todo: con dependencias, el agente trabaja a ciegas** hasta una versión
  posterior.
- `banned_patterns`: `\.(skip|only)\(`, `@ts-(ignore|nocheck)`, `eslint-disable`. `code_exclude`:
  `["*.test.js"]` si los unitarios van junto al código.

**Python sin `uv` o sin `src/`:**

- Sin entorno propio: `python -m pytest tests/acceptance --junitxml {out}`, con el Python y las
  dependencias de la máquina (`entorno_sin_hash`). El test se empareja por su nombre
  (`test_iva_001`), sin pytest-bdd enlazado. Para `src/` con `uv`, mejor `python-uv`.
- Con entorno propio: `prepare` pasa por `shlex` y no por una shell, así que va en `sh -c
  'python -m venv {env_dir} && {env_dir}/bin/pip install -r requirements.txt'`. `{env_dir}` solo se
  sustituye en `verification.env`, y `PATH` es del perfil: las órdenes lo usan por una variable,
  `env` `PY={env_dir}/bin/python` y `PYTHONDONTWRITEBYTECODE=1` (si no, el bytecode cambia el hash),
  y la aceptación es `sh -c '"$PY" -m pytest tests/acceptance --junitxml "$0"' {out}`. Sin
  `"$PY"`, el `python` del `PATH` no es el del entorno, y los tests corren fuera de él. (Receta sin
  medir: la pasada de Go no la cubre.)
- Stubs: `raise NotImplementedError("lictor: no implementado")  # lictor-impostor: return 1 | return 2`.
- `banned_patterns`: `#\s*noqa`, `#\s*type:\s*ignore`, `pytest\.(skip|xfail)\(`.

**Complejidad con lizard** (Go, Node, Java, C, Python…; lizard 1.25.0):

- lizard tiene que estar en el `PATH` de la verificación, instalado en la máquina (`uv tool
  install lizard==1.25.0` o `pipx install lizard==1.25.0`): el `HOME` de cada orden está vacío, así
  que `uvx` no sirve. Mide con su propia definición. En Python se parece a la de Lictor, pero no
  es la misma: cuenta el `case _` final, no ve los métodos de una línea y un f-string con comillas
  anidadas le descoloca el final de una función; para Python con `uv`, usa `python-uv`.
- El control, con las rutas del código del proyecto en lugar de `iva/`, en `controls`:
  `{"id": "complexity", "level": "L1", "run": "lizard --csv -o {out} iva/", "report": "lizard", "mode": "measure", "limit": 10, "agent_run": "lizard -C 10 -i -1 -W /dev/null iva/"}`.
  El informe CSV sale siempre con 0. La orden del agente señala las funciones por encima de 10
  (`-C 10`; sin él, las de 15), sale con 0 aunque haya alguna (`-i -1`: si no, el agente leería
  un fallo) y no lee `whitelizard.txt` (`-W /dev/null`), que calla avisos que el informe sí trae;
  el aviso de que la lista blanca `"/dev/null"` no existe es de esa opción, y el agente puede
  ignorarlo. Un método sale con su clase (`Tarifa::precio`), en el informe y en la orden del agente.
  En `mode: "measure"` el refactor recibe las funciones por encima del límite en lo que cambió
  cada escenario; en `"block"`, el verde no pasa con una.
- `agent_tools`: `"Bash(lizard:*)"`. `banned_patterns`: `"#\\s*lizard\\s+forgive"` y
  `"(?-i:GENERATED CODE)"`. Un comentario `# lizard forgive` (o `// #lizard forgives`) saca una
  función del informe, y en Python, escrito tras el cuerpo de una, la de arriba. Un comentario
  con `GENERATED CODE`, en mayúsculas, hace que lizard deje de leer el fichero: en Go desaparece
  todo lo que va detrás, y en Python también la función de arriba. La cabecera de Go
  `// Code generated … DO NOT EDIT.` no lo dispara. El código generado de verdad va en
  `paths.generated`, que no se mide.
- Límites de lizard: una ruta que no existe sale con 0 y un CSV vacío (el control pasa sin medir
  nada: que las rutas sean las del código); de dos ficheros idénticos solo mide uno; y mide los
  `*_test.go` bajo la ruta, salvo con `-x "*_test.go"` en las dos órdenes.

**Un servicio que necesitan los tests** (una API, una base de datos, una cola): decláralo en
`services` y di quién lo necesita con `needs`, y Lictor lo arranca en el clon de cada
verificación, con puertos suyos, y lo para al acabar, también si Lictor muere. Sin `services`
nada cambia.

```json
"services": [
  {
    "id": "api",
    "start": "python3 scripts/servicio.py --puerto {port.http}",
    "ready": "python3 scripts/listo.py {port.http}",
    "reset": "python3 scripts/limpia.py {port.http}",
    "ports": ["http"]
  }
],
"controls": [{"id": "integracion", "level": "L2", "run": "...", "report": "junit", "needs": ["api"]}],
"acceptance": {"run": "...", "needs": ["api"]}
```

- El puerto llega a las órdenes por la variable `LICTOR_SERVICE_API_PORT_HTTP` (en mayúsculas
  el `id` y el nombre del puerto); `{port.http}` solo vale en las órdenes del propio servicio.
- Con `reset` se arranca una vez por verificación y se limpia antes de cada orden que lo usa;
  con `"stateless": true`, una vez y sin limpiar; sin ninguno, una vez por orden.
- `ready` termina con 0 cuando el servicio contesta: Lictor lo pregunta hasta `ready_timeout_s`.
- Lo que el servicio deje en disco, bajo su `HOME` o el clon: el temporal del sistema lo comparte
  con las órdenes y con otro run a la vez.
- Lictor arranca `start` en un grupo de procesos que lidera su guardián: un script que limpia a
  sus hijos con `kill -- -$$` no los encuentra, y no hace falta; al parar, el guardián mata el
  grupo entero.
- Un servicio que necesita alguna orden arranca una vez en HEAD antes del primer intento: si no
  arranca, `doctor` y el run salen con 10. Si el servicio aún no existe en HEAD, no lo declares
  todavía en `needs`.
- `needs` va junto a lo demás que ya escribes en `acceptance`.
- Un control con `agent_fix` no puede tener `needs` (el arreglo corre en un clon aparte, sin
  servicios), ni el control de la API (su base se mide en otro clon).
- En la copia del agente no hay servicio ni variable: si las órdenes que ejecuta mientras trabaja
  (la de su escenario, la aceptación entera) lo necesitan, que tus tests arranquen el suyo cuando
  falte `LICTOR_SERVICE_API_PORT_HTTP`, como antes de declararlo.

**Tests de la persona que esperan a un escenario** (el patrón de la skill de Lictor): valen si el
JUnit de la orden de la persona conserva el motivo del salto (`lictor: espera a <ID>`) en el
`message` o el texto de su `<skipped>`. Comprobado a nivel de informe, sin un run de punta a
punta, con `gotestsum` 1.13.0 (lo deja en el `message`, tras el prefijo de `go test`) y con
`node --test` (limpio). Con otro reportero, que la persona corra uno con `LICTOR_DUE=""` y mire
que el informe lleva el motivo: si no, ese test se lee como un salto cualquiera, y lo único que lo
vigila es `max_skipped` en `lictor check`.

**Una regla de estructura, como test** (la receta de la skill):

- Si ya se cumple, va como control de código de salida con la herramienta de su ecosistema:
  `depguard` de golangci-lint o un `go vet` propio; `dependency-cruiser` o `eslint-plugin-import`
  con `no-restricted-paths`; ArchUnit en la JVM. No puede esperar.
- Si espera, es un test del ejecutor que lee el código, en una ruta protegida con su control
  JUnit en cada intento (`"mode": "block"`, `"stage": "attempt"`). En Go no importa la pieza a la
  que espera: el paquete no compilaría y el test fallaría en vez de saltar. `gotestsum` deja
  `message="Failed"` y la regla en el texto del fallo, así que la regla va en la primera línea de
  `t.Errorf`, que es lo que Lictor conserva del detalle. La orden lleva `-count=1`:
  `gotestsum --junitfile {out} -- -count=1 ./reglas/...`.

<!-- ejemplo: reglas/capas_test.go -->
```go
package reglas

import (
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"
)

func espera(t *testing.T, escenario string) {
	due, ok := os.LookupEnv("LICTOR_DUE")
	if ok && !slices.Contains(strings.Fields(due), escenario) {
		t.Skip("lictor: espera a " + escenario + ": el dominio no importa los adaptadores")
	}
}

func TestElDominioNoImportaLosAdaptadores(t *testing.T) {
	espera(t, "PED-001")
	ficheros, _ := filepath.Glob("../dominio/*.go")
	for _, f := range ficheros {
		leido, err := parser.ParseFile(token.NewFileSet(), f, nil, parser.ImportsOnly)
		if err != nil {
			t.Fatal(err)
		}
		for _, imp := range leido.Imports {
			ruta, _ := strconv.Unquote(imp.Path.Value)
			if strings.Contains(ruta, "/adaptadores") {
				t.Errorf("Regla: el dominio no importa los adaptadores; recibe un puerto. "+
					"%s importa %s", f, ruta)
			}
		}
	}
}
```

- En Node, el test va dentro de `describe('<ruta del fichero>')`: desde Node 24.21 y 26.8, el
  reportero JUnit da esa ruta como `classname` de su caso. Node 22 y 25 nunca nombran el
  `describe`, ni 24.0–24.20 ni 26.0–26.7: su `classname` es siempre `test`, con `describe` o sin
  él, y el implementador oye «test (1 caso)». Con esos Node, el nombre de cada caso lleva la ruta
  de su fichero, p. ej. `test('reglas/capas.test.mjs: el dominio no importa los adaptadores',
  …)`, para que sea único en el proyecto. Con cualquier Node, un test que espera cuya clase y
  nombre comparte otro caso del informe falla su control: Lictor no sabría cuál de ellos corre
  después.

<!-- ejemplo: reglas/capas.test.mjs -->
```js
import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';

function espera(t, escenario) {
  const due = process.env.LICTOR_DUE;
  if (due === undefined || due.split(' ').includes(escenario)) return false;
  t.skip(`lictor: espera a ${escenario}: el dominio no importa los adaptadores`);
  return true;
}

describe('reglas/capas.test.mjs', () => {
  test('el dominio no importa los adaptadores', (t) => {
    if (espera(t, 'PED-001')) return;
    const rotos = readdirSync('dominio').filter((f) =>
      /from\s+['"][^'"]*\/adaptadores/.test(readFileSync(`dominio/${f}`, 'utf8')));
    const regla = 'Regla: el dominio no importa los adaptadores; recibe un puerto.';
    assert.deepEqual(rotos, [], `${regla} Lo importan: ${rotos.join(', ')}`);
  });
});
```

**Lo que este perfil aún no hace:** probar un escenario que el código ya cumple, saber qué ve cada
control y comprobar que un test compara con el valor del escenario (no solo que mira el
resultado). La lectura del driver sellado sigue siendo de la persona.
