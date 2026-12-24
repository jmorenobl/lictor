# Puntos de entrada y cómo los nombran los escenarios

Un punto de entrada dice por qué llamada entra un test en el proyecto. Si un paso Cuando lo nombra,
Lictor rechaza el test que llama al código de debajo sin pasar por él: el verde promete la interfaz
que dice el escenario. Un Entonces que lo nombra entra él, o lee lo que devolvió un paso anterior que
entró. Lictor no comprueba qué orden ni qué ruta se usó: eso lo lee una persona.

```json
{
  "entry_points": [
    {
      "id": "cli",
      "form": "cli",
      "enters": "pedidos.cli:main",
      "named_by": ["con la CLI", "la CLI responde"],
      "how": "Llama a main(argv) en el proceso; comprueba la salida y el código que devuelve."
    },
    {
      "id": "instalacion",
      "form": "http",
      "needs": ["entorno"],
      "named_by": ["en la instalación"],
      "how": "Por HTTP contra la dirección de PEDIDOS_URL."
    }
  ],
  "services": [
    {
      "id": "entorno",
      "external": true,
      "ready": "scripts/responde",
      "env": ["PEDIDOS_URL"]
    }
  ],
  "verification": {"inherit": ["PEDIDOS_URL"]}
}
```

## Declararlo (paso 2)

- `form` es `cli`, `http`, `worker`, `ui` o `mcp`. Describe el punto; no cambia qué se comprueba.
- **`enters` o `needs`, uno de los dos.**
  - `enters`, si el test lo ejecuta en su propio proceso. Es la llamada que hacen los tests, como
    `módulo:nombre` o `módulo:Clase.metodo`: una función del proyecto o el método de una biblioteca
    de pruebas. No vale un objeto que se llama; se declara el método de su clase, en la clase que lo
    escribe, o una función `main`.
  - `needs`, si corre fuera del proceso: los ids de los servicios que lo llevan. Ahí Lictor no ve por
    dónde entra el test y no lo juzga.
- **Prefiere `enters`.** Es donde un verde prueba más. Si dudas entre probar la CLI en el proceso o
  lanzando el ejecutable, en el proceso.
- Un punto que solo llevan servicios que Lictor no arranca (`external`) nunca da un verde nuevo: lo
  que ya cumple allí lo afirma una persona. Díselo antes de declararlo. Para tener verdes nuevos, el
  servicio necesita un `start` que despliegue el código del clon.
- `how` son 1000 caracteres como mucho y lo lee quien escribe los tests: qué se llama, con qué
  fixture y qué se comprueba.

## Nombrarlo (paso 3)

`named_by` son los trozos de texto con los que un paso lo nombra. Se buscan tal cual, con sus
mayúsculas y acentos, en el texto del paso sin su palabra clave. Tienen 3 caracteres o más sin contar
los espacios de los extremos. Solo cuentan los Cuando y los Entonces; un Dado, una tabla o un bloque
de texto, no.

1. Saca de `features/` cómo se dice hoy y propón los literales más largos que sigan casando. Uno
   corto casa por azar. Uno que empieza por espacio no casa al principio de un paso.
2. Enseña a la persona esta tabla, con todos los escenarios:

   | Punto | Pasos Cuando que lo nombran | Pasos Entonces que lo nombran | Literal |
   |---|---|---|---|

   y aparte, los escenarios que no nombran ninguno.
3. De los que no nombran ninguno, pregunta: **¿importa por dónde entra?** Si importa, el escenario
   tiene que decirlo: propón la frase, y la persona la aprueba. Si no importa, se queda igual: su test
   entrará por donde elija quien lo escriba.
4. Mira los Entonces que casan sin querer («la CLI es la de siempre»): alarga el literal.

`lictor doctor` da las mismas cuentas en «Puntos de entrada», avisa de un literal que no nombra
ningún paso y de los verdes que nombran un punto y no entran por él. Uno que solo nombrarán
escenarios futuros puede quedarse con su aviso.

## Lo que Lictor exige

Cada punto con `enters` se tiene que ver entrar en HEAD, por un verde o por un test de la base, o
`lictor doctor` y el run salen con 10:

| Dice | Qué pasa |
|---|---|
| «se cargó y no tiene …» | el nombre de `enters` está mal escrito |
| «ningún test importa …» | falta un test que use ese módulo |
| «no se puede observar» | es un objeto que se llama o un método heredado: declara dónde está escrito |
| «ningún test de HEAD entra por él» | los tests llaman a otra cosa, o falta el de la base |
