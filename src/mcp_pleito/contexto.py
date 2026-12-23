from __future__ import annotations

from dataclasses import dataclass

from src.gerador.configuracao import ConfiguracaoGerador
from src.mcp_pleito.configuracao import ConfiguracaoAgente
from src.mcp_pleito.erros import ErroDaFerramenta, Falha
from src.mcp_pleito.fonte import FonteDeDados, VagaLida
from src.padroes.configuracao import ConfiguracaoPadroes


@dataclass(frozen=True, slots=True)
class Contexto:
    config: ConfiguracaoAgente
    padroes: ConfiguracaoPadroes
    gerador: ConfiguracaoGerador
    fonte: FonteDeDados


def vaga_visivel(contexto: Contexto, vaga_id: int) -> VagaLida:
    vaga = contexto.fonte.vaga(vaga_id, contexto.config.limites.dias_max)
    if vaga is None:
        raise ErroDaFerramenta(Falha.VAGA_INEXISTENTE)
    return vaga
