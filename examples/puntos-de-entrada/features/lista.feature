# language: es
Característica: La lista de la compra

  Se anota con la orden compra y se consulta por HTTP. La lista se guarda en el fichero
  compra.txt de la carpeta en la que se trabaja.

  @COM-001
  Escenario: Anotar un producto
    Dado que la lista está vacía
    Cuando ejecuto la orden compra "anotar pan 2"
    Entonces la orden compra responde "Anotado: pan (2)"

  @COM-002
  Escenario: Consultar lo anotado
    Dado que la lista está vacía
    Cuando ejecuto la orden compra "anotar leche 3"
    Entonces la orden compra responde "Anotado: leche (3)"
    Cuando pido GET /lista
    Entonces GET /lista responde "leche: 3"
