# Préstamos de una biblioteca

Ejemplo de Lictor para **adoptarlo en un proyecto que ya tiene código**. Los préstamos
(`features/prestamos.feature`, `PRE-001` a `PRE-003`) ya están implementados en `src/biblioteca/`
y probados en `tests/unit/`. Las devoluciones (con `Regla:` para las multas) y las reservas todavía
no existen.

Copia el ejemplo a un repositorio nuevo, sin `lictor.json`, y configúralo:

```bash
git init && lictor init && git add -A && git commit -m "chore: proyecto inicial"
```

Un driver nuevo no puede distinguir un test que pasa porque el código ya cumple el escenario de uno
que no comprueba nada. No hace falta registrar nada antes: lanza el run como en cualquier proyecto.

```bash
lictor run
```

El driver escribe los tests de los nueve escenarios. Los de `PRE-001` a `PRE-003` pasan con el
código que ya hay, y Lictor los prueba alterando lo que devuelve la interfaz: si un Entonces lo
nota, quedan en verde sin llamar al agente («ya se cumplía»). Lo que no pueda probar no se
reintenta: el driver se sella sin ello y, con todo lo demás hecho, el run se pausa con 11 para que
afirmes cada test, `lictor run --assert PRE-002` (o `--no-assert`). `lictor register PRE-002` hace
lo mismo fuera de un run, con el test ya en HEAD. Los otros seis siguen el ciclo normal: rojo,
implementación y verificación.
