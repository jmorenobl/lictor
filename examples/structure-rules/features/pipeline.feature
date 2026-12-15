# language: es
Característica: Tuberías de pasos

  @PIP-001
  Escenario: Un paso lleva al siguiente
    Dada la tubería
      """
      step fetch -> trim
      step trim -> done
      """
    Cuando la leo
    Entonces tras "fetch" corre "trim"

  @PIP-002
  Escenario: Un grupo empieza por su primer paso
    Dada la tubería
      """
      step fetch -> clean
      group clean: dedupe trim
      step dedupe -> trim
      step trim -> done
      """
    Cuando la leo
    Entonces tras "fetch" corre "dedupe"

  @PIP-003
  Escenario: Un check guarda su condición
    Dada la tubería
      """
      step fetch -> done
      check rows: rows > 0
      """
    Cuando la leo
    Entonces el check "rows" pide "rows > 0"
