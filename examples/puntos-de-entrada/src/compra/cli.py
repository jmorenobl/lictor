"""La orden `compra`."""

import sys
from collections.abc import Sequence

from compra import VERSION


def main(argv: Sequence[str] | None = None) -> int:
    """Ejecuta la orden y devuelve su código de salida."""
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["version"]:
        print(VERSION)
        return 0
    print("Orden desconocida. Uso: compra version", file=sys.stderr)
    return 2
