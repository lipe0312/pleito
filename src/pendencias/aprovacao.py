from __future__ import annotations

from src.db.conexao import conectar
from src.pendencias.regra import criar_pendencias_gupy


def criar_pendencia_apos_aprovacao(vaga_id: int) -> list[int]:
    with conectar("painel") as conexao:
        return criar_pendencias_gupy(conexao, vaga_id)
