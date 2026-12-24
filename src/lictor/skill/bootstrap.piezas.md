# Lo que los tests necesitan fuera

Haz la lista desde los escenarios y el contexto: base de datos, cola, correo, identidad, una API de
terceros, el propio producto desplegado. Por cada pieza, pregunta: **¿quién la arranca?**

| La pieza… | Va como | Qué da |
|---|---|---|
| arranca en segundos y nada de fuera depende de ella | `services` con `start`, `ready` y `ports` | una propia en cada clon; Lictor la arranca y la para |
| tarda minutos, es de la persona o se comparte | `services` con `external: true` | Lictor solo comprueba que responde; los verdes siguen siendo del commit |
| es el producto desplegado | un servicio con `start` que lo despliega desde el clon | verdes nuevos. Solo con `external`, afirmaciones de lo que ya está desplegado |
| la arranca la propia prueba | nada en `services`; un test de la base que la use | que se vea que arranca |
| no se puede tener en pruebas | si es un servicio o un punto declarado, `base.uncovered` con su motivo; si no, el registro | se dice siempre |

Recomienda la primera siempre que se pueda: es la única en la que dos ejecuciones no se pisan.

```json
{
  "services": [
    {
      "id": "buzon",
      "start": "scripts/buzon {port.smtp} {port.http}",
      "ready": "scripts/buzon-responde {port.http}",
      "reset": "scripts/buzon-vacia {port.http}",
      "ports": ["smtp", "http"]
    },
    {
      "id": "pasarela",
      "external": true,
      "ready": "scripts/pasarela-responde",
      "env": ["PASARELA_URL"]
    }
  ],
  "verification": {"inherit": ["PASARELA_URL"]}
}
```

**Con `start`:**

- Se queda en primer plano. Si deja algo en marcha y termina (contenedores), lleva `detached` y `stop`.
- Los puertos los elige Lictor: `{port.http}` en las órdenes del servicio, y
  `LICTOR_SERVICE_BUZON_PORT_HTTP` en las que lo necesitan. Un puerto fijo choca entre dos runs.
- Entre dos órdenes se rearranca, salvo con `reset` (cómo se vacía) o `stateless` (la persona declara
  que no guarda estado).

**Con `external`:**

- Solo admite `ready`, `ready_timeout_s` y `env`. Lictor no lo arranca, no lo para y no sabe qué
  versión ejecuta.
- `env` nombra las variables con las que se llega a él, y cada una va también en
  `verification.inherit`. Escribe el nombre, nunca el valor: la persona las exporta antes de lanzar.
- Usa una variable por pieza. Dos servicios que comparten una se retiran juntos al probar la base, y
  no se sabe cuál de los dos hacía falta.
- Si no responde, `lictor doctor` sale con 40 y un run queda en pausa.

**Quién la necesita** se dice con `needs`: en `acceptance`, si la usan los escenarios, y en el
control de la base. Un servicio que nadie nombra no se arranca nunca.

En la copia del agente no hay servicios ni sus variables. Si él tiene que ejecutar esos tests mientras
trabaja, una fixture arranca uno propio cuando falta la variable. **Los tests de la base no usan esa
fixture**: sin el servicio tienen que fallar. Y lo que solo corre dentro de un servicio no lo prueba
Lictor desde la interfaz: díselo a la persona.
