# Reglas de estructura como tests

Ejemplo de Lictor para **convertir una regla de estructura en un test de la persona**: lo que la
skill de Lictor enseña en «Una regla de estructura, como test». Los cuatro módulos de
`tests/architecture/` son, byte a byte, los bloques de la parte `python-uv` de la skill.

La primera tanda (`features/pipeline.feature`, `PIP-001` a `PIP-003`) ya está implementada en
`src/pipeline/`, y su código lee un grupo como un alias de su primer paso. La segunda
(`features/groups.feature`) trae grupos que se repiten, y con ellos dos reglas que el código de hoy
no cumple: un grupo es un nodo `Group` del modelo, y su condición y la de un check son el mismo
registro inmutable.

| Módulo | Regla | Cómo la comprueba | Espera a |
|:--|:--|:--|:--|
| `test_shape_by_result.py` | Un grupo no es un alias de su primer paso | Llama al parser y mira el resultado | `GRP-001` |
| `test_shape_by_introspection.py` | Group y Check comparten su condición, inmutable | Los tipos del modelo, sin saber cómo se llama la condición | `GRP-001` |
| `test_layers.py` + `importlinter.ini` | Solo `pipeline.adapters` lanza procesos | Un contrato de import-linter dentro de pytest | Nada: ya se cumple |
| `test_place_and_names.py` | Las excepciones viven en `errors.py` y acaban en `Error` | `ast` sobre el código | Nada: ya se cumple |

Las dos primeras reglas esperan a `GRP-001`, el primer escenario pendiente de la tanda que trae la
pieza: hasta su turno saltan con `lictor: espera a GRP-001`, y en su turno el implementador no
termina hasta que pasan. Las otras dos valen desde ya, en cada intento.

```bash
LICTOR_DUE="" uv run pytest tests/architecture -q        # 2 pasan, 2 esperan
uv run pytest tests/architecture -q                      # como la CI: las dos que esperan fallan
```

`tests/integration/test_example_structure_rules.py`, en el repositorio de Lictor, comprueba que
cada regla falla una vez sobre el código que la rompe y pasa sobre el que la cumple.
