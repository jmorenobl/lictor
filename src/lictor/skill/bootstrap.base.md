# La base de pruebas

Son tests de la persona, sin escenario, que demuestran que la fontanería funciona antes de pagar un
driver: que el programa arranca, que la base de datos migra, que el correo llega al buzón.

**Lo que no son.** No llegan a nada que diga un Entonces, y no definen una función que un escenario
vaya a pedir. Si un test de la base comprueba comportamiento, ese escenario ya no lo trae el run.

## Qué escribir

1. Un test por cada punto de entrada con `enters`, que lo llame **desde el propio fichero del
   test**, con lo mínimo: sin argumentos, o una ruta que no existe y da 404.
2. Un test por cada servicio, que lo use de verdad: que le pida algo y mire la respuesta.
3. Las fixtures que después usará el driver, en un fichero que solo cambie la persona y que no
   importe código de la aplicación. Si lo importa y un escenario cambia ese código, el run para a la
   espera de una persona.

Son pocos y rápidos: con N servicios, `lictor doctor` y cada run nuevo los ejecutan N veces más.

**Un test de la base que no puede fallar no vale.** Antes de darlo por bueno, enséñaselo a la persona
fallando y pasando: quita el servicio, la variable o la fixture, ejecútalo, y vuelve a ponerlo.
**Nunca** lo saltes cuando falta el servicio: sin él tiene que fallar.

## Declararla

El control que la ejecuta deja un informe JUnit, bloquea (`"mode": "block"`) y corre en cada intento
(`"stage": "attempt"`) o una vez al final (`"stage": "run"`). Recomienda `run`: en HEAD corre igual
antes del primer intento. La parte del perfil, en esta skill, trae el ejemplo con su orden.

- `base.control` es el id de ese control, y `base.paths` sus carpetas, que van en
  `paths.protected`: ni el agente ni el driver las escriben.
- Los `needs` del control nombran todos los servicios de `acceptance.needs`.
- `base.uncovered` es una lista de `{"piece": "<id>", "why": "…"}`, con el motivo de la persona. Disculpa
  un servicio; nunca un punto de entrada al que nadie entró.
- «Lo que los controles no ven» puede avisar de que el agente no puede cambiar esos tests. Es lo que
  se quiere: `"blind_spots": {"accepted": ["<la carpeta>"]}`, si la persona está de acuerdo.

## Lo que dice `lictor doctor`

Corre la base sin cada servicio, y tiene que fallar:

| En «Base de pruebas» | Qué hacer |
|---|---|
| ✓ «falla sin …» | nada: está demostrado |
| ✗ «la base pasa sin …» | ningún test usa ese servicio: escríbelo. Si es `external` y se llega a él sin sus variables, `base.uncovered` con su motivo |
| ✗ «la base se salta sin …» | quita el salto: tiene que fallar |
| ✗ «la base no necesita …» | añádelo a los `needs` de su control, con un test |
| ⚠ «no se puede retirar» | es `external` sin `env`: di con qué variable se llega |
| ⚠ «retirados juntos» | comparten una variable: dale una a cada uno, si se puede |
| ⚠ «no dijo nada» | sin él no salió informe: mira por qué |
