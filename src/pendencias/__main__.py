from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from src.db.conexao import conectar
from src.pendencias.regra import criar_pendencias_gupy


def main(argv: Sequence[str] = ()) -> None:
    analisador = argparse.ArgumentParser(prog="pendencias")
    analisador.add_argument("--vaga", type=int, default=None)
    argumentos = analisador.parse_args(list(argv))
    with conectar("app") as conexao:
        criadas = criar_pendencias_gupy(conexao, argumentos.vaga)
    print(f"pendencias da Gupy criadas: {len(criadas)}")


if __name__ == "__main__":
    main(sys.argv[1:])
