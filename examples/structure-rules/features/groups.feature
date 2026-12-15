# language: es
Característica: Grupos que se repiten

  @GRP-001
  Escenario: Un grupo se repite hasta que se cumple su condición
    Dada la tubería
      """
      step fetch -> clean
      group clean until rows > 0: dedupe trim
      step dedupe -> trim
      step trim -> done
      """
    Cuando la leo
    Entonces el grupo "clean" se repite hasta "rows > 0"
    Y tras "fetch" corre "dedupe"

  @GRP-002
  Escenario: Un grupo sin condición corre una vez
    Dada la tubería
      """
      step fetch -> clean
      group clean: dedupe trim
      step dedupe -> trim
      step trim -> done
      """
    Cuando la leo
    Entonces el grupo "clean" no se repite
