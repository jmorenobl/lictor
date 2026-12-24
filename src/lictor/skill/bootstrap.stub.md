---
name: lictor-bootstrap
description: >-
  Prepara con la persona los cimientos de un proyecto antes de su primer `lictor run`: por dónde se
  entra en él, sus dependencias, los servicios que necesitan los tests, una base de pruebas y los
  controles, hasta que `lictor doctor` no tenga ✗. Úsala cuando se quiera empezar un proyecto con
  Lictor o adoptarlo en uno que ya existe, cuando un repositorio solo tenga `features/` o un
  documento, o cuando se hable de `entry_points`, de `base` o de `services` en lictor.json. Para
  redactar escenarios, ajustar lo demás de lictor.json o explicar un run, usa la skill `lictor`.
allowed-tools: Bash(lictor skill --show *)
---

# Cimientos de un proyecto con Lictor

Este fichero es solo un esbozo: las instrucciones las da la versión de Lictor instalada, y van a
continuación.

!`lictor skill --show --name bootstrap 2>&1 || true`

Sigue esas instrucciones antes de hacer nada más.

Si encima de este párrafo no hay instrucciones, sino un error (`command not found`, `No such
option`, «No hay ninguna skill») o la orden sin ejecutar, ejecuta tú
`lictor skill --show --name bootstrap` y sigue lo que imprima. Si tampoco funciona, dile a la
persona que esta skill necesita Lictor 0.39.0 o posterior en el `PATH` (lo comprueba
`lictor --version`) y no sigas: no improvises a partir de esta descripción.
