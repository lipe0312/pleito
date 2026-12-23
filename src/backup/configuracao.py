from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from src.config import RAIZ, carregar


class ErroBackup(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ConfiguracaoBackup:
    diretorio: Path
    prefixo: str
    formato_data: str
    sufixo: str
    banco: str
    prefixo_descartavel: str
    docker: str
    container: str
    openssl: str
    iteracoes: int
    retencao_dias: int
    keychain: Mapping[str, str]
    mensagens: Mapping[str, str]

    def texto(self, nome: str, **valores: object) -> str:
        return self.mensagens[nome].format(**valores)

    def relativo(self, caminho: Path) -> str:
        if caminho.is_relative_to(RAIZ):
            return str(caminho.relative_to(RAIZ))
        return str(caminho)


def configuracao_backup() -> ConfiguracaoBackup:
    bruto = carregar("backup")
    return ConfiguracaoBackup(
        diretorio=RAIZ / bruto["diretorio"],
        prefixo=bruto["prefixo"],
        formato_data=bruto["formato_data"],
        sufixo=bruto["sufixo"],
        banco=bruto["banco"],
        prefixo_descartavel=bruto["prefixo_descartavel"],
        docker=bruto["docker"],
        container=bruto["container"],
        openssl=bruto["openssl"],
        iteracoes=int(bruto["iteracoes"]),
        retencao_dias=int(carregar("limites")["retencao_dias"]["backup"]),
        keychain=dict(bruto["keychain"]),
        mensagens=dict(bruto["mensagens"]),
    )
