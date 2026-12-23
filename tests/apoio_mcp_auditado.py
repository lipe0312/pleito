from __future__ import annotations

import json
import os
import sys
from pathlib import Path

VIGIADOS = {"open", "socket.bind", "socket.connect", "socket.getaddrinfo", "subprocess.Popen"}


def main() -> None:
    diario = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)

    def anotar(evento: str, argumentos: tuple) -> None:
        if evento in VIGIADOS:
            os.write(diario, (json.dumps([evento, str(argumentos[0])]) + "\n").encode())

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    sys.addaudithook(anotar)
    from src.mcp_pleito.__main__ import main as servir

    servir(sys.argv[2:])


if __name__ == "__main__":
    main()
