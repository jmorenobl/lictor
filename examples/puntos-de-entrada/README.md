# Puntos de entrada

Ejemplo de Lictor para que **un verde prometa la interfaz que nombra su escenario**.

El proyecto es una lista de la compra que se usa de dos maneras: con la orden `compra` y por HTTP.
Sus escenarios lo dicen con esas palabras:

```gherkin
Cuando ejecuto la orden compra "anotar pan 2"
Entonces la orden compra responde "Anotado: pan (2)"
```

Un test puede cumplir ese texto sin ejecutar la orden: le basta con llamar a la función que anota.
Saldría verde y la orden podría no existir. Para que eso no pase, `lictor.json` dice por dónde se
entra en el proyecto:

| Punto | Se entra llamando a | Lo nombra un paso que dice |
|:--|:--|:--|
| `cli` | `compra.cli:main`, una función del proyecto | «la orden compra» |
| `web` | `miniweb:Cliente.get`, el cliente de pruebas de una biblioteca | «GET /» |

Se declara la llamada que hacen los tests. Por eso el punto `web` es de la biblioteca:
`vendor/miniweb/` hace aquí el papel de un framework web instalado, que el agente no escribe.

## Qué hay ya y qué falta

La orden y la web existen, pero solo contestan a `compra version` y a `GET /salud`. Eso lo
comprueba `tests/base/`, la **base de pruebas**: tests tuyos, que el agente no puede cambiar, y que
pasan por los dos puntos. Así Lictor sabe, antes de gastar nada, que los has declarado bien. Los dos
escenarios de `features/lista.feature` están por hacer.

El agente no puede cambiar `tests/base/` ni `vendor/miniweb/`, y con `blind_spots.accepted` dices en
`lictor.json` que lo aceptas; sin eso, `lictor doctor` te avisaría.

## Pruébalo

Copia el ejemplo a un repositorio nuevo:

```bash
git init && git add -A && git commit -m "chore: proyecto inicial"
lictor doctor   # qué escenario nombra cada punto, y que la base entra por los dos
lictor run      # llama al agente
```

Si el agente escribe un test que llama a la función en lugar de a la orden, Lictor lo rechaza y le
dice qué paso es y a qué tiene que llamar.

Al acabar, «Por dónde entra cada escenario», en `.lictor/report.md`, tiene una fila por paso:

| Escenario | Paso | Nombra | Resultado | Entró por | Observado |
|---|---|---|---|---|---|
| COM-002 | Cuando, línea 16 | `cli` | entra | `cli` | en el rojo |
| COM-002 | Entonces, línea 17 | `cli` | entró antes, en la línea 16 | - | en el rojo |
| COM-002 | Cuando, línea 18 | `web` | entra | `web` | al final |
| COM-002 | Entonces, línea 19 | `web` | entró antes, en la línea 18 | - | al final |

- **entró antes**: un Entonces no tiene que volver a llamar; vale que lea lo que obtuvo un paso
  anterior que entró.
- **en el rojo** y **al final**: Lictor mira los tests antes de que exista el código, y entonces el
  de `COM-002` se para en su primer Entonces. Lo que viene después, `GET /lista`, lo mira al acabar
  el run, con el código ya escrito.

`tests/integration/test_example_entry_points.py`, en el repositorio de Lictor, recorre este ejemplo
entero con un agente de mentira.
