from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import NoReturn

import yaml

from src.conteudo.modelo import Blocos, Inventario, validar_conteudo
from src.gerador.travado import Travado
from src.mcp_pleito.arquivos import curriculo_dos_registros, identidade_do_travado
from src.mcp_pleito.configuracao import ConfiguracaoAgente, fontes_escondidas
from src.mcp_pleito.erros import ErroDaFerramenta, Falha
from src.mcp_pleito.fonte import (
    CurriculoGravado,
    FiltroDeVagas,
    Identidade,
    VagaLida,
    VagasLidas,
)

SO_DO_FILTRO = ("fonte_slug", "motivo_descarte")


class FonteFicticia:
    def __init__(self, config: ConfiguracaoAgente, dados: dict, hoje: date) -> None:
        self._hoje = hoje
        self._identidade = identidade_do_travado(Travado.model_validate(dados["travado"]))
        self._blocos = Blocos.model_validate(dados["blocos"])
        self._inventario = Inventario.model_validate(dados["inventario"])
        validar_conteudo(self._blocos, self._inventario)
        self._curriculos = dados["curriculos"]
        escondidas = fontes_escondidas(config)
        self._vagas = [
            self._vaga(bruta)
            for bruta in dados["vagas"]
            if bruta["estado"] in config.vagas.estados_visiveis
            and bruta.get("motivo_descarte") is None
            and bruta["fonte_slug"] not in escondidas
        ]

    @classmethod
    def de_arquivo(cls, config: ConfiguracaoAgente, caminho: Path, hoje: date) -> FonteFicticia:
        return cls(config, yaml.safe_load(Path(caminho).read_text(encoding="utf-8")), hoje)

    def _vaga(self, bruta: dict) -> VagaLida:
        campos = {nome: v for nome, v in bruta.items() if nome not in SO_DO_FILTRO}
        coletada = self._hoje - timedelta(days=campos.pop("dias_atras"))
        campos["alertas"] = tuple(campos["alertas"])
        return VagaLida(coletada_em=coletada, **campos)

    def _na_janela(self, dias: int) -> list[VagaLida]:
        desde = self._hoje - timedelta(days=dias)
        return [vaga for vaga in self._vagas if vaga.coletada_em >= desde]

    def identidade(self) -> Identidade:
        return self._identidade

    def vagas(self, filtro: FiltroDeVagas) -> VagasLidas:
        boas = sorted(
            (vaga for vaga in self._na_janela(filtro.dias) if vaga.nota >= filtro.nota_minima),
            key=lambda vaga: (vaga.nota, vaga.id),
            reverse=True,
        )
        return VagasLidas(vagas=tuple(boas[: filtro.limite]), total=len(boas))

    def vaga(self, vaga_id: int, dias: int) -> VagaLida | None:
        return next((vaga for vaga in self._na_janela(dias) if vaga.id == vaga_id), None)

    def conteudo(self) -> tuple[Blocos, Inventario]:
        return self._blocos, self._inventario

    def curriculo(self, vaga_id: int) -> CurriculoGravado | None:
        registros = self._curriculos.get(vaga_id)
        return curriculo_dos_registros(**registros) if registros else None

    def sistema_ativo(self) -> bool:
        return True

    def propor(self, vaga: VagaLida, familia: str, idioma: str, slots: object) -> NoReturn:
        raise ErroDaFerramenta(Falha.MODO_FICTICIO)
