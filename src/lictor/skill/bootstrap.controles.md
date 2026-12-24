# Las nueve capacidades

Mira qué cubre ya el perfil: los controles salen de él y `lictor.json` solo lleva los cambios.
Después repasa la lista con la persona. Cada capacidad acaba con una herramienta o con «no cubierta» y
su motivo; ninguna se queda sin decir.

| | Capacidad | Qué se exige |
|---|---|---|
| 1 | Formato y lint | una herramienta rápida, que bloquee |
| 2 | Complejidad y tamaño de función | una medida del código, con su límite |
| 3 | Tipos o compilación | el modo más estricto que haya |
| 4 | Código muerto y dependencias sin usar | que se detecten sin ejecutar nada |
| 5 | Qué capa importa a cuál | una regla escrita que falle, no una frase |
| 6 | Tests unitarios | un control con informe JUnit |
| 7 | Integración con la persistencia real | el motor de verdad, aislado por test |
| 8 | Arranque real | el programa arranca y recorre un camino sin dobles |
| 9 | Dependencias vulnerables y secretos | un control para cada cosa |

- **Lo ya instalado manda.** Si falta una, propón la herramienta por defecto del ecosistema,
  comprobada hoy en su documentación. Si no hay ninguna madura, «no cubierta».
- La 7 y la 8 suelen salir de los servicios y de la base (partes `piezas` y `base`). Un script no
  necesita la 7, ni una librería la 8: dilo así, con ese motivo.
- La 5 se puede exigir desde el primer día si ya se cumple. Si espera a que un escenario traiga la
  pieza, es un test de la persona que espera: «Una regla de estructura, como test», en la skill
  `lictor`.
- **Cuándo corre.** En cada intento (`"stage": "attempt"`) lo que el agente tiene que ver para
  corregirse. En `"stage": "check"` lo lento y lo que él no puede arreglar, como las
  dependencias vulnerables; entonces la CI tiene que ejecutar `lictor check`.
- **Un control que no puede fallar no cubre nada.** Al añadir uno, mete una violación en un
  fichero de prueba, enseña que falla y quítala.
- Pregunta qué umbrales quiere la persona y no los bajes para que el proyecto pase. Con deuda, no hay
  un modo que solo mire lo nuevo: o se arregla, o el control entra más tarde y se apunta.

Los controles que bloquean también corren sobre el commit del driver, que lleva funciones sin
implementar. Uno que no las tolere lleva `"driver": false`.
