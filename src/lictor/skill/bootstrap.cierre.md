# Cruce, comprobación y registro

## Cruzar los escenarios con la base (paso 9)

Lee cada escenario y pregúntate si la base ya lo cumple: una pantalla de acceso que trae el
framework, una ruta que ya responde. Lictor no puede saberlo antes de pagar el driver. Enseña cada
coincidencia y que la persona elija:

- **Recortar la base**, para que lo traiga el run. Es lo recomendable.
- **Dejarlo.** El driver escribirá su test; si Lictor no puede probarlo, el run se lo preguntará a
  una persona al final.

## `init` y `doctor` (paso 10)

1. `lictor init`, si no hay `lictor.json`. Con el perfil elegido: `lictor init --profile <nombre>`.
2. Enseña el `lictor.json` con lo decidido en los pasos 2 a 8, y escríbelo cuando lo aprueben.
3. La persona hace el commit: Lictor lee el último commit. Van dentro `.claude/skills/lictor/` y
   `.claude/skills/lictor-bootstrap/`; ningún agente de un run las carga.
4. `lictor doctor`. Las variables de los servicios `external` tienen que estar exportadas.
   - Sale con 10: hay algo del proyecto que cambiar. Arregla la causa, no el aviso.
   - Sale con 40: es de la máquina, como un servicio que no responde o una variable que falta.
   - Con 0 puede haber ⚠. Repásalos uno a uno: o se arregla, o la persona lo acepta y se apunta.
5. Repite hasta que no tenga ✗. Lo que vio de los puntos de entrada lo recuerda por commit;
   `lictor doctor --fresh` lo mira de nuevo.

Mira con la persona «Puntos de entrada», «Base de pruebas» y «Nivel de prueba», que dice cuánto vale
un verde con este perfil.

**«Contexto de partida».** Dice con cuántos tokens empezó cada llamada del último run, y cuántos, al
menos, no eran del prompt de Lictor. Antes del primer run está sin medir (`start_context` es `null` en
`lictor doctor --json`). Ahí van juntos la base del backend, que no se quita, las instrucciones y lo
que la persona tenga instalado: no lo llames coste de sus skills ni prometas un ahorro. Si quiere
saber qué pesa una pieza, la quita ella y se vuelve a medir en el run siguiente.

## El registro (paso 11)

Propón `docs/bootstrap.md`, para las personas: ningún prompt lo lleva. Con esto y nada más:

- Fecha y versión de Lictor.
- Puntos de entrada y qué escenarios quedaron sin nombrar ninguno, con el motivo.
- Cada elección del stack: versión, fecha, fuente, la alternativa que se descartó y por qué.
- Cada servicio: quién lo arranca. Lo que quedó sin cubrir, y por qué.
- La tabla de las nueve capacidades.
- Los ⚠ de `lictor doctor` que la persona aceptó.
- Lo que se dejó para después: deuda, migraciones propuestas, controles que entran más tarde.

Con el registro en su commit, da la orden del primer run (`lictor run --branch <nombre>`) y sigue con la
skill `lictor`.
