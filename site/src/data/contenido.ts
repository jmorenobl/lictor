/**
 * El contenido de la landing, separado del marcado. Los textos admiten el marcado mínimo de
 * `rich()`: `código` y **negrita**. Los bloques de código son cadenas literales: se muestran tal
 * cual, con sus saltos de línea y su sangría.
 */

import { version } from '../site';

export const repoUrl = 'https://github.com/jmorenobl/lictor';
export const pypiUrl = 'https://pypi.org/p/lictor';
export const installCommand = 'uv tool install lictor';

export interface NavLink {
  href: string;
  label: string;
}

/** Los enlaces de la cabecera, uno por sección. */
export const navegacion: NavLink[] = [
  { href: '#recorrido', label: 'Cómo funciona' },
  { href: '#puertas', label: 'Puertas' },
  { href: '#resultado', label: 'Resultado' },
  { href: '#limites', label: 'Límites' },
  { href: '#empezar', label: 'Empezar' },
];

export interface Atajo {
  /** Lo que hace un agente sin vigilancia. */
  atajo: string;
  /** El control que lo corta: nombre y explicación. */
  control: string;
  detalle: string;
  /** El identificador del control, como aparece en Lictor. */
  etiqueta: string;
}

export const atajos: Atajo[] = [
  {
    atajo: 'Edita los tests hasta que pasan, en vez de arreglar el código.',
    control: 'Sello SHA-256.',
    detalle:
      'Las features y el driver de aceptación quedan sellados en `.lictor/seal.json`. Cualquier alteración aborta o revierte el intento.',
    etiqueta: 'L0-sello',
  },
  {
    atajo: 'Escribe tests que ya pasaban y no prueban la funcionalidad nueva.',
    control: 'Regla del rojo.',
    detalle:
      'Antes de implementar un escenario pendiente, su test de aceptación está obligado a fallar.',
    etiqueta: 'red_check',
  },
  {
    atajo: 'Silencia los errores con `# noqa`, `# type: ignore` o `# pragma: no cover`.',
    control: 'Escáner de supresiones.',
    detalle:
      'Revisa cada línea que añade el intento y lo rechaza si encuentra una directiva prohibida.',
    etiqueta: 'L0-supresiones',
  },
  {
    atajo: 'Toca archivos que no debía: `pyproject.toml`, la configuración o el estado interno.',
    control: 'Fronteras de rutas.',
    detalle:
      'Solo puede escribir en `paths.writable`. Lo demás falla el intento, y `.lictor/` se protege con instantáneas en memoria.',
    etiqueta: 'L0-rutas',
  },
  {
    atajo: 'Deja el verde en ficheros que nadie versiona.',
    control: 'Commit candidato en clon limpio.',
    detalle:
      'Los controles y la aceptación corren sobre lo que se va a commitear, en un entorno comprobado por hash.',
    etiqueta: 'clon limpio',
  },
  {
    atajo: 'Rompe escenarios anteriores al arreglar el actual.',
    control: 'No regresión.',
    detalle: 'Tiene que pasar el escenario actual y todos los que ya estaban en verde.',
    etiqueta: 'L3',
  },
  {
    atajo: 'Se queda a medias cuando se agota la cuota.',
    control: 'Checkpoints y pausa limpia.',
    detalle: 'El estado del grafo se guarda en SQLite y `lictor run` reanuda donde quedó.',
    etiqueta: 'exit 50',
  },
];

export type Figura = 'gherkin' | 'driver' | 'rojo' | 'celda' | 'clon' | 'commit';

export interface Parada {
  titulo: string;
  texto: string;
  figura: Figura;
}

/** Las estaciones de «Cómo funciona», en orden. */
export const recorrido: Parada[] = [
  {
    titulo: 'Escribes los escenarios',
    texto:
      'Cada escenario de `features/` lleva un identificador único, como `@IVA-001`. Ese tag permite seguir su rastro hasta el test y el commit.',
    figura: 'gherkin',
  },
  {
    titulo: 'Un agente escribe el driver',
    texto:
      'El driver es la batería de tests de aceptación que hará de oráculo. Lictor lo valida antes de aceptarlo: cada test tiene que ejecutar su escenario desde el `.feature` donde está, no desde una copia.',
    figura: 'driver',
  },
  {
    titulo: 'El rojo se comprueba y se sella',
    texto:
      'Antes de implementar nada, cada test pendiente está obligado a fallar, y por una razón válida: una aserción o un `NotImplementedError`. Después, features y driver quedan sellados con SHA-256. Si alguno cambia, el intento se aborta o se revierte.',
    figura: 'rojo',
  },
  {
    titulo: 'El agente implementa en su celda',
    texto:
      'Trabaja escenario a escenario sobre una copia sin `.git` ni `.lictor/`. No hace commits ni se juzga a sí mismo: entrega un cambio.',
    figura: 'celda',
  },
  {
    titulo: 'El intento cruza las puertas',
    texto:
      'Los controles y la aceptación corren sobre un commit candidato, en un clon limpio. La tubería corta en el primer fallo bloqueante y devuelve el error condensado al siguiente intento.',
    figura: 'clon',
  },
  {
    titulo: 'Lictor hace el commit',
    texto:
      'Si todo pasa, la rama avanza a ese SHA exacto: un commit atómico por escenario. Después, una llamada aparte puede mejorar el diseño sin cambiar el comportamiento. Se verifica igual y entra como commit propio, o se descarta y el verde se queda.',
    figura: 'commit',
  },
];

export interface Rama {
  titulo: string;
  texto: string;
}

/** Lo que pasa cuando un escenario se sale de la línea. */
export const ramas: Rama[] = [
  {
    titulo: 'Si un escenario no sale',
    texto:
      'Cuando agota sus intentos, o el agente declara que la especificación es contradictoria con `LICTOR: SPEC_CONFLICT`, el escenario queda en cuarentena con su motivo y la línea sigue con el resto.',
  },
  {
    titulo: 'Si se agota la cuota',
    texto:
      'La ejecución se pausa en un checkpoint y sale con `exit 50`. Al volver a lanzar `lictor run` continúa donde quedó.',
  },
];

export interface Puerta {
  codigo: string;
  nombre: string;
  pregunta: string;
  como: string;
}

/** Las seis puertas, de la más barata a la más cara. */
export const puertas: Puerta[] = [
  {
    codigo: 'L0',
    nombre: 'Integridad',
    pregunta: '¿Ha tocado algo prohibido o ha hecho trampa?',
    como: 'Sello, rutas, supresiones, estado de `.lictor/` y hash del entorno.',
  },
  {
    codigo: 'L1',
    nombre: 'Análisis estático',
    pregunta: '¿Pasa el linter, el formato y los tipos?',
    como: '`ruff check`, `ruff format --check` y `mypy --strict`.',
  },
  {
    codigo: 'L2',
    nombre: 'Unitarias',
    pregunta: '¿Pasan sus propios tests?',
    como: '`pytest tests/unit`, leído del informe JUnit.',
  },
  {
    codigo: 'L3',
    nombre: 'Aceptación',
    pregunta: '¿Cumple el escenario sin romper los que ya estaban en verde?',
    como: 'Cada test se enlaza con el escenario Gherkin que ejecutó.',
  },
  {
    codigo: 'L4',
    nombre: 'Estructura',
    pregunta: '¿Respeta la arquitectura, la cobertura y la seguridad?',
    como: 'Contratos de capas, cobertura de ramas, vulnerabilidades y secretos.',
  },
  {
    codigo: 'L5',
    nombre: 'Mutación',
    pregunta: 'Si se rompe el código a propósito, ¿lo detectan los tests?',
    como: '`mutmut`. Bloquea con un mínimo o solo mide.',
  },
];

export interface Ganancia {
  titulo: string;
  texto: string;
}

/** Lo que sale de la línea. */
export const ganancias: Ganancia[] = [
  {
    titulo: 'Tu árbol de trabajo es tuyo',
    texto:
      'Cada ejecución trabaja en su propio worktree y en su rama `lictor/<nombre>`. Puedes seguir haciendo commits mientras corre.',
  },
  {
    titulo: 'Un commit por escenario',
    texto:
      'Atómico y con el rastro hasta su escenario. El refactor entra aparte, como `refactor(<ID>)`, o no entra.',
  },
  {
    titulo: 'Cuarentena en vez de bloqueo',
    texto: 'El escenario que no se puede verificar se aparta con su motivo. El resto continúa.',
  },
  {
    titulo: 'Todo deja rastro',
    texto:
      'Cada paso se anota en `.lictor/journal.jsonl`, en formato CloudEvents 1.0. La evidencia de cada intento queda en `.lictor/runs/`.',
  },
  {
    titulo: 'Hecho para CI',
    texto:
      'Los códigos de salida son estables y cada uno explica su motivo en stderr, en la bitácora y en el informe.',
  },
];

export interface FilaInforme {
  id: string;
  estado: 'sellado' | 'verde';
  refactor: string;
  intentos: number;
  coste: string;
  commit: string;
}

/** Las filas de escenarios de `.lictor/report.md` del ejemplo del IVA. */
export const informe: FilaInforme[] = [
  {
    id: 'driver',
    estado: 'sellado',
    refactor: '-',
    intentos: 1,
    coste: '0,0710 $',
    commit: '3f9c2a7b1d04',
  },
  {
    id: 'IVA-001',
    estado: 'verde',
    refactor: 'sin cambios',
    intentos: 1,
    coste: '0,0257 $',
    commit: 'a1b2c3d4e5f6',
  },
  {
    id: 'IVA-002',
    estado: 'verde',
    refactor: 'aplicado',
    intentos: 1,
    coste: '0,0212 $',
    commit: '0e4f5a6b7c8d',
  },
  {
    id: 'IVA-003',
    estado: 'verde',
    refactor: 'sin cambios',
    intentos: 1,
    coste: '0,0227 $',
    commit: '9a7b8c6d5e4f',
  },
];

export interface CodigoSalida {
  codigo: number;
  constante: string;
  significado: string;
}

export const codigosSalida: CodigoSalida[] = [
  { codigo: 0, constante: 'OK', significado: 'Todos los escenarios pasaron en verde.' },
  {
    codigo: 10,
    constante: 'PRECONDITION',
    significado:
      'Hay que cambiar algo del proyecto: árbol git sucio, configuración inválida o sello alterado.',
  },
  {
    codigo: 11,
    constante: 'SPEC_CONFLICT',
    significado:
      'El agente declaró una contradicción o un hueco de la especificación que decide una persona.',
  },
  {
    codigo: 30,
    constante: 'QUARANTINED',
    significado:
      'Algún escenario sigue en cuarentena: agotó sus intentos o terminó dos sin cambios.',
  },
  {
    codigo: 40,
    constante: 'ENVIRONMENT_UNAVAILABLE',
    significado: 'El entorno no permite ejecutar. No gasta intentos.',
  },
  {
    codigo: 50,
    constante: 'RATE_LIMITED',
    significado: 'Pausada por cuota. Se reanuda con `lictor run`.',
  },
];

/** Lo que el verde garantiza hoy y lo que todavía no. */
export const limites = {
  hoy: [
    'Ese commit exacto pasó los controles y la aceptación en un clon limpio, con un entorno comprobado por hash y sin tu configuración de usuario.',
    'El agente trabaja en una copia sin `.git` ni `.lictor/`. Las escrituras fuera de sitio se detectan y se deshacen mientras Lictor está vivo.',
    'El código de `src/` no entra en el arranque de Python, y las variables heredadas que cargan código se limpian.',
  ],
  todavia: [
    'El verde no resiste a un agente adversario. El agente corre con tus permisos y, por ruta absoluta, sigue alcanzando `.git`, `.lictor/` y `~/.netrc`.',
    'El código del proyecto se importa en el mismo proceso que el runner de tests, así que puede alterar el runner o forjar el informe de aceptación.',
    '`forbidden_paths` y `banned_patterns` son heurísticas: encarecen la trampa, no la impiden.',
    'El sandbox que cierra estos huecos está previsto para el incremento 4.',
  ],
};

/** Los pasos de «Pon la línea en marcha». */
export const pasos: string[] = [
  '**Instala Lictor como herramienta,** fuera del proyecto en el que lo uses.',
  '**Inicialízalo en tu proyecto,** con su repositorio git: un proyecto uv, o cualquier otro con `lictor init --profile generic`. `lictor init` detecta el perfil, crea `lictor.json` e instala una skill para Claude Code que te ayuda a redactar los escenarios.',
  '**Escribe los escenarios, haz commit y diagnostica.** `lictor doctor` comprueba lo mismo que una ejecución antes de llamar al agente.',
  '**Lanza la línea.** Trabaja en un worktree y una rama propios, y `lictor status` te dice por dónde va.',
  '**Revisa e integra.** El resultado es la rama `lictor/iva`. La integras tú, con un merge o una pull request.',
];

/** La placa de características del pie. */
export const placa: [string, string][] = [
  ['Tipo', 'Factoría agéntica de software'],
  ['Versión', `${version}, experimental`],
  ['Licencia', 'EUPL-1.2'],
  ['Plataforma', 'Linux y macOS'],
  ['Requiere', 'Python 3.12 o superior, uv y git'],
  ['Agente por defecto', 'Claude Code CLI'],
  ['Autor', 'Jorge MB, 2026'],
];

export const enlacesPie: NavLink[] = [
  { href: repoUrl, label: 'Repositorio en GitHub' },
  { href: pypiUrl, label: 'Paquete en PyPI' },
  { href: `${repoUrl}/tree/master/examples/demo-iva`, label: 'Ejemplo del IVA' },
  { href: `${repoUrl}/blob/master/CHANGELOG.md`, label: 'Registro de cambios' },
];

/** Los bloques de código, literales: se muestran tal cual. */
export const codigo = {
  gherkin: [
    '# language: es',
    'Característica: IVA de una factura',
    '',
    '  @IVA-001',
    '  Escenario: IVA general',
    '    Dado una factura con importe 100',
    '    Cuando calculo el IVA general',
    '    Entonces el total es 121',
  ].join('\n'),
  commit: [
    'feat(IVA-001): implementar escenario',
    '',
    'Scenario: IVA-001',
    'Lictor-Run: 20261110-101500-3f9c',
    'Lictor-Attempts: 1',
  ].join('\n'),
  terminal: [
    'Entorno de verificación listo.',
    'Escenarios: 3 (0 en verde, 3 pendientes).',
    'driver: escribiendo el driver, intento 1 de 2…',
    'driver: sellado (1 llamada, 0,07 $).',
    'IVA-001: implementando, intento 1 de 3…',
    'IVA-001: verde, intento 1, 28 s, 0,03 $.',
    'IVA-001: refactorizando sin cambiar el comportamiento…',
    'IVA-001: refactor sin cambios, nada que mejorar, 12 s, 0,01 $.',
    'IVA-002: implementando, intento 1 de 3…',
    'IVA-002: verde, intento 1, 27 s, 0,02 $.',
    'IVA-002: refactorizando sin cambiar el comportamiento…',
    'IVA-002: refactor aplicado, 25 s, 0,02 $.',
    'IVA-003: implementando, intento 1 de 3…',
    'IVA-003: verde, intento 1, 31 s, 0,02 $.',
    'IVA-003: refactorizando sin cambiar el comportamiento…',
    'IVA-003: refactor sin cambios, nada que mejorar, 10 s, 0,01 $.',
    'Total: 7 llamadas, 0,18 $; 3 en verde, 0 en cuarentena, 0 pendientes.',
  ].join('\n'),
  puestaEnMarcha: [
    'uv tool install lictor',
    '',
    'cd tu-proyecto',
    'lictor init',
    '# escribe los escenarios en features/ y haz commit',
    'lictor doctor',
    '',
    'lictor run --branch iva',
    'lictor status',
    '',
    'git merge lictor/iva',
    'lictor retire iva --delete-branch',
  ].join('\n'),
};
