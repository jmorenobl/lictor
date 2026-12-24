Para cualquier lenguaje que deje un informe JUnit: perfil `alpha`, nunca se detecta, `lictor init --profile generic`.

- **Este perfil no observa los puntos de entrada.** `entry_points` se puede declarar y llega a quien
  escribe los tests, pero Lictor no comprueba que entren por ahí: `lictor doctor` lo avisa. No le
  digas a la persona que un verde lo promete. `enters` se escribe igual (`paquete:Función`) y solo lo
  lee quien escribe los tests: «Lo que Lictor exige», en la parte `entradas`, no se aplica aquí.
- **La base sí se demuestra**: `lictor doctor` la corre sin cada servicio y tiene que fallar.
- **La persona escribe lo que el perfil no sabe**, con tu ayuda: `paths`, `acceptance`, `code_paths` y
  `agent_tools`. Las recetas probadas de Go, Node y Python sin gestor, con su entorno, sus
  supresiones y la medida de complejidad, están al final de la skill `lictor`: cárgala al llegar al
  paso 8 y parte de ellas. No improvises `acceptance`, `driver_hints` ni `banned_patterns`: son la
  defensa del proyecto.
- El nivel de prueba es «resultado leído», más bajo que el de un perfil propio: dilo antes del
  primer run.

<!-- lictor: detalle -->

**Crear el proyecto (paso 4).** Con la orden del ecosistema (`go mod init`, `npm init`) y las
dependencias con la suya. En Node, `npm ci --ignore-scripts`. El manifiesto y el lockfile van en
`paths.protected` y en `forbidden_paths`.

**La base (paso 6)**, en Go. Lo que ya lleve tu `lictor.json` en esas listas se queda:

```json
{
  "paths": {
    "writable": ["pedidos/"],
    "driver": ["acceptance/"],
    "protected": ["features/", "acceptance/", "base/", "scripts/", "go.mod", "go.sum"]
  },
  "services": [
    {
      "id": "buzon",
      "start": "scripts/buzon {port.http}",
      "ready": "scripts/buzon-responde {port.http}",
      "stateless": true,
      "ports": ["http"]
    }
  ],
  "acceptance": {
    "run": "gotestsum --junitfile {out} -- ./acceptance/...",
    "failure_exit_codes": [1],
    "needs": ["buzon"]
  },
  "controls": [
    {
      "id": "base",
      "level": "L2",
      "run": "gotestsum --junitfile {out} -- -count=1 ./base/...",
      "report": "junit",
      "mode": "block",
      "stage": "run",
      "needs": ["buzon"]
    }
  ],
  "base": {"control": "base", "paths": ["base/"]}
}
```

El test lee `LICTOR_SERVICE_BUZON_PORT_HTTP` y falla si no está; nunca se salta. `-count=1` evita que
Go dé por bueno un resultado guardado.

**Las nueve capacidades (paso 8).** El perfil no trae ninguna: cada una es un control que se añade, o
«no cubierta». Sin una medida del código, tras cada verde no hay refactor.
