<div align="center">

<img src="https://raw.githubusercontent.com/jmorenobl/lictor/master/docs/assets/banner.svg" alt="Lictor — Factoría Agéntica de Software" width="100%" />

<br/>

![Estado: experimental](https://img.shields.io/badge/Estado-Experimental-F59E0B?style=for-the-badge)
[![Python >= 3.12](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![uv](https://img.shields.io/badge/uv-Astral-DE5FE9?style=for-the-badge&logo=uv&logoColor=white)](https://docs.astral.sh/uv/)
[![LangGraph](https://img.shields.io/badge/Orquestaci%C3%B3n-LangGraph-1C3C3C?style=for-the-badge&logo=langchain&logoColor=white)](https://langchain-ai.github.io/langgraph/)
[![Ruff](https://img.shields.io/badge/Linter-Ruff-D7FF64?style=for-the-badge&logo=ruff&logoColor=black)](https://docs.astral.sh/ruff/)
[![Mypy Strict](https://img.shields.io/badge/Typing-mypy%20--strict-2A6DB2?style=for-the-badge&logo=python&logoColor=white)](https://mypy-lang.org/)
[![Hexagonal](https://img.shields.io/badge/Arquitectura-Hexagonal-10B981?style=for-the-badge)](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0002-arquitectura-hexagonal.md)

<p align="center">
  <strong>Implementa escenarios Gherkin con un agente autónomo y los verifica de forma 100 % determinista.</strong><br/>
  <sub>Ciclo TDD Rojo → Verde · Sellado criptográfico SHA-256 · Puertas de calidad L0–L5 · Auditoría CloudEvents 1.0</sub>
</p>

<p align="center">
  <a href="#-por-qué-lictor">¿Por qué Lictor?</a> •
  <a href="#-ciclo-de-ejecución">Ciclo de Ejecución</a> •
  <a href="#-guía-de-inicio-rápido">Inicio Rápido</a> •
  <a href="#️-referencia-de-la-cli">CLI y Códigos</a> •
  <a href="#️-puertas-de-calidad-l0l5">Puertas L0–L5</a> •
  <a href="#️-arquitectura-del-proyecto">Arquitectura</a>
</p>

</div>

---

> **🏛️ ¿Por qué el nombre *Lictor*?**
> En la antigua Roma, los *lictores* escoltaban a los magistrados portando las *fasces*: un haz de varas atadas que simbolizaba el orden, la disciplina y la ejecución determinista de la ley. **Lictor** actúa como el escolta determinista de los agentes de IA: les permite escribir código con autonomía, pero los somete estrictamente a la ley de tu especificación y de tus puertas de calidad.

---

> [!WARNING]
> **El verde todavía no resiste a un agente adversario.** Hoy significa que ese commit exacto pasó los controles y la aceptación en un clon limpio, con un entorno comprobado por hash y sin configuración de usuario. El agente trabaja en una copia sin `.git` ni `.lictor/`, pero corre con tus permisos, así que por ruta absoluta sigue alcanzando `.git`, `.lictor/`, el entorno de verificación y `~/.netrc`. Esas escrituras se detectan y se deshacen mientras Lictor está vivo, y tras una muerte impiden reanudar, salvo que se reescriba también el checkpoint. Dos limitaciones de la v0.1 no las cierra ninguna fase de este plan: cualquier código del proyecto que se importe durante los tests corre en el mismo proceso que el runner, así que puede alterar el runner o forjar el informe de aceptación (basta con que `src/` registre un plugin al importarse); y un proceso que el agente deje vivo puede plantar en el entorno entre `prepare` y su hash, que entonces lo da por bueno. Se cerrarán con el sandbox del incremento 4. Hasta entonces el verde no resiste a un adversario, y `forbidden_paths` y `banned_patterns` son heurísticas: encarecen la trampa, no la impiden.
>
> Lo que sí está cerrado son vías concretas de carga antes de los tests: `src/` no entra en el arranque de Python, de modo que un `sitecustomize.py` no se ejecuta ni en `mypy` ni en `pytest`; un paquete en `src/` no sustituye a una dependencia, porque `src` va al final de la ruta; y las variables heredadas que cargan código (`PYTHONPATH`, `PYTHONSTARTUP`, `PYTEST_ADDOPTS` y similares) se limpian.

## ⚡ ¿Por qué Lictor?

Dejar a un agente de codificación suelto sobre un repositorio suele derivar en atajos indeseados. **Lictor** invierte el control: el agente propone el código, pero **un arnés inmutable decide qué entra al repositorio**.

| Problema habitual con agentes autónomos ❌ | Cómo lo gobierna Lictor 🛡️ |
| :--- | :--- |
| **Modifican los tests** para forzar que pasen en lugar de arreglar el código. | **Sellado SHA-256 (`L0-sello`):** las features Gherkin y el *driver* de aceptación quedan sellados en `.lictor/seal.json`. Cualquier alteración aborta o revierte el intento. |
| **Escriben tests que ya pasaban** sin probar realmente la nueva funcionalidad. | **Regla del Rojo (`red_check`):** antes de implementar un escenario pendiente, su test de aceptación está obligado a **fallar en rojo**. |
| **Silencian errores** añadiendo `# noqa`, `# type: ignore` o `# pragma: no cover`. | **Escáner de supresiones (`L0-supresiones`):** inspecciona cada línea añadida en el diff y rechaza el intento si detecta directivas prohibidas. |
| **Tocan archivos prohibidos** (`pyproject.toml`, configuración o estado interno). | **Fronteras de rutas (`L0-rutas` y `L0-estado`):** revierte automáticamente archivos fuera de `paths.writable` y protege `.lictor/` con instantáneas en memoria. |
| **Dejan el verde en ficheros que nadie versiona** (`.pyc` forjados, ficheros ignorados, plugins). | **Commit candidato en clon limpio:** los controles y la aceptación corren sobre lo que se va a commitear, con un entorno comprobado por hash. |
| **Rompen escenarios anteriores** al intentar arreglar el escenario actual. | **Verificación de no regresión (`L3`):** exige que pase el escenario actual **y** todos los escenarios que ya estaban en verde. |
| **Se quedan a medias** si se agota la cuota de suscripción o API. | **Checkpoints SQLite + Pausa limpia (`exit 50`):** guarda el estado exacto del grafo LangGraph y reanuda donde quedó al volver a ejecutar `lictor run`. |

---

## 🏭 ¿Qué es una factoría agéntica de software?

Una factoría agéntica de software (*AI Software Factory*) lleva el desarrollo a una cadena de producción: entra trabajo por un lado, sale por el otro, y cada paso es repetible y auditable. Combina pasos de código deterministas, pasos de agente y, cuando hace falta, aprobación humana.

Lictor aplica esa idea a un tramo concreto, de los escenarios Gherkin al commit verificado: los agentes escriben el *driver* y la implementación, y el arnés determinista decide qué entra. Cada paso deja rastro en `.lictor/journal.jsonl` y `.lictor/runs/`. Hoy no hay aprobación humana dentro del grafo: tú escribes la especificación y resuelves las cuarentenas.

Para profundizar en el concepto:

- 🎬 [**Programar con agentes ya no basta: monta tu Software Factory**](https://youtu.be/p6nnqerea7w), de Eric Risco (17 min). Qué es una AI Factory y cómo se monta una de principio a fin.
- 🎙️ [**AI Factory: el siguiente nivel de programar con agentes**](https://youtu.be/eYbDSOkXsdM?t=119), de Codemancers (del 01:59 al 14:17). Conversación sobre las *dark factories* y los límites de los revisores automáticos. El resto del episodio trata de otros temas.

---

## ✨ Características Principales

- 🔴🟢 **Ciclo Rojo → Verde Determinista:** Generación asistida del *driver* de aceptación (`pytest-bdd`), comprobación automática de la regla del rojo y sellado criptográfico en `.lictor/seal.json`. Un rojo solo vale si cada test ejecuta su escenario y falla por una aserción o por la interfaz sin implementar, y si deja de pasar cuando la interfaz devuelve una constante.
- 🛡️ **Defensa en Profundidad (`L0`–`L5`):** Tubería secuencial desde integridad del arnés (`L0`), análisis estático y tipos estrictos (`L1`), tests unitarios (`L2`), aceptación sin regresiones (`L3`), arquitectura y seguridad (`L4`), hasta pruebas de mutación (`L5`).
- ♻️ **Rojo → Verde → Refactor:** Tras el verde de cada escenario implementado en el que los controles del perfil encuentran algo que mejorar en sus líneas, una llamada aparte mejora el diseño sin cambiar el comportamiento; sin hallazgos, el refactor se omite sin llamar al agente. Se verifica como un intento: pasan los mismos controles, todos los verdes siguen en verde y no baja lo que medían los controles en el verde (casos que pasan y puntuaciones). Si pasa, entra como un commit `refactor(<ID>)` propio; si no, se descarta y el verde se queda. Nunca gasta intentos ni pone nada en cuarentena ([ADR-0010](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0010-refactor-tras-cada-escenario.md)).
- 🧬 **Aislamiento, Commits Atómicos y Cuarentena:** Cada escenario verificado produce un `git commit` limpio. Si un escenario agota sus intentos, el agente declara conflicto de especificación (`LICTOR: SPEC_CONFLICT`) o termina dos intentos seguidos sin cambiar nada y sin declararlo (`sin_cambios`), Lictor pone el escenario en **cuarentena** y continúa con el resto; si el código de un verde o un refactor posterior lo hace pasar, sale de ella como verde colateral. No hay nada que deshacer: el agente trabaja en una copia y la rama solo avanza con lo verificado.
- 📊 **Trazabilidad CloudEvents 1.0 e Informes Ejecutivos:** Bitácora append-only en `.lictor/journal.jsonl` y generación automática de `.lictor/report.md` con métricas de tokens, coste en USD, duración de agente vs. verificación y commits por escenario.
- 🏛️ **Arquitectura Hexagonal Pura:** Dominio 100 % libre de frameworks (`langgraph`, `pydantic`, `typer` prohibidos en el núcleo), blindado con contratos de `import-linter`.

---

## 🔄 Ciclo de Ejecución

El motor de orquestación ejecuta un grafo de estados de **20 nodos** con persistencia transaccional en SQLite (`PRAGMA synchronous = FULL`):

```mermaid
flowchart TD
    classDef entry fill:#1E293B,stroke:#38BDF8,stroke-width:2px,color:#F8FAFC
    classDef gate fill:#0F172A,stroke:#64748B,stroke-width:1.5px,color:#E2E8F0
    classDef agent fill:#2E1065,stroke:#A855F7,stroke-width:2px,color:#F3E8FF
    classDef red fill:#450A0A,stroke:#EF4444,stroke-width:2px,color:#FECACA
    classDef green fill:#064E3B,stroke:#10B981,stroke-width:2px,color:#ECFDF5
    classDef warn fill:#451A03,stroke:#F59E0B,stroke-width:2px,color:#FEF3C7

    Start(["🚀 lictor run"]):::entry --> preflight["🔍 preflight<br/>Verifica git limpio y salud del agente"]:::gate
    preflight -->|Fallo precondición| End(["🏁 END"]):::entry
    preflight -->|OK| load_spec["📜 load_spec<br/>Carga features/*.feature y verifica sello"]:::gate
    load_spec -->|Spec inválida| End
    load_spec -->|Sin sello válido| build_driver["🤖 build_driver<br/>Agente genera driver de aceptación"]:::agent
    load_spec -->|Sello intacto| red_check["🩸 red_check<br/>Verifica Regla del Rojo y sella SHA-256"]:::red
    build_driver -->|Cuota agotada| pause["⏸️ pause<br/>Checkpoint SQLite (Exit 50)"]:::warn
    build_driver -->|OK| red_check
    red_check -->|Fallo reintentable: repara su intento| build_driver
    red_check -->|Driver inválido| End
    red_check -->|Rojo verificado| pick_next["🎯 pick_next<br/>Selecciona siguiente escenario pendiente"]:::gate
    pick_next -->|Sin pendientes, sin refactor| verify_run["🧪 verify_run<br/>Controles del final del run, una vez sobre el último HEAD"]:::gate
    pick_next -->|Sin pendientes, con refactor| consolidate["♻️ consolidate<br/>Agente cierra lo que el trabajo dejó abierto"]:::agent
    consolidate -->|Cambios listos| verify_consolidation["🛡️ verify_consolidation<br/>Las mismas puertas que un refactor"]:::gate
    consolidate -->|Nada abierto, intentos o presupuesto agotados| verify_run
    consolidate -->|Cuota agotada| pause
    verify_consolidation -->|Falla: se descarta| consolidate
    verify_consolidation -->|Todo en verde| commit_consolidation["✅ commit_consolidation<br/>commit de la consolidación"]:::green
    commit_consolidation --> consolidate
    verify_run -->|Nada por afirmar| report["📊 report<br/>Genera .lictor/report.md"]:::green
    verify_run -->|El entorno cambió antes de ejecutarlos| End
    verify_run -->|Quedan tests por afirmar| assert_scenarios["🔎 assert_scenarios<br/>Vuelve a probar sobre HEAD lo que queda por afirmar"]:::gate
    assert_scenarios -->|Nada que preguntar| report
    assert_scenarios -->|Test que falla, sin test o que no comprueba| End
    assert_scenarios -->|Sin probar: lo afirma una persona| pause
    pick_next -->|Escenario actual| implement["🤖 implement<br/>Agente implementa el escenario"]:::agent
    implement -->|Cuota agotada| pause
    implement -->|SPEC_CONFLICT| quarantine["☣️ quarantine<br/>aísla escenario"]:::warn
    implement -->|Cambios listos| verify["🛡️ verify<br/>Puertas L0 → L1..L5 → Aceptación"]:::gate
    verify -->|Todo en verde| commit["✅ commit<br/>git commit atómico del escenario"]:::green
    verify -->|Fallo y quedan intentos| implement
    verify -->|Intentos agotados| quarantine
    commit -->|Refactor apagado| pick_next
    commit -->|Refactor activo| refactor["♻️ refactor<br/>Agente mejora el diseño sin cambiar el comportamiento"]:::agent
    refactor -->|Sin cambios o descartado| pick_next
    refactor -->|Cuota agotada| pause
    refactor -->|Cambios listos| verify_refactor["🛡️ verify_refactor<br/>Las mismas puertas, sin escenario propio"]:::gate
    verify_refactor -->|Falla: se descarta, el verde se queda| pick_next
    verify_refactor -->|Todo en verde| commit_refactor["✅ commit_refactor<br/>commit refactor propio"]:::green
    commit_refactor --> pick_next
    quarantine --> pick_next
    pause -.->|Reanudar lictor run| implement
    pause -.->|Reanudar lictor run| build_driver
    pause -.->|Reanudar lictor run| refactor
    pause -.->|lictor run --assert o --no-assert| commit_assertions["✍️ commit_assertions<br/>Registra lo afirmado en un terminal"]:::green
    commit_assertions --> report
    commit_assertions -->|HEAD cambió desde la prueba| End
    report --> End
```

---

## 📦 Requisitos e Instalación

### Requisitos Previos

- **Sistema operativo:** Linux o macOS. **Windows no está soportado:** el entorno de verificación, los grupos de procesos y las rutas del perfil son POSIX.
- **Python** `>= 3.12`
- **[uv](https://docs.astral.sh/uv/)** (gestor de paquetes y entornos de Astral)
- **Git** instalado y disponible en `PATH`
- **[Claude Code CLI](https://docs.anthropic.com/en/docs/agents-and-tools/claude-code/overview)** (`claude`) autenticado *(para el backend por defecto `claude-cli`)*

### Instalación

Lictor está en [PyPI](https://pypi.org/p/lictor). Instálalo como herramienta, fuera del proyecto en el que lo uses:

```bash
uv tool install lictor      # o: pipx install lictor
lictor --version
```

También puedes probarlo sin instalarlo con `uvx lictor --version`.

Para trabajar en el propio Lictor:

```bash
git clone https://github.com/jmorenobl/lictor.git
cd lictor
uv sync --all-groups
uv run lictor --help
```

Esa copia es editable, y con el venv del repositorio activado puede ir delante de la instalada en el `PATH`. `lictor --version` lo dice: `lictor 0.15.1 (editable, desde /ruta/al/repositorio)`. Una instalación desde PyPI dice solo la versión.

---

## 🚀 Guía de Inicio Rápido

### 0️⃣ Crea el proyecto

Lictor trabaja sobre un proyecto `uv` con su `uv.lock` y un repositorio git. Para empezar de cero:

```bash
uv init --lib calculadora && cd calculadora   # ya crea el repositorio git
git branch -m main                            # solo si quieres otro nombre para la rama
uv add --dev pytest pytest-bdd ruff mypy      # las herramientas que usan los controles del perfil
```

`uv init` ya inicializa el repositorio, con tu rama por defecto: un `git init -b main` después no hace nada y solo avisa. A Lictor le da igual cómo se llame la rama.

`uv init --lib` deja un paquete en `src/`. El driver crea ahí la interfaz que necesiten sus pasos, sin lógica, y el agente la implementa escenario a escenario. Todas las dependencias, también las de desarrollo, van antes de la primera ejecución: el agente no puede tocar `pyproject.toml` ni `uv.lock`. Si quieres medir cobertura, añade también `pytest-cov`.

### 1️⃣ Inicializa el proyecto

```bash
# Detecta automáticamente el perfil (ej. python-uv@0.6) y crea lictor.json
lictor init
```

```text
Configuración inicializada en 'lictor.json':
  Perfil: python-uv@0.6
  Modelo: claude-sonnet-5-5 en cada papel (backend.model.<papel>; otro con --model)
  hints: «Python >=3.14, gestor uv, tests con pytest. El código va en src/<paquete>/.»
    Lo lee el agente en cada llamada: ajústalo a tu proyecto.
  .gitignore: añadidas .lictor/, __pycache__/, *.pyc, .venv/, .pytest_cache/, .mypy_cache/, .ruff_cache/, .coverage, .coverage.*
  Skill de Lictor para Claude Code: .claude/skills/lictor/SKILL.md
  Skill de Lictor para Claude Code: .claude/skills/lictor-bootstrap/SKILL.md
Siguiente paso: escribe los escenarios en features/ si aún no están (en Claude Code, la skill de Lictor te ayuda a redactarlos), haz commit y ejecuta `lictor doctor`.
```

La versión de Python de `hints` sale del `requires-python` de `pyproject.toml`. Revisa `hints` antes del commit (ver «Qué va en `hints`», más abajo).

`init` va antes que los escenarios porque instala la skill que ayuda a escribirlos (ver «La skill de Lictor para Claude Code»).

### 2️⃣ Escribe tus escenarios Gherkin en `features/`

Con Claude Code, pídeselos a la skill de Lictor: te propone escenarios, te pregunta por los casos que quedan abiertos y no escribe nada que no hayas aprobado.

Cada escenario debe ir etiquetado con un identificador único `@<PREFIJO>-<NÚMERO>` (por ejemplo, `@IVA-001`):

```gherkin
# features/iva.feature
# language: es
Característica: IVA de una factura

  @IVA-001
  Escenario: IVA general
    Dado una factura con importe 100
    Cuando calculo el IVA general
    Entonces el total es 121

  @IVA-002
  Escenario: IVA reducido
    Dado una factura con importe 100
    Cuando calculo el IVA reducido
    Entonces el total es 110

  @IVA-003
  Escenario: Importe negativo
    Dado una factura con importe -5
    Cuando calculo el IVA general
    Entonces se rechaza por importe no válido
```

> 💡 *Puedes explorar este proyecto de ejemplo directamente en el directorio [`examples/demo-iva/`](https://github.com/jmorenobl/lictor/tree/master/examples/demo-iva).*

### 3️⃣ Haz commit y diagnostica

```bash
git add -A && git commit -m "chore: proyecto inicial"   # la ejecución parte del último commit

# Comprueba lo mismo que `lictor run` antes de llamar al agente, entorno de verificación incluido
lictor doctor
```

```text
✓ Configuración válida: perfil 'python-uv@0.6'
✓ Repositorio con commits
✓ Árbol git limpio
✓ Escenarios
✓ Identidad git
✓ Ejecutor
✓ Directorio temporal
✓ Comandos de verificación
✓ Entorno de verificación
Doctor: todas las comprobaciones pasaron.
```

`doctor` construye de verdad el entorno de verificación, en un directorio desechable, sin tocar el de una ejecución. Si hay una ejecución en curso, comprueba todo lo demás y deja el entorno como «no comprobado». Si `lictor.json` no carga, lo marca con ✗ y comprueba igualmente lo que no depende de él.

### 📝 Qué va en `hints`

`hints` es texto libre de `lictor.json` que reciben el driver y el implementador en cada llamada. Sirve para la **interfaz**: lo que el agente necesita saber del proyecto y que no está en el Gherkin. Por ejemplo, dónde vive el código, el nombre y la firma de la función que prueban los tests, cómo se prueba una CLI o qué módulo fija `[project.scripts]`.

No sirve para reglas de **comportamiento**. Nada comprueba `hints`: si una regla importa, escríbela como escenario. En la pasada de prueba, `hints` decía que `main` nunca termina el proceso, ningún escenario lo cubría, y `--help` lo terminaba igual.

Desde la 0.37.0, `hints` y `scoped_hints` también llevan las reglas del código de una tanda; las que duran van en el `CLAUDE.md` del proyecto. Dónde va cada regla (un escenario, un control, un test tuyo, `CLAUDE.md` o `hints`) y cómo escribirla para que el agente la siga y se pueda comprobar si la siguió está en [Cómo escribir las reglas del proyecto](docs/writing-rules.md): nueve reglas, cada una con su prueba de sí o no y un antes y un después de proyectos reales. La skill de Lictor las aplica contigo.

Las instrucciones de cómo escribir el driver (`acceptance.driver_hints`) son del perfil `python-uv` y se leen de él en cada carga, así que sus mejoras llegan a todos los proyectos. Un `lictor.json` no puede declararlas sobre un perfil que las declara: Lictor lo rechaza al cargar. Lo propio del proyecto va en `hints`. Con `generic`, que no las declara, las escribe el proyecto.

### 💻 Probar una CLI

El proyecto no se instala en el entorno de verificación, así que el ejecutable de una CLI no existe allí. Los tests la prueban dentro del proceso:

- **Una función de entrada con `argv`.** Por ejemplo, `romanos.cli:main(argv: list[str]) -> int`. Los tests la llaman y leen la salida con `capsys`; nunca lanzan `romanos …`.
- **Decide antes si `main` devuelve el código de salida o termina el proceso.** `argparse` termina con `SystemExit` en `--help` y en sus propios errores, con mensajes en inglés. Si eso importa, escríbelo como escenario.
- **Lo que fija `pyproject.toml` va antes del run.** El agente no puede tocarlo, así que el `[project.scripts]` lo añades tú. El módulo y la función que nombres ahí van en `hints`, para que el driver los respete.

Un `hints` para una CLI:

```text
Python >=3.14, gestor uv, tests con pytest. El código va en src/romanos/. La CLI es
romanos.cli:main(argv: list[str]) -> int, declarada en [project.scripts]; los tests la llaman en
el proceso y leen stdout y stderr con capsys; el proyecto no está instalado, así que no se lanza
el ejecutable.
```

### 🤝 La skill de Lictor para Claude Code

`lictor init` instala en `.claude/skills/lictor/SKILL.md` una skill que ayuda a preparar el proyecto, a redactar los escenarios contigo y a leer los resultados. Nunca escribe tests ni código, ni lanza `lictor run`, ni hace commits: los escenarios los decides tú, y te pregunta por los casos que el contrato deja abiertos.

Instala además `lictor-bootstrap`, para empezar un proyecto o adoptar Lictor en uno que ya existe. Decide contigo por dónde se entra en él (`entry_points`), qué servicios necesitan los tests y con qué controles se vigila, escribe una base de pruebas que apruebas tú y no termina hasta que `lictor doctor` no tenga ✗. Tampoco hace commits ni lanza `lictor run`. En un repositorio que aún no tiene `lictor.json`, `lictor skill` instala las dos.

Cada fichero es solo un esbozo: al cargarse, Claude Code ejecuta `lictor skill --show`, que imprime la skill de la versión instalada, así que al actualizar Lictor la skill se actualiza sola. Commitéalo para que lo tenga todo el equipo: el agente de Lictor no lo carga. Si el esbozo no es el de tu versión, `lictor doctor` lo avisa y `lictor skill` lo restaura. Si no la quieres, usa `lictor init --no-skill`.

### 4️⃣ Ejecuta el ciclo autónomo y consulta el informe

```bash
# Implementa y verifica todos los escenarios, en un worktree y una rama propios
lictor run --branch iva

# Consulta el estado de cada ejecución, también desde otra terminal mientras trabaja
lictor status

# Regenera y muestra la ruta del informe en Markdown de una ejecución
lictor report --branch iva
```

`lictor run` no trabaja en tu checkout: crea un worktree desde el último commit en `~/.lictor/worktrees/<repo>-<hash>/iva`, con la rama `lictor/iva`, y ejecuta allí todo el run. Puedes seguir trabajando y haciendo commits en tu checkout mientras corre. Lo que no hayas confirmado no entra, y `run` te lo avisa. Sin `--branch`, la rama se llama como la ejecución (`lictor/20261110-101500-3f9c`). Un `lictor run` posterior desde tu checkout reanuda la que quedó a medias; si hay varias, pide `--branch`, y `--new` empieza otra a su lado, así que pueden correr varias a la vez. Para usar otro sitio en esta máquina, apunta `LICTOR_HOME` a otro directorio, nunca dentro del temporal. Si lanzas `lictor run` dentro de un worktree enlazado que ya tengas, trabaja en él tal cual.

Mientras trabaja, `lictor run` cuenta cada paso en stderr, y stdout queda para el resultado. Con `--quiet` no cuenta nada:

```text
Entorno de verificación listo.
Escenarios: 3 (0 en verde, 3 pendientes).
driver: escribiendo el driver, intento 1 de 2…
driver: sellado (1 llamada, 0,07 $).
IVA-001: implementando, intento 1 de 3…
IVA-001: verde, intento 1, 28 s, 0,03 $.
IVA-001: refactorizando sin cambiar el comportamiento…
IVA-001: refactor sin cambios, nada que mejorar, 12 s, 0,01 $.
IVA-002: implementando, intento 1 de 3…
IVA-002: verde, intento 1, 27 s, 0,02 $.
IVA-002: refactorizando sin cambiar el comportamiento…
IVA-002: refactor aplicado, 25 s, 0,02 $.
IVA-003: implementando, intento 1 de 3…
IVA-003: verde, intento 1, 31 s, 0,02 $.
IVA-003: refactorizando sin cambiar el comportamiento…
IVA-003: refactor sin cambios, nada que mejorar, 10 s, 0,01 $.
Total: 7 llamadas, 0,18 $; 3 en verde, 0 en cuarentena, 0 pendientes.
```

`lictor status` dice, para cada ejecución con su rama, en qué escenario e intento está, cuántos verdes lleva y cómo llegaron (implementados, colaterales, de antes), y las llamadas y el coste acumulados. El informe y la evidencia están en el `.lictor/` del worktree.

<details>
<summary>📄 <strong>Ver ejemplo de informe generado en <code>.lictor/report.md</code></strong></summary>

```markdown
# Informe de ejecución de Lictor

## Resumen
- **Ejecución**: 20261110-101500-3f9c
- **Escenarios en verde**: 3
- **Escenarios en cuarentena**: 0
- **Escenarios pendientes**: 0
- **Código de salida**: 0
- **Motivo**: Ejecución completada: 3 escenarios en verde
- **Llamadas al agente**: 7 (driver: 1, refactor: 3)
- **Coste total**: 0,1823 $
- **Duración total**: 2 min 31 s (agente 1 min 58 s, verificación 9 s)

## Escenarios
| ID | Nombre | Estado | Refactor | Intentos | Llamadas | Tokens (entrada / salida) | Coste | Tiempo agente | Tiempo verificación | Commit |
|---|---|---|---|---|---|---|---|---|---|---|
| driver | Driver de aceptación | sellado | - | 1 | 1 | 61204 / 2310 | 0,0710 $ | 41 s | - | 3f9c2a7b1d04 |
| IVA-001 | IVA general | verde | sin cambios | 1 | 1 | 41120 / 890 | 0,0257 $ | 25 s | 3 s | a1b2c3d4e5f6 |
| IVA-002 | IVA reducido | verde | aplicado | 1 | 1 | 38850 / 640 | 0,0212 $ | 24 s | 3 s | 0e4f5a6b7c8d |
| IVA-003 | Importe negativo | verde | sin cambios | 1 | 1 | 40010 / 710 | 0,0227 $ | 28 s | 3 s | 9a7b8c6d5e4f |
| refactor | Todos los refactors | - | - | - | 3 | 52400 / 1210 | 0,0417 $ | 44 s | 3 s | - |
| **Total** | | | | | 7 | 233584 / 5760 | 0,1823 $ | 2 min 42 s | 12 s | |

*La entrada incluye la caché: los tokens leídos y escritos en ella, que son casi toda la entrada de un agente.*

## Cuarentenas
- *Ningún escenario en cuarentena.*

## Intentos fallidos por nivel
- *Sin fallos registrados.*

## Verificaciones
| Escenario | Intento | Resultado | Error |
|---|---|---|---|
| IVA-001 | 1 | verde | - |
| IVA-002 | 1 | verde | - |
| IVA-003 | 1 | verde | - |

## Controles en medición
- *Ningún control en medición.*

## Puntuaciones
- *Ningún control registró puntuación.*

## Drivers rechazados
- *Ningún driver rechazado.*
```

</details>

### 5️⃣ Integra la rama `lictor/…`

El resultado es la rama de la ejecución, ya en tu repositorio, y el motivo final te lo recuerda: «El resultado está en la rama lictor/iva: intégralo con `git merge lictor/iva` o con una pull request». Lictor nunca integra en tu rama. Revisa el código y el driver, y después:

```bash
git merge lictor/iva                  # o abre una pull request desde lictor/iva
lictor retire iva --delete-branch     # retira el worktree y borra la rama, ya integrada
```

Si tu rama avanzó mientras corría la ejecución, el merge junta las dos: vuelve a verificar antes de dar el resultado por bueno (`lictor check`).

---

## 🛠️ Referencia de la CLI

### Comandos Disponibles

| Comando | Opciones | Descripción |
| :--- | :--- | :--- |
| `lictor init` | `--profile, -p <nombre>`<br/>`--model, -m <id>`<br/>`--force, -f`<br/>`--no-skill` | Inicializa `lictor.json` en el repositorio detectando el perfil del proyecto (o aplicando el indicado), actualiza `.gitignore` e instala los esbozos de las skills de Lictor para Claude Code (salvo con `--no-skill`). |
| `lictor skill` | `--show`<br/>`--name <nombre>`<br/>`--part <parte>` | Instala o restaura los esbozos de las skills en `.claude/skills/lictor/` y `.claude/skills/lictor-bootstrap/`, sin tocar `lictor.json`. Con `--show` imprime la skill completa de la versión instalada, sin escribir nada; `--name` elige la skill (`lictor`, por omisión, o `bootstrap`) y `--part`, una sola de sus partes, si las tiene. |
| `lictor doctor` | `--json` | Comprueba, sin llamar al agente, lo mismo que `lictor run` al empezar: `lictor.json`, el árbol `git` (en tu checkout, lo sin confirmar es un aviso: no entra en la ejecución), identidad git, ejecutor, directorio temporal privado, que existen los programas de los controles (también los de `"stage": "check"`, que un run no busca) y de la aceptación, y que `verification.prepare` construye el entorno. Avisa (⚠) si hay controles que solo corren en `lictor check`, y si el prompt del driver, en el peor caso, pasa de la mitad del contexto del modelo. Dice con cuánto contexto empezó cada llamada del último run que lo midió, y qué puedes quitar en tu configuración. Lo informa todo, sin parar en el primer fallo; con `--json`, en un solo documento. |
| `lictor check` | `--level, -l <niveles>`<br/>`--control, -c <id>` (repetible)<br/>`--keep-going` | Verifica como `lictor run`: los controles y la aceptación (`--control acceptance`) en un clon limpio y en el entorno de verificación. Ejecuta también los controles con `"stage": "check"`, que un run deja para aquí, y los marca «(solo en check)». Lo que está sin confirmar se verifica como el commit que resultaría de confirmarlo, fuera de la rama. Para en el primer fallo bloqueante salvo con `--keep-going`. Deja la evidencia en `.lictor/check/`. |
| `lictor register` | `<ID>...` | Registra en verde escenarios que el código ya cumple y cuyo test ya está en HEAD (ver «Adoptar Lictor en un proyecto existente»); los IDs van repetidos o separados por comas. Ejecuta la aceptación en el entorno de verificación: registra sin preguntar lo que prueba el impostor de la interfaz, y el resto como afirmación tuya, tras explicar lo que afirmas y preguntártelo en tu terminal (sin terminal no afirma nada). Sin test, o con uno que falla o no comprueba el resultado, no registra nada. |
| `lictor run` | `--branch <nombre>`<br/>`--new`<br/>`--replace`<br/>`--conflict dismiss\|hold`<br/>`--hold <ID>`<br/>`--assert <ID>`<br/>`--no-assert`<br/>`--quiet, -q` | Ejecuta o reanuda el grafo determinista desde el último checkpoint para implementar y verificar todos los escenarios, en un worktree y una rama propios (`lictor/<nombre>`) creados desde el último commit. Desde tu checkout reanuda la ejecución a medias, o la de `--branch`, salvo que ya no se pueda reanudar: lo dice con su causa. `--new` empieza otra; con `--branch` de una ejecución que ya existe, la reemplaza guardando antes su evidencia en `.lictor/retired/`, y si su rama tiene commits que ninguna otra rama tiene, solo con `--replace`, que los descarta. `--conflict` da la decisión de la persona sobre un conflicto con el que se selló el driver (`dismiss`, o `hold` con al menos un `--hold <ID>`): solo vale al reanudar una ejecución que la espera. `--assert <ID>` (repetible o con comas; se responde a la pregunta en un terminal, y sin él no afirma nada) o `--no-assert` dan la afirmación de la persona al reanudar una ejecución pausada al final para ello. Cuenta cada paso en stderr salvo con `--quiet`. |
| `lictor status` | `--branch <nombre>`<br/>`--json` | Muestra el estado de cada ejecución lanzada desde tu checkout, con su rama y su worktree, a partir del checkpoint SQLite y la bitácora de eventos: escenario e intento en curso, verdes implementados y colaterales, llamadas y coste. De una ejecución sin terminar dice si se puede reanudar y, si no, por qué, con la orden que sigue. Se puede lanzar durante una ejecución. |
| `lictor report` | `--branch <nombre>`<br/>`--run <run_id>` | Regenera el informe `.lictor/report.md` de una ejecución a partir de su `.lictor/journal.jsonl`, deja una copia en `.lictor/runs/<run_id>/report.md` y muestra su ruta. Desde tu checkout pide `--branch`: sin él, nombra las ejecuciones que hay y sale con 10. |
| `lictor retire` | `<nombre>`<br/>`--delete-branch`<br/>`--abandon` | Retira el worktree de la ejecución de `lictor/<nombre>` después de integrarla. Se niega si tiene cambios sin confirmar o una ejecución sin terminar, y dice si se puede reanudar; `--abandon` la retira sin terminar, guardando su evidencia. Nunca borra la rama sin que lo pidas, y con `--delete-branch` solo si ya está integrada (`git branch -d`). |

### Códigos de Salida Estables

Diseñados para integrarse de forma predecible en pipelines de CI/CD y scripts de automatización. Cada salida explica su motivo en stderr, en `.lictor/journal.jsonl` y en `.lictor/report.md`:

| Código | Constante (`ExitCode`) | Significado |
| :---: | :--- | :--- |
| **`0`** | `OK` | Todos los escenarios (o controles en `lictor check`) pasaron en verde. Desde la 0.36.0, un run sin nada pendiente (todo en verde para su texto de ahora y nada retirado) no llama a ningún agente: pasa la aceptación sobre HEAD y acaba con 0 diciendo «Nada pendiente» solo si todos los verdes pasan; un verde roto en HEAD acaba con 10. |
| **`1`** | `INTERNAL_ERROR` | Error interno inesperado del runtime. |
| **`10`** | `PRECONDITION` | Hay que cambiar algo del proyecto: árbol `git` sucio, configuración inválida o un comando vacío, spec/driver inválido o sello alterado (`SealTamperedError`). Desde la 0.33.0 también acaba con 10 un run con escenarios que la persona no afirmó en la pausa del final (quedan pendientes, y el run siguiente en ese worktree vuelve a preguntar), o con un test por afirmar que ya no se puede preguntar (no pasa, no existe, no comprueba el resultado o es de dos escenarios). En `lictor check`, un control bloqueante que falla. |
| **`11`** | `SPEC_CONFLICT` | El agente declaró contradicción, imposibilidad o un hueco de la especificación que decide una persona (`LICTOR: SPEC_CONFLICT`): un escenario entró en cuarentena por ello y sigue en ella al terminar (una cuarentena de la que sale con el código de un verde posterior deja de contar, y el conflicto queda refutado), o el driver la declaró y la ejecución paró sin gastar los intentos restantes. Desde la 0.32.0 también es una **pausa**: el driver se selló con un conflicto que nombra un escenario pendiente que sigue sin pasar, y la ejecución espera, antes de implementar nada, a que una persona decida con `lictor run --branch <nombre> --conflict dismiss` (seguir) o `--conflict hold --hold <ID>` (retener escenarios, que no se implementan ni entran como colaterales; el run acaba con 11 y los nombra). La tercera vía es corregir el `.feature` y lanzar `lictor run --new --branch <nombre> --replace`. `lictor status --json` lo distingue con `awaiting_decision`. Desde la 0.33.0 también es la **pausa del final**: con todo lo demás hecho, hay tests que pasan en HEAD y que Lictor no pudo probar que comprueben el resultado (un resultado de la interfaz que no se puede alterar, un perfil sin impostor de la interfaz o un escenario reabierto), y la ejecución espera que una persona los afirme en su terminal con `lictor run --branch <nombre> --assert <ID>`, respondiendo a la pregunta, o los deje pendientes con `--no-assert` (el run acaba con 10). Nunca los afirma el agente que orquesta. `lictor status --json` lo distingue con `awaiting_assertion`. |
| **`20`** | `RUN_CONTROL` | Desde la 0.38.0. El run hizo todo su trabajo y sus verdes están en su rama, pero un control bloqueante con `"stage": "run"` falla al final, sobre su último HEAD. Ningún escenario tiene la culpa ni se retira ningún verde: arréglalo antes de integrar. Con cuarentenas sale 30, y con escenarios apartados por un conflicto 11; el motivo dice lo mismo. |
| **`30`** | `QUARANTINED` | Al menos un escenario sigue en cuarentena al terminar: agotó `max_attempts`, o el agente terminó dos intentos seguidos sin cambiar nada y sin declarar un conflicto (`sin_cambios`: lee lo que respondió, en `report.md`; si pregunta algo, respóndelo en la especificación o en `hints` y lanza `lictor run --new`); uno que el código de un verde o un refactor posterior hace pasar sale de ella y no cuenta. Si todos sus intentos fallaron por un error del propio driver, el motivo es `driver_sospechoso`; si el agente dijo que el driver sellado le impide cumplirlo, `driver_declarado`, con lo que hace la persona: integrar la rama del run, corregir el driver en el checkout sin tocar el escenario y lanzar `lictor run --new`. |
| **`40`** | `ENVIRONMENT_UNAVAILABLE` | No se pudo ejecutar por el entorno, al arrancar o a mitad de ejecución: el agente no tiene sesión o no responde, git no tiene identidad para los commits, falta un programa de los controles o de la aceptación, el directorio temporal no es privado, o no se pudo preparar el entorno de verificación. No es un fallo del trabajo y no penaliza escenarios: no gasta intentos ni pone nada en cuarentena. Arregla el entorno y relanza `lictor run`; `lictor doctor` dice qué falla. |
| **`50`** | `RATE_LIMITED` | Ejecución pausada en checkpoint por límite de cuota de la suscripción/API. Reanudable ejecutando `lictor run`. |
| **`60`** | `BUDGET` | Ejecución pausada entre escenarios, o antes de llamar al driver, porque esta invocación agotó su presupuesto (`--max-cost`, `--max-minutes` o `limits.budget`). Reanudable ejecutando `lictor run`, con un presupuesto nuevo. |

---

## 🛡️ Puertas de Calidad (`L0`–`L5`)

Las puertas L0 miran el árbol del agente. Los controles y la aceptación corren en un **clon limpio de un commit candidato**, fuera de la rama, y la rama avanza a ese SHA exacto solo si pasan: lo verificado es lo commiteado.

Cada intento del agente atraviesa una tubería de verificación secuencial que **corta en el primer fallo bloqueante** y condensa el error para alimentar el siguiente intento. El mensaje queda acotado por `limits.error_max_chars` y siempre conserva el motivo; el error completo va a `.lictor/runs/`. Los controles `measure` no bloquean, pero su resultado y su salida quedan registrados en `.lictor/journal.jsonl` y `.lictor/report.md`:

| Nivel | Puerta | Qué verifica | Modo |
| :---: | :--- | :--- | :---: |
| **L0** | `L0-sin-cambios` | Un intento cuyo árbol es igual a HEAD falla antes de ejecutar nada. | `block` |
| **L0** | `L0-rutas` | El agente solo puede modificar `paths.writable`. Cualquier cambio en rutas protegidas o en `forbidden_paths`, un borrado incluido, y cualquier enlace simbólico o repositorio anidado, falla el intento; lo que hizo el agente se descarta con su copia. | `block` |
| **L0** | `L0-alcance` | Solo en el refactor: descarta el que modifica, mueve o borra un fichero de código que ya existía y que su escenario no cambió, salvo el otro lado de un clon que la orden le nombra. Los ficheros nuevos y los tests unitarios pueden seguir al código. El verde se queda. | `block` |
| **L0** | `L0-sello` | Comprueba que ningún archivo en `features/` ni en `paths.driver` haya cambiado respecto a los hashes `SHA-256` de `.lictor/seal.json`. | `block` |
| **L0** | `L0-supresiones` | Analiza las líneas que añade el resultado del agente, también en binarios, bloqueando `suppressions` y las expresiones de `banned_patterns`, sin distinguir mayúsculas: `# noqa`, `#type:ignore`, `# ruff: noqa`, `pytest.skip(`… | `block` |
| **L0** | `L0-estado` | Guarda en memoria el estado de `.lictor/` (con el WAL del checkpoint), `lictor.json`, HEAD y los ficheros de control de `.git` antes de cada ventana del agente y cada comando. Si algo cambió, lo restaura y falla el intento sin verificarlo, con el evento `lictor.state.tampered.v1` ([ADR-0001](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0001-estado-en-dot-lictor.md)). | `block` |
| **L0** | `L0-entorno` | Compara el hash del entorno de verificación, con todos sus ficheros, antes y después de ejecutar los comandos. Si no coincide, falla el intento, reconstruye el entorno y deja el evento `lictor.env.tampered.v1`. | `block` |
| **L1** | Análisis estático | Linter (`ruff check`), formato (`ruff format --check`) y chequeo estricto de tipos (`mypy --strict`). | `block` |
| **L2** | Pruebas unitarias | Ejecución rápida de tests unitarios aislados (`pytest tests/unit`) con lectura de JUnit XML. | `block` |
| **L3** | Aceptación y no regresión | Enlaza cada test con el escenario de Gherkin que ejecutó (en `python-uv`, el que informa el plugin del perfil; sin él, por el `@ID-NNN` del nombre): exige que el escenario actual pase **y que ningún escenario previamente en verde haya regresionado**. Los pendientes que el mismo árbol también hace pasar se registran como verdes colaterales sin llamar al agente. | `block` |
| **L4** | Arquitectura, cobertura y seguridad | Contratos de capas (`lint-imports`), cobertura de ramas (`>= 90 %` global, `>= 95 %` dominio), vulnerabilidades (`pip-audit`) y secretos (`gitleaks`). | `block` |
| **L5** | Mutación | Pruebas de mutación (`mutmut`) sobre el dominio y los módulos pequeños de la aplicación para medir la fortaleza real de la suite unitaria. En GitHub Actions corre en cada pull request y en cada push a `master`, en partes (`mutation-K`, cada una con su job «Mutación (parte K de N)») a la vez que el resto de la autoverificación, y en un run de Lictor sobre sí mismo no corre en cada intento (`"stage": "check"`). Registra resultado, salida y puntuación: `scripts/mutation_score.py` deja los recuentos donde los lee el lector `mutation`, de la pasada entera o de una parte (`--shard K/N`) (si no puede listar los mutantes, no deja informe y el control falla), y el informe muestra, en «Puntuaciones» sea cual sea el modo, por ejemplo, «96,1 % (1585 de 1649 muertos; 64 vivos, 0 por tiempo)», y deja la lista de supervivientes en `mutation-survivors.txt`. Con `min_score` el control falla por debajo de ese porcentaje: el de Lictor exige un 95 % en cada parte, sobre sus propios mutantes. | `block` (con `min_score`) o `measure` |

---

## ⚙️ Configuración (`lictor.json`)

El archivo `lictor.json` define el perfil del proyecto, el backend del agente, los límites de intentos, las fronteras de rutas y los controles. Puedes consultar su esquema formal en [`schema/lictor.schema.json`](https://github.com/jmorenobl/lictor/blob/master/schema/lictor.schema.json).

> [!IMPORTANT]
> - **Modelo y esfuerzo por papel:** `backend.model` da el modelo de cada papel (`driver`, `implement`, `refactor`), y cada uno exige el identificador completo con versión (p. ej. `claude-sonnet-5-5`) y rechaza alias mutables como `sonnet` o `latest`. `backend.effort` da, si quieres, el esfuerzo de cada papel (`low`, `medium`, `high`, `xhigh` o `max`); sin darlo, el del backend. Qué esfuerzos admite un modelo, y cuál usa por defecto, depende del modelo: en el informe, «—» es el esfuerzo por defecto de ese modelo, que no es el mismo en todos. Basta con escribir los papeles que cambian, y `report.md` y `status --json` dan llamadas, turnos y coste por papel y modelo para comparar ejecuciones.
> - **Fronteras disjuntas:** `paths.writable` nunca puede solaparse con `paths.driver`, ni con `paths.protected` salvo en un caso: una ruta protegida estrictamente dentro de una escribible, un fichero tuyo entre los del agente, que `L0-rutas` rechaza si cambia.
> - **Marcador JUnit:** Todo control o suite de aceptación con `"report": "junit"` debe incluir `{out}` en su comando `run`.

<details>
<summary>⚙️ <strong>Ver ejemplos de <code>lictor.json</code> y estructura de <code>.lictor/</code></strong></summary>

### Ejemplo de `lictor.json`

`lictor init` escribe solo lo que decide la persona. Lo demás (`paths`, `acceptance`, `controls`, `agent_tools`, `gitignore`, `limits`, `retention`, `refactor`) sale del perfil o del valor por defecto en cada carga, así que una mejora del perfil llega al proyecto sin editar su `lictor.json`:

```json
{
  "version": "0.1",
  "profile": "python-uv@0.6",
  "backend": {
    "model": {"driver": "claude-sonnet-5-5", "implement": "claude-sonnet-5-5", "refactor": "claude-sonnet-5-5"}
  },
  "hints": "Python 3.12, gestor uv, tests con pytest. El código va en src/<paquete>/."
}
```

**Los controles se cambian por `id`.** En `controls` solo van los cambios sobre los del perfil. Con el `id` de un control del perfil se cambian solo los campos escritos, y `"enabled": false` lo quita. Con otro `id` se añade un control, y entonces hacen falta `level` y `report`, y además `run`, o `reads` y `adds` si lee la ejecución de otro (ver «La cobertura lee la ejecución de `unit`»); va detrás del que tenga delante en la lista, o al final si es el primero:

```json
{
  "profile": "python-uv@0.6",
  "controls": [
    {"id": "unit", "timeout_s": 900},
    {"id": "types", "enabled": false},
    {"id": "audit", "level": "L4", "run": "uv run pip-audit", "report": "exit-code"}
  ]
}
```

Un `lictor.json` con todo copiado, como los que escribía la 0.2.0, ya no vale: pide `python-uv@0.1`, que ya no existe. Una lista vacía no quita los controles: cada uno se quita con `"enabled": false`, que no admite otros campos a su lado.

**Cada control dice cuándo corre** (`stage`, [ADR-0007](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0007-momento-de-cada-control.md)). Por defecto es `"attempt"`: corre en cada intento de un run, y el agente recibe su fallo. Con `"stage": "run"` (desde la 0.38.0) no corre en ningún intento: el run lo ejecuta una vez al final, sobre su último HEAD, y también corre en `lictor check`. Con `"stage": "check"` el run no lo ejecuta, y solo corre en `lictor check`. Va en `run` lo que tarda mucho en cada intento y nunca falla, como los unitarios de un proyecto grande: `report.md` lo propone cuando lo mide. Si falla al final, el run sale con 20, sin culpar a ningún escenario, y el arreglo es tuyo. No puede ir en `run` el control `api`, ni uno que lee un control de cada intento, ni uno donde un test tuyo espera a un escenario. Va en `check` lo que el agente no necesita ver para corregir su trabajo: lo que no cabe en el tiempo de un intento, como la mutación, o lo que el intento no puede cambiar, como la auditoría de las dependencias. Se escribe por `id`, como `mode`, y vale con los dos modos y con `min_score`:

```json
{"controls": [{"id": "mutation", "stage": "check"}]}
```

Un control `check` solo protege lo que integras si tu CI ejecuta `lictor check`. El run los nombra en «Controles solo en `lictor check`» de `report.md` y en el motivo final, si guardó algún verde; `lictor doctor` lo recuerda con un ✓, diciendo cuáles declara el perfil y cuáles escribe tu `lictor.json`. Si `lictor check` falla después de un run, los escenarios siguen en verde y el arreglo es tuyo, como el de una CI que falla después de fusionar. Los controles del perfil `python-uv` van en cada intento salvo `suite`, que ejecuta `pytest` sin ruta, todos los tests juntos, solo en `lictor check`: un test que pasa en `unit` y en la aceptación por separado pero falla al correr con los demás hace fallar `lictor check`. En el `lictor.json` de Lictor, `mutation` y `audit` van en `check`, y `suite` está desactivado.

**El presupuesto de la suite** (`budget_s`, en un control de orden o en `acceptance`): los segundos que esa orden debería tardar. Un run nunca falla por tiempo: cada ejecución por encima queda en el journal, la terminal avisa la primera vez y `report.md` lo cuenta en «Presupuesto de la suite». Solo `lictor check`, con el trabajo cerrado (todos los escenarios en verde), ejecuta otra vez lo que pasó de su presupuesto y falla si las dos ejecuciones pasan; con trabajo abierto dice que fallaría. Tiene que ser menor que `timeout_s`, que es lo único que corta. Elige al menos el doble de la mediana que da «Duración de los controles»; `report.md` dice también, en «Pirámide de tests», cuántos tests y segundos tiene cada capa, los escenarios y los tests más lentos, y cómo creció la aceptación en el run.

```json
{"controls": [{"id": "unit", "budget_s": 30}], "acceptance": {"run": "…", "budget_s": 60}}
```

**Lo que ejecuta un comando que el perfil no sabe leer** (`executes`, 0.38.2). Si `lictor doctor` dice «No se puede saber qué ejecuta el comando del control 'mutation'», ese comando calla lo que los controles no ven de todo el proyecto. Si sabes qué tests ejecuta, decláralo: `{"id": "mutation", "executes": ["tests/unit"]}` (`[]` si no ejecuta tests). `doctor`, `run.started` y `report.md` lo dicen siempre como declarado, no leído; una ruta sin tests es un aviso, y declararlo en un comando que el perfil sí lee es un error (10). Al final del run, un comando declarado sin informe JUnit no cuenta como que ejecutó sus tests.

**El refactor tras cada escenario está activado por defecto** ([ADR-0010](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0010-refactor-tras-cada-escenario.md)). Después de cada verde que implementó el agente en cuyas líneas los controles de medida (complejidad, duplicación, módulos muertos) encuentran algo, o que añadió un fichero con nombre provisional (`tmp`, `probe`, `scratch`, `debug`), una llamada aparte, con una copia nueva de HEAD, mejora el diseño sin cambiar el comportamiento, con los objetivos del perfil (`refactor_hints`: funciones cortas, complejidad baja, sin duplicación, un módulo por responsabilidad). Puede tocar `paths.writable`, los unitarios incluidos, pero se descarta si algún control JUnit pasa menos casos, o algún control con puntuación deja más sin probar (líneas o ramas sin cubrir, mutantes sin matar), o deja más complejidad por encima del límite o más código repetido, que en la verificación del verde (`L0-regresión`, [ADR-0013](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0013-control-de-complejidad.md) y [ADR-0014](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0014-control-de-duplicacion.md)). Quitar código que ya estaba probado baja el porcentaje, pero no cuenta. El umbral es su objetivo: lo que no alcanza queda abierto, con el motivo que el agente dé en una línea `LICTOR: OPEN`, y la última línea del run dice lo que sigue abierto del diseño del trabajo, sin bloquear nunca un verde (o que no se midió, o que ningún control mide el código). Puede borrar ficheros con una orden de Lictor confinada a su copia. Tiene un solo intento: si falla, el verde se queda y el run sigue. Si un escenario pendiente pasa tras el refactor, queda en verde colateral. Se apaga con:

```json
{"refactor": {"enabled": false}}
```

Cuando no queda nada por implementar, el run **consolida el diseño de todo su trabajo** (enmienda de la 0.36.0): hasta dos llamadas más del agente de refactor cierran lo que el trabajo dejó abierto entre todos sus verdes (un clon que plantaron tres escenarios, un módulo que quedó muerto), con las mismas puertas que un refactor, y `report.md` dice lo que cerró y lo que queda. Se apaga, o se cambia el número de intentos, con:

```json
{"refactor": {"consolidation": {"attempts": 0}}}
```

Cambiar `refactor`, también `consolidation.attempts`, impide reanudar un run empezado con el otro valor. Los objetivos son solo del perfil: un `lictor.json` con `refactor_hints` no carga.

**Qué manda cada lado** ([ADR-0020](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0020-perfil-generico-y-nivel-de-prueba.md)). El proyecto escribe lo que el perfil no declara, y solo añade a lo que declara. Lo que el perfil declara se lee de él en cada carga, así que un `lictor.json` no puede dejarlo obsoleto.

| Clase | Campos | Regla |
| :--- | :--- | :--- |
| Se suma | `suppressions`, `banned_patterns`, `forbidden_paths`, `code_paths`; `verification.env`, `inherit`, `prepare_inherit` | Perfil + proyecto: una más solo rechaza más. Tocar una variable que el perfil fija, hereda o reserva da exit 10 |
| Exclusiva | `verification.prepare`, `acceptance.driver_hints`, `code_exclude` | El proyecto la escribe solo si el perfil no la declara (`code_exclude`, si no declara `code_paths`); si no, exit 10 |
| Solo del perfil | `oracle`, `survey`, `acceptance.needs_plugins`, `reserved`, `plugin_variable`, `plugins`, `plugins_command`, `files_dir_command`, `files`, `prepare_ask`, `prepare_home_files`, `driver_exempt_paths`, `refactor_hints` | Ningún proyecto los escribe, aunque el perfil no los declare |
| Proyecto | `paths`, `acceptance`, `agent_tools`, `hints`, `gitignore` | Si se escriben, sustituyen entero al valor del perfil |
| Proyecto | `controls` | Cambios por `id` sobre los del perfil: cambian campos, quitan (`enabled: false`) o añaden |

**Otros lenguajes: el perfil `generic`** (`alpha`). Para cualquier cadena que deje un informe JUnit (Go, Node, Python sin `uv` o sin `src/`). Nunca se detecta: `lictor init --profile generic`. No sabe cómo es tu proyecto, así que `lictor.json` escribe `paths`, `acceptance`, `code_paths` y `agent_tools`, y casi siempre `suppressions`, `banned_patterns`, `forbidden_paths` y `acceptance.driver_hints`; la skill de Lictor lo hace contigo, con las recetas de cada cadena.

**El nivel de prueba.** `lictor doctor`, el run, `lictor status` y `report.md` dicen qué vale un verde con tu perfil:

| Nivel | Perfil | Qué no comprueba |
| :--- | :--- | :--- |
| Resultado probado | `python-uv` | Que el test compare con el valor del escenario: uno que copia en el assert lo que devuelve el código pasa |
| Básico | `generic` | Que el test compare nada: uno sin aserción falla en el rojo porque la interfaz no está implementada, y pasa después con cualquier código. Lee una vez el driver sellado |

Junto al nivel salen los huecos que Lictor sabe calcular (un entorno sin hash, ninguna supresión rechazada, un control sin su plugin…). Son hechos: no cambian el código de salida.

El entorno de los comandos parte de vacío: `inherit` lista los nombres exactos que pasan y `env` fija después lo que debe valer, así que `env` gana y lo que nadie enumeró no entra. Cada comando tiene además un `HOME` vacío y nuevo, fuera del proyecto, así que tu configuración de usuario (`~/.config/ruff`, `~/.config/mypy`, `~/.config/uv`) no decide ningún control. Pytest corre sin autoload de plugins, y aun así un proyecto no declara ninguno: al construir el entorno, antes de calcular su hash, Lictor pregunta a su intérprete en modo aislado (`plugins_command`) qué plugins tiene instalados y los fija en `plugin_variable`, junto con los del perfil. La lista va a `.lictor/verify_env.json` y se compara en cada comprobación; lo que aparezca después no se carga y falla `L0-entorno`. Un plugin debe publicarse como módulo: uno con la forma `modulo:objeto` no se puede cargar por nombre y da exit 40. Como los plugins se registran por módulo, `-p no:<nombre>` en `addopts` no siempre los bloquea en la verificación: solo si el módulo se llama `<nombre>` o `pytest_<nombre>`. `files` son ficheros `.py` que acompañan al perfil y Lictor copia en el entorno antes de calcular su hash, en el directorio que imprime `files_dir_command`, que pregunta al intérprete del entorno.

**`prepare` tiene su propio entorno.** La red y las credenciales pasan por `prepare_inherit`, que los comandos no ven. También usa un `HOME` vacío: el intérprete se pregunta a `uv` (`prepare_ask`) y `~/.netrc` se le indica por `NETRC` (`prepare_home_files`). Usa `--no-cache`, porque una entrada envenenada de la caché compartida de `uv` llegaba al entorno y el hash la daba por buena. A cambio, cada construcción descarga contra los hashes de `uv.lock`, una vez por ejecución: sin red, exit 40. Un proyecto que necesite otra variable en `prepare`, como `PYENV_ROOT`, la declara en `verification.prepare_inherit`.

**Tu árbol de trabajo es tuyo.** La ejecución trabaja en su propio worktree y su propia rama, y Lictor nunca integra en la tuya: eso lo haces tú, con un merge o una pull request. Dentro del worktree, Lictor solo avanza la rama al guardar un commit verde, con un *fast-forward*. El agente recibe una copia de HEAD sin ficheros ignorados, así que no ve un `.env` ni datos locales; tampoco los verá la verificación.

**Reanudar comprueba qué pasó mientras tanto.** `lictor run` compara el hash de `lictor.json` combinado con su perfil, incluido el contenido de `files`, y el HEAD, el `seal.json` y los ficheros de control de `.git` que registró la ejecución. También rechaza reanudar con cambios sin confirmar en el worktree, sin tocarlos. En todos los casos sale con exit 10 y dice qué hacer. Un cambio solo de formato en `lictor.json` no cuenta. La única excepción al HEAD registrado es el commit vacío con el que el rojo registra verdes sin agente, si la ejecución murió justo después: se acepta solo con el rojo pendiente, sobre la cabeza registrada y con su mismo árbol, y el rojo repetido vuelve a probar cada verde.

**Un control puede depender de una ruta.** Con `when_exists`, el control solo se omite si esa ruta no existe ni en HEAD ni en el intento, y queda `omitido`, con el motivo, en `verify.finished` y en `report.md`. Si existía y el intento la elimina, el control falla. `lictor check` aplica la misma regla a lo que verifica. Así un proyecto sin `tests/unit` no bloquea al agente.

**Un control puede necesitar un servicio** (0.38.1). `services` declara órdenes que viven mientras se verifica (una API, una base de datos: `start`, `ready`, y si hace falta `stop`, `reset` y `ports`), y `needs`, en un control o en `acceptance`, dice cuáles necesita. Lictor los arranca en el clon de cada verificación, con puertos suyos que la orden recibe en `LICTOR_SERVICE_<ID>_PORT_<NOMBRE>`, los comparte entre órdenes si tienen `reset` o son `stateless`, y los para al acabar, también si Lictor muere: cada uno lo guarda un proceso que lidera su grupo y lo mata entero. Un servicio que no arranca deja sin ejecutar lo que lo necesita, con el final de su log; uno que no arranca en HEAD para el run con 10 antes de gastar nada. Sin `services`, nada cambia.

**Un servicio puede ser de fuera** (0.39.0). Con `external: true`, un servicio lo levantas tú (una instalación desplegada, el sandbox de un tercero) y Lictor no lo arranca ni lo para: comprueba con `ready` que responde antes y después de cada orden que lo necesita, y no qué ejecuta. `env` nombra las variables con las que se llega a él, que tienen que estar en `verification.inherit`. Si no responde, el run se detiene con 40 sin gastar el intento, y al relanzarlo verifica lo mismo; solo si el mismo intento lo deja sin responder dos veces, falla.

**Un control puede depender de un plugin.** Con `when_plugin`, el control se omite, con el motivo, si el entorno de verificación no carga ese plugin. La lista sale de lo que Lictor pregunta al entorno al construirlo (`plugins_command`), así que `when_plugin` solo vale en un perfil que lo declara: en otro, es un error de carga. El control `coverage` de `python-uv` lo usa: mide la cobertura de `src` en modo `measure`, sin bloquear, y solo si el proyecto tiene `pytest-cov`, que tiene que añadir una persona (`uv add --dev pytest-cov`) porque el agente no puede tocar `uv.lock`. Sin él, cada ejecución lo muestra como omitido, no como fallido.

**La cobertura lee la ejecución de `unit`** ([ADR-0008](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0008-una-ejecucion-dos-lecturas.md)). Los tests unitarios corren una vez por intento: `coverage` no ejecuta nada y puntúa el informe que deja `unit`. Es un control lector: en vez de `run`, tiene `reads` (el `id` del control que ejecuta, con `report: "junit"`, cuya ejecución lee) y `adds` (los argumentos que ese control recibe al final de su comando, con el `{out}` del lector), y no tiene `timeout_s`, `empty_exit_codes` ni `when_exists`, que son de la ejecución. Cada control decide una cosa: `unit`, si los tests pasan, y `coverage`, la puntuación, con su `mode` y su `min_score`.

- `unit` recibe los argumentos cuando `coverage` corre donde se verifica (en el run, si es `attempt`; en `lictor check`, siempre) y su plugin está instalado, elija lo que elija `--control` o `--level`: `lictor check --control unit` ejecuta el mismo `unit` que el run. `lictor check --control coverage` ejecuta también `unit`, y lo dice.
- Un test que solo falla bajo cobertura bloquea, porque rompe `unit`, y el error que recibe el agente nombra el comando con que se ejecutó.
- Un `fail_under` de `[tool.coverage.report]` no se aplica: el perfil pasa `--cov-fail-under=0`, porque si no, haría fallar `unit` sin ningún test en rojo. El umbral se escribe como `min_score` de `coverage`.
- Con `{"id": "coverage", "stage": "check"}` la cobertura se mide solo en `lictor check`: el run ejecuta `unit` tal cual, y `check` con los argumentos, así que ahí `check` no verifica exactamente lo que verificó el run. Su línea lo dice: «unit (con los argumentos de coverage, que solo corre en check)».
- Para medir otra cosa, `adds` se escribe entero, conservando lo demás: `{"id": "coverage", "adds": "--cov=lib --cov-branch --cov-fail-under=0 --cov-report=json:{out}"}`. Para darle a `coverage` un comando propio, se le escribe `run`, con todo lo que esa ejecución necesita.

**La cobertura es una puntuación.** El control `coverage` de `python-uv` lee el JSON que exporta coverage.py (`--cov-report=json:{out}`, lector `coverage`) y guarda el porcentaje de líneas y ramas juntas, el mismo que da `--cov-fail-under`. Se ve junto al resultado en `lictor check`, en `verify.finished` y en «Puntuaciones» de `report.md`, como la de mutación: «87,5 % (412 de 450 líneas, 90 de 110 ramas)». Los porcentajes se cortan a un decimal, sin redondear, para que un 89,96 no se lea como un 90 que no alcanza. Un mínimo lo decide el proyecto, cambiando el control por `id`:

```json
{"controls": [{"id": "coverage", "min_score": 80}]}
```

En `measure`, por debajo del mínimo el control sale como fallido sin bloquear; con `"mode": "block"` también bloquea. Una pasada sin tests, con código en `src`, puntúa un 0 %, que es una medida cierta. Solo cuando lo medido no tiene código no hay puntuación, y entonces un mínimo falla: lo que no se midió no llega a ninguno. Si `unit` falló (en `measure`, o con `lictor check --keep-going`), la puntuación sale marcada «(de un unit fallido)».

**El agente mide lo que se le exige.** Un control con `min_score` y `agent_run` le dice al agente, en cada intento, el mínimo y la orden con la que medirlo él mismo antes de terminar; la orden entra en las que puede ejecutar. `agent_run` es la orden tal como la ejecutaría el agente (la de `coverage` en `python-uv` saca una tabla de lo que falta por cubrir), la verificación nunca la ejecuta. Si la escribes en `lictor.json`, `agent_tools` tiene que permitirla, o no carga; la del perfil, si tus `agent_tools` no la permiten, simplemente no se le dice al agente. Un control que el run salta, porque no corre en cada intento o porque falta su plugin, no se le dice. Si cambias `adds`, cambia también `agent_run`, para que el agente mida lo mismo que la verificación.

**Las órdenes del agente salen de los controles.** No hay una lista aparte: el agente comprueba su trabajo con cada control que bloquea en cada intento, con su `agent_run` o, si no lo tiene, con su `run` sin el informe (`--junitxml {out}` y similares), y al final con la aceptación. Un control con `agent_fix` (en `python-uv`, `format`: `uv run ruff format src`) le da además la orden de arreglarlo, que el agente ejecuta tras su último cambio y antes de comprobar; solo mientras ese control bloquea, así que con `format` apagado nadie formatea. Si cambias el `run` de un control (o el `adds` de `coverage`, o el `run` de `unit` que lee) y el perfil le da un `agent_run` o un `agent_fix`, escríbelos también en `lictor.json`, o `null`: si no, no carga, porque la orden del perfil puede no comprobar o arreglar lo mismo. `agent_commands` ya no existe.

### El oráculo y el ciclo de escenarios

El driver sellado es el oráculo: lo que decide si un escenario está en verde. El perfil declara qué lo hace válido en su bloque `oracle`, que ningún `lictor.json` toca.

- **Enlace con el escenario (`link: "scenario"`).** Cada test de escenario tiene que ejecutar su escenario de Gherkin (`@scenario` de `pytest-bdd`) desde el `.feature` donde está ese escenario, no desde una copia. Un test que lleva el id en el nombre sin ejecutarlo, o que ejecuta otro, rechaza el driver, y también un driver nuevo con tests que no son de ningún escenario.
- **Rojo válido (`red_kinds`).** Un pendiente falla por una aserción o por `NotImplementedError` lanzado desde `paths.writable`, fuera del driver. Un error del propio test se rechaza. El plugin `lictor_outcome` del perfil informa la clase y el origen de cada fallo como propiedades del JUnit, por la clase de la excepción y nunca por el texto.
- **Impostores (`impostors`).** Antes de sellar un driver nuevo, Lictor repite la aceptación en clones donde cada `raise NotImplementedError` de una línea se sustituye por `return None` y por `return True`. Cada escenario nuevo tiene que fallar con alguno de los dos: si pasa con ambos, su test ignora el resultado. Cualquier fallo cuenta, así que no atrapan un test sin aserción que solo lee el resultado (`calc(...).total` falla con los dos). Si no hay ningún stub que sustituir, como en un proyecto con código, no se ejecutan, y el sello lo dice (`stub_impostors: 0`).
- **Impostor de la interfaz (`interface_impostor`, ADR-0011).** Un escenario nuevo que ya pasa con un driver nuevo se prueba antes de rechazar el driver. El plugin `lictor_impostor` del perfil envuelve las funciones y métodos de `paths.writable` y, cuando los llama el driver, altera lo que devuelven: el número + 1 y − 1, el booleano al contrario, un texto o una colección con un elemento de más o de menos (una lista, por el principio y con un elemento de su forma, para que un test de su primer elemento o del atributo de cada uno falle por su aserción), la excepción tragada o cambiada por otra. La aceptación corre una vez sin alterar nada y otra por cada modo. Si en los dos modos el test falla por una aserción suya, comprueba el resultado: el código ya cumplía el escenario, que queda en verde sin llamar al agente y sin ti (trailer `Lictor-Proof: interfaz`). Un test sin aserción, o con una débil (`assert x`, `is not None`, `isinstance`, `!= 5`), sigue pasando con el valor alterado y el driver se rechaza por ese test. Lo que no prueba es que compare con el valor **del escenario**: un test que copia en el assert lo que devuelve el código lo supera aunque ese valor esté mal. El prompt del driver pide los valores del Gherkin, nunca de ejecutar el código.

Un escenario está en verde mientras lo que exige no cambie: Lictor calcula una huella de sus pasos, tablas, docstrings, antecedentes y ejemplos (sin nombres, tags, comentarios, espacios ni idioma) en el árbol de su commit verde y la compara con la actual. Si difiere, el escenario se **reabre**: el driver se reconstruye con esa indicación y, si su test falla como un rojo válido, vuelve a implementarse. Si su test sigue pasando con el driver nuevo, el paso puede conservar el valor antiguo, y solo tú sabes si el cambio fue de redacción: Lictor no reintenta, sella el driver sin él y te lo pregunta al final del run. Un escenario nuevo que pasa con un driver nuevo se prueba con el impostor de la interfaz: si su test comprueba el resultado, se registra en verde («ya se cumplía»). Desde la 0.33.0 el driver se juzga test a test: si el impostor ve que el test no comprueba el resultado, ese test vuelve al agente con su causa, y el resto aceptado no se pierde; solo al agotar los intentos con tests por corregir se para con exit 10. La prueba tiene que venir de una aserción de un Entonces, o del error del impostor desde el Cuando: lo que devuelve un Dado no se altera. El impostor altera números, fechas, textos, colecciones y objetos de valor (dataclasses, modelos de pydantic, miembros de un `Enum`), y el Entonces tiene que leer además el valor de su escenario: uno que lo recibe y no lo usa se rechaza diciendo cuál. Si lo que la interfaz devuelve desde el Cuando no se puede alterar (un servicio, el `None` de una orden), o el test solo prueba que lee el valor del escenario (compara un fichero, la salida de una orden, lo que recibió un doble), otro intento no lo cambiaría: el driver se sella sin ese test, `seal.json` lo nombra como no probado, cada verificación lo vigila como un verde y, con todo lo demás hecho, el run se pausa con exit 11 para que lo decidas tú leyendo el test. Un pendiente que el driver sellado ya hace pasar se registra como verde colateral (trailer `Lictor-Collateral`), salvo los que el sello nombra como no probados. Si todos los intentos de un escenario fallan con un error del propio driver, la cuarentena lo dice: posible driver defectuoso, sin asegurarlo (exit 30). No lo detecta si el driver tiene una aserción imposible de cumplir o un `pytest.fail` en un paso.

### Adoptar Lictor en un proyecto existente

Con un driver nuevo, un escenario nuevo que ya pasa puede ser código que ya lo cumple o un test que no comprueba nada. Lictor lo prueba con el impostor de la interfaz y, si su test falla cuando la interfaz devuelve otro valor, lo pone en verde por su cuenta. Lo que el impostor no puede alterar (estado, subprocesos, efectos como un fichero), o un perfil sin impostor de la interfaz, lo decides tú. En un proyecto con código así basta con `lictor run`: el driver escribe los tests de todos los escenarios, los que el código ya cumple pasan, y lo que Lictor no puede probar te lo pregunta al final, con todo lo demás hecho:

```bash
lictor run --branch adopcion
# … sale con 11: «Lictor no pudo probar que los tests de PRE-001, PRE-002 comprueben el resultado»
lictor run --branch adopcion --assert PRE-001,PRE-002
```

La pausa nombra cada test y por qué Lictor no pudo probarlo; tú lees el test y afirmas en tu terminal los que comprueban el resultado, respondiendo a la pregunta, o ninguno con `--no-assert`, y quedan pendientes. Una afirmación solo se acepta respondida en un terminal: sin él la orden sale con 10 y no escribe nada, y el agente que te ayuda prepara la orden pero no la lanza. Lo afirmado entra en un commit vacío con un trailer `Scenario:` por escenario, `Lictor-Asserted-By` con tu identidad git, `Lictor-Asserted-Via: terminal`, `Lictor-Run`, y en su cuerpo el test, el commit en que pasó y lo que dijo la interfaz. Hasta que lo afirmes, cada verificación vigila esos tests como verdes: un intento que rompe uno se rechaza.

Un proyecto puede permitir que se afirme sin terminal escribiendo `"assertion": {"unattended": true}` en su `lictor.json`: solo cuenta el del commit del que salió el run (o el HEAD de `lictor register`), nunca el del árbol, y la pausa dice entonces con qué orden. Esos verdes llevan `Lictor-Asserted-Via: unattended`, y el informe y `lictor status` los cuentan aparte como **afirmados sin terminal**: nadie respondió a la pregunta, y valen lo que valga la delegación, no una prueba de Lictor. Ningún perfil puede declararlo, y un agente no debe escribirlo.

`lictor register <ID>…` hace lo mismo fuera de un run, para un escenario cuyo test ya está en HEAD: ejecuta la aceptación en el entorno de verificación (sin él sale con 40), registra sin preguntar lo que el impostor de la interfaz prueba, y te explica y pregunta en tu terminal el resto; sus commits llevan `Lictor-Run: register-<id>`. Un escenario sin test, con uno que falla, que no comprueba el resultado o que no se puede atribuir a un solo escenario no registra nada, ni los demás: para uno sin test, lanza `lictor run`. `report.md` y `lictor status` dicen cómo se afirmó cada verde (en un terminal, con qué identidad git; Lictor no sabe quién respondió), y muestran como **registrado a mano** el que no lleva ni `Lictor-Asserted-By` ni `Lictor-Run`. La marca es informativa: los trailers los puede escribir cualquiera con git. [`examples/prestamos-biblioteca/`](https://github.com/jmorenobl/lictor/tree/master/examples/prestamos-biblioteca) es un ejemplo con código previo, `Antecedentes` y `Regla`.

`Scenario Outline` no se admite: `lictor run` lo rechaza al cargar la especificación (exit 10). Cada escenario necesita exactamente un test, y un esquema genera uno por fila de sus ejemplos.

**`paths` se escribe clave a clave.** `writable` y `driver`, si los escribes, sustituyen a los del perfil; `protected` se suma al del perfil, así que basta con escribir las rutas que quieres proteger además. Lo que protege el perfil no se puede quitar: dejarlo fuera de `protected` no lo desprotege, y escribirlo en `writable` sale con exit 10. `lictor.json` está siempre protegido, con cualquier perfil: solo lo cambia una persona, y nombrarlo en `writable` o en `driver` sale con exit 10. `uv.lock` está además en `forbidden_paths`, porque lo que el bloqueo instala entra en el entorno de verificación y un plugin instalado se carga. `forbidden_paths` y `IntegritySnapshot` cubren parte del resto, pero no sustituyen a `paths.protected`.

**`paths.generated` y `generators`, para lo que escribe un generador** (las migraciones de un ORM, ADR-0024). `"paths": {"generated": ["src/*/migrations"]}` nombra las rutas, dentro de `writable` (`*` vale por una carpeta o un nombre), y `"generators": ["…"]` las órdenes que las escriben, que el agente puede ejecutar con lo que les añada detrás. Ahí solo se añaden ficheros: cambiar o borrar uno que ya estaba en HEAD lo descarta `L0-rutas`, en cualquier papel, y su código no cuenta en complejidad ni duplicación. El lint y el formato siguen leyéndolas: sus exclusiones, si hacen falta, las decides tú en la configuración de esas herramientas.

**Por qué `UV_*` está reservado.** Esas variables deciden dónde se instala el entorno, si `uv` puede sincronizarlo y de dónde baja código. Un proyecto que las fijase podría deshacer lo que el perfil garantiza, de modo que nombrar una da exit 10.

**Índice privado.** `verification.prepare` usa `--frozen`, de modo que las URL salen de `uv.lock` y solo faltan las credenciales. `UV_INDEX_<NOMBRE>_USERNAME` y `_PASSWORD` funcionan en `uv`, pero quedan fuera por lo anterior. Hay dos vías, sin ninguna contraseña en `lictor.json` ni en `uv.lock`:

- `~/.netrc`, que `prepare` recibe por `NETRC` aunque su `HOME` esté vacío.
- Un fichero netrc en otra ruta, con la variable `NETRC`.

Ambas se probaron con `uv` 0.12.18 contra un índice local con autenticación básica sobre HTTP: sin credenciales, `prepare` falla (exit 40 en Lictor) y con ellas instala. No se han probado contra un índice real ni con `keyring`. Ni la variable ni la ruta llegan a los comandos, pero el código del proyecto corre con tu usuario y puede leer `~/.netrc` si conoce la ruta: eso solo lo cierra el sandbox.

### Artefactos internos en `.lictor/` (ignorados por git)

| Ruta | Propósito |
| :--- | :--- |
| `.lictor/current_run` | Identificador de la ejecución activa para reanudación automática. |
| `.lictor/checkpoints.sqlite` | Estado transaccional del grafo LangGraph. |
| `.lictor/seal.json` | Hashes `SHA-256` de `features/*.feature` y de los archivos del *driver*. |
| `.lictor/journal.jsonl` | Bitácora inmutable de eventos en formato CloudEvents 1.0. |
| `.lictor/report.md` | Informe ejecutivo en Markdown generado al finalizar o mediante `lictor report`. Cada ejecución lo sobrescribe y deja una copia en `.lictor/runs/<run_id>/report.md`. |
| `.lictor/verify-env/` | Entorno de verificación, construido una vez por ejecución fuera del clon. |
| `.lictor/verify_env.json` | Hash esperado de ese entorno y plugins que tiene instalados. |
| `.lictor/runs/<run_id>/<escenario o driver>/` | Evidencia por intento: crudo del agente, su stderr y el prompt que recibió (`NNN-implement.json`, `NNN-implement.stderr.log`, `NNN-implement.prompt.md`; los del refactor, `NNN-refactor.*`, junto al intento que dio el verde) y un directorio por verificación (`NNN-verify/`, `NNN-red/`, `NNN-refactor-verify/`) con informes, salida de cada control y el error completo (`error.txt`). Ningún reintento pisa a otro: los nombres repetidos llevan `-rN`. Al empezar una ejecución nueva se conservan las `retention.keep_runs` más recientes (10 por defecto, contando la nueva) y nunca la de `current_run`; la bitácora registra lo retirado (`runs.pruned`) y el informe lo distingue de la evidencia alterada. |
| `.lictor/check/` | Lo que deja el último `lictor check`: informes y salida de cada control, el log del entorno y su bitácora. Cada `check` sustituye al anterior. |
| `.lictor/doctor/` | El log y la bitácora del entorno desechable del último `lictor doctor`. |

</details>

---

## 🏗️ Arquitectura del Proyecto

Lictor sigue una **Arquitectura Hexagonal (Puertos y Adaptadores)** estricta. Todas las dependencias apuntan hacia el interior y se verifican mediante [`.importlinter`](https://github.com/jmorenobl/lictor/blob/master/.importlinter):

```mermaid
flowchart TB
    classDef outer fill:#1E293B,stroke:#38BDF8,stroke-width:2px,color:#F8FAFC
    classDef orch fill:#1E1B4B,stroke:#818CF8,stroke-width:2px,color:#E0E7FF
    classDef app fill:#064E3B,stroke:#10B981,stroke-width:2px,color:#ECFDF5
    classDef dom fill:#451A03,stroke:#F59E0B,stroke-width:2px,color:#FEF3C7
    classDef adapt fill:#0F172A,stroke:#64748B,stroke-width:1.5px,stroke-dasharray: 4 4,color:#CBD5E1

    CLI["🖥️ CLI & Bootstrap<br/>(lictor.cli | lictor.bootstrap)"]:::outer
    ORCH["🔄 Orquestación<br/>(lictor.orchestration — LangGraph)"]:::orch
    APP["⚙️ Aplicación: Casos de Uso y Puertos<br/>(lictor.application)"]:::app
    DOM["💎 Dominio Puro: Modelos, Reglas y Enrutado<br/>(lictor.domain — Cero dependencias externas)"]:::dom
    ADAPT["🔌 Adaptadores Independientes<br/>(agents · vcs · runner · readers · spec · store · config)"]:::adapt

    CLI --> ORCH
    CLI --> ADAPT
    ORCH --> APP
    ADAPT -.->|Implementan Protocolos| APP
    APP --> DOM
```

### Estructura de Directorios

```text
├── pyproject.toml              # Configuración de paquete, ruff, mypy, pytest y mutmut
├── lictor.json                 # Puertas de calidad L1–L5 aplicadas al propio Lictor
├── .importlinter               # Contratos de arquitectura hexagonal
├── schema/
│   └── lictor.schema.json      # JSON Schema formal de lictor.json
├── docs/
│   ├── assets/banner.svg       # Banner vectorial del repositorio
│   └── adr/                    # Architecture Decision Records (ADR-0001 a ADR-0006)
├── CHANGELOG.md                # Registro de cambios
├── examples/
│   ├── demo-iva/               # Proyecto de demostración con escenarios Gherkin
│   ├── prestamos-biblioteca/   # Adoptar Lictor en un proyecto con código y escenarios que ya pasan
│   └── puntos-de-entrada/      # Un verde promete la interfaz que nombra su escenario
├── src/lictor/
│   ├── domain/                 # Dominio puro: model.py, rules.py, routing.py, errors.py
│   ├── application/
│   │   ├── ports.py            # Puertos (Protocolos: Executor, Vcs, CommandRunner, EventLog...)
│   │   ├── seal.py             # Sellado y verificación criptográfica SHA-256
│   │   └── usecases/           # Casos de uso (prepare_driver, check_red, verify_attempt...)
│   ├── adapters/
│   │   ├── agents/             # Ejecutores de agente (ClaudeCLI, FakeExecutor)
│   │   ├── vcs/                # Control de versiones (GitCli)
│   │   ├── runner/             # Ejecución de subprocesos (SubprocessRunner, FakeRunner)
│   │   ├── readers/            # Lectores de informes: JUnit (defusedxml), cobertura y mutación, solo hechos
│   │   ├── spec/               # Parser oficial de Gherkin (GherkinSource)
│   │   ├── store/              # Bitácora CloudEvents JSONL y reloj del sistema
│   │   └── config/             # Modelos Pydantic, cargador y perfiles (python-uv@0.6)
│   ├── orchestration/          # Grafo de estados LangGraph y SqliteSaver
│   ├── prompts/                # Plantillas de prompts del sistema (driver.md, implement.md)
│   ├── bootstrap.py            # Raíz de composición e inyección de dependencias
│   └── cli.py                  # Punto de entrada CLI con Typer
└── tests/
    ├── unit/                   # Pruebas unitarias aisladas en milisegundos
    └── integration/            # Pruebas de integración extremo a extremo y arquitectura
```

### Registros de Decisiones de Arquitectura (ADRs)

- 📌 **[ADR-0001](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0001-estado-en-dot-lictor.md):** El estado vive en `.lictor/`, dentro del repositorio e ignorado por git.
- 📌 **[ADR-0002](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0002-arquitectura-hexagonal.md):** Arquitectura Hexagonal (Puertos y Adaptadores).
- 📌 **[ADR-0003](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0003-langgraph-adaptador-orquestacion.md):** LangGraph como adaptador de orquestación, no núcleo del sistema.
- 📌 **[ADR-0004](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0004-oraculo-y-ciclo-de-escenarios.md):** El oráculo se valida antes de sellarse y un verde vale para la especificación de su commit.
- 📝 **[ADR-0005](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0005-worktree-y-rama-propios.md):** Cada ejecución trabaja en su propio worktree y en su propia rama.
- 📌 **[ADR-0006](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0006-precondiciones-check-y-registro-manual.md):** Precondiciones comunes, un `lictor check` que significa lo mismo que `run` y el registro manual de escenarios.
- 📌 **[ADR-0007](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0007-momento-de-cada-control.md):** Cada control declara su momento: en cada intento o solo en `lictor check`.
- 📌 **[ADR-0010](https://github.com/jmorenobl/lictor/blob/master/docs/adr/ADR-0010-refactor-tras-cada-escenario.md):** Un paso de refactor tras cada escenario implementado, verificado como un intento.

Los cambios de cada versión están en [`CHANGELOG.md`](https://github.com/jmorenobl/lictor/blob/master/CHANGELOG.md).

---

## 🧪 Desarrollo y Verificación

Lictor se verifica a sí mismo con su propio perfil de puertas `L1`–`L5` definido en [`lictor.json`](https://github.com/jmorenobl/lictor/blob/master/lictor.json):

```bash
# Al cerrar un cambio (unos 2,5 min): los controles rápidos, la cobertura sin los casos repro y
# los 8 casos de humo. El verde lo da el CI
uv run lictor check --level L1,L2,L4
uv run pytest tests -n auto -q -m smoke

# Todos los controles y la aceptación (los casos repro), en un clon limpio y en el entorno de
# verificación, sin parar en el primer fallo; cada test corre una vez, y tarda lo que la suite entera
uv run lictor check --keep-going

# Lo que ejecuta la autoverificación del CI, en dos jobs a la vez: todo salvo la aceptación, que el
# CI reparte en partes, y aparte la mutación (L5)
uv run lictor check --keep-going --level L1,L2,L4
uv run lictor check --keep-going --level L5

# O filtrar por niveles o por control
uv run lictor check --level L1,L2
uv run lictor check --control types --control unit
```

<details>
<summary>🔬 <strong>Ver comandos individuales de cada puerta de calidad (L1 a L5)</strong></summary>

```bash
# L1: Estilo, formato y tipado estricto
uv run ruff check .
uv run ruff format --check .
uv run mypy --strict src scripts

# L2: Pruebas unitarias rápidas
uv run pytest tests/unit -q

# L3: La aceptación de Lictor, los casos de reproducción de la auditoría: uno por mecanismo; la
# nocturna corre todos (sin el filtro de exhaustive)
uv run pytest tests/integration -n auto -q -m "repro and not exhaustive"

# L4: Contratos de arquitectura y cobertura de ramas (>= 90% global, >= 95% dominio)
uv run python scripts/check_architecture.py
uv run pytest tests -n auto -m "not repro and not exhaustive" --cov=lictor --cov-branch --cov-fail-under=90 -q
uv run coverage report --include="*/lictor/domain/*" --fail-under=95

# L4: Auditoría de dependencias y detección de secretos
uv run python scripts/audit_dependencies.py
gitleaks detect --no-banner

# L5: Pruebas de mutación sobre el dominio y los módulos pequeños de la aplicación
uv run python scripts/mutation_score.py mutants/score.json

```

</details>

---

## Licencia

Copyright © 2026 Jorge MB. Licensed under the EUPL: Lictor se distribuye bajo la [Licencia Pública de la Unión Europea v1.2](https://github.com/jmorenobl/lictor/blob/master/LICENSE) (EUPL-1.2). El texto oficial en español y en las demás lenguas de la UE está en [interoperable-europe.ec.europa.eu](https://interoperable-europe.ec.europa.eu/collection/eupl/eupl-text-eupl-12).
