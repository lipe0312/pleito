from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import TypeVar
from zoneinfo import ZoneInfo

import psycopg

from src.config import ambiente, carregar
from src.db.conexao import ConfiguracaoBancoInvalida, conectar
from src.mcp_pleito.arquivos import ArquivosDoPleito
from src.mcp_pleito.configuracao import ConfiguracaoAgente, fontes_escondidas
from src.mcp_pleito.consultas import consultar_vaga, consultar_vagas
from src.mcp_pleito.erros import ErroDaFerramenta, Falha
from src.mcp_pleito.fonte import FiltroDeVagas, VagaLida, VagasLidas

T = TypeVar("T")


class FonteReal(ArquivosDoPleito):
    def __init__(self, config: ConfiguracaoAgente, pasta_dados: Path | None = None) -> None:
        super().__init__(pasta_dados or ambiente().dados, config.limites.json_max_bytes)
        self._componente = config.banco.componente
        self._estados = config.vagas.estados_visiveis
        self._escondidas = fontes_escondidas(config)
        self._fuso = ZoneInfo(carregar("painel")["fuso"])

    def _dia_de(self, momento: datetime) -> date:
        return momento.astimezone(self._fuso).date()

    def _ler_banco(self, consulta: Callable[[psycopg.Connection], T]) -> T:
        try:
            with conectar(self._componente) as conexao:
                conexao.read_only = True
                return consulta(conexao)
        except ConfiguracaoBancoInvalida:
            raise ErroDaFerramenta(Falha.BANCO_SEM_ACESSO) from None
        except psycopg.Error:
            raise ErroDaFerramenta(Falha.BANCO_INDISPONIVEL) from None

    def vagas(self, filtro: FiltroDeVagas) -> VagasLidas:
        return self._ler_banco(
            lambda conexao: consultar_vagas(
                conexao, filtro, self._estados, self._escondidas, self._dia_de
            )
        )

    def vaga(self, vaga_id: int, dias: int) -> VagaLida | None:
        return self._ler_banco(
            lambda conexao: consultar_vaga(
                conexao, vaga_id, dias, self._estados, self._escondidas, self._dia_de
            )
        )
