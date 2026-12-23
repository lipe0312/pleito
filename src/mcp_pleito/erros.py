from __future__ import annotations

from enum import StrEnum


class Falha(StrEnum):
    ENTRADA_INVALIDA = "entrada_invalida"
    FERRAMENTA_DESCONHECIDA = "ferramenta_desconhecida"
    VAGA_INEXISTENTE = "vaga_inexistente"
    CURRICULO_INEXISTENTE = "curriculo_inexistente"
    CONTEUDO_AUSENTE = "conteudo_ausente"
    CABECALHO_AUSENTE = "cabecalho_ausente"
    DADOS_ILEGIVEIS = "dados_ilegiveis"
    BANCO_SEM_ACESSO = "banco_sem_acesso"
    BANCO_INDISPONIVEL = "banco_indisponivel"
    RESPOSTA_GRANDE = "resposta_grande"
    FALHA_INTERNA = "falha_interna"


class ErroDaFerramenta(RuntimeError):
    def __init__(self, falha: Falha) -> None:
        super().__init__(falha.value)
        self.falha = falha


class FerramentaNaoPermitida(ValueError):
    pass
