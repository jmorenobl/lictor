# Stack y versiones

Un run no puede tocar el manifiesto ni el lockfile: si falta una dependencia, para con 10 y la
nombra, con el intento ya pagado. Por eso entran todas ahora.

1. **Respeta lo que hay.** Una herramienta configurada que cumple se queda. Una alternativa mejor se
   apunta en el registro; no se migra sin que la persona lo pida.
2. **Pregunta solo lo que nadie ha decidido**, en este orden: lenguaje y versión, framework,
   persistencia, biblioteca de cada integración que piden los escenarios. Da una recomendación, no
   un menú, y por qué. A igualdad, la opción por defecto del ecosistema y la que evite una herramienta
   más. Que tenga versión estable, publicaciones en el último año y una licencia que sirva.
3. **Comprueba cada versión hoy**, en el registro de paquetes o en la documentación oficial; no te
   fíes de tu memoria. Apunta versión y fecha.
   - Si la versión mayor es posterior a lo que conoces, o tiene menos de un año, lee su guía de
     migración antes de escribir nada contra ella. Lo que cambió va en `hints`, en una línea
     («el SDK 2 registra las herramientas con X, no con Y»), y la fuente en el registro.
   - **La última no es la recién publicada**: una versión de hace unas horas es donde aparece un
     paquete comprometido. Si el gestor sabe esperar unos días, ponlo en el manifiesto, no en una
     opción de la orden.
4. **Repasa los escenarios uno a uno** y di qué biblioteca pide cada uno, de ejecución y de
   pruebas. Enseña la lista entera y pregunta si falta algo que venga en el siguiente hito.
5. **Genera con las herramientas del ecosistema** (su orden de crear el proyecto y de añadir
   dependencias) antes de escribir a mano. Sin scripts de instalación, si el gestor lo permite.
6. Borra el código de muestra que dejen los generadores. Un modelo o una ruta de ejemplo se lee
   como diseño del proyecto.
7. El esqueleto llega hasta el punto de entrada y ahí para: una `main` que arranca y no conoce
   ninguna orden, una aplicación sin rutas propias. No definas la función que un escenario vaya a
   pedir.

Con esto la persona hace el primer commit: manifiesto, lockfile y esqueleto.
