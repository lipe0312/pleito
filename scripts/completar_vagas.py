from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.coletor.complemento import completar_vagas
from src.db.conexao import conectar


def main() -> None:
    with conectar("app") as conexao:
        resumo = completar_vagas(conexao)
    print(
        f"vagas sem descricao: {resumo.pendentes} · completadas: {resumo.completadas}"
        f" · sem par: {resumo.sem_par} · ambiguas: {resumo.ambiguas}"
        f" · ja no banco pelo ATS: {resumo.ja_existentes}"
    )
    for falha in resumo.falhas:
        print(f"falha: {falha}")


if __name__ == "__main__":
    main()
