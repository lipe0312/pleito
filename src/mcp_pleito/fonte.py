from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Protocol

from src.conteudo.modelo import Blocos, Inventario


@dataclass(frozen=True, slots=True)
class Identidade:
    nome: str
    email: str
    telefone: str | None
    localizacoes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FiltroDeVagas:
    dias: int
    limite: int
    nota_minima: int


@dataclass(frozen=True, slots=True)
class VagaLida:
    id: int
    titulo: str
    empresa: str | None
    local: str | None
    pais: str | None
    senioridade: str
    modelo: str
    nota: int
    estado: str
    fonte: str
    url: str
    coletada_em: date
    justificativa: str | None
    alertas: tuple[str, ...]
    descricao: str = ""
    pontuada: bool = True


@dataclass(frozen=True, slots=True)
class VagasLidas:
    vagas: tuple[VagaLida, ...]
    total: int


@dataclass(frozen=True, slots=True)
class CurriculoGravado:
    versao: int
    total_de_versoes: int
    familia: str
    idioma: str
    criada_em: str
    slots: dict
    violacoes: list[dict]
    diferencas: dict[str, dict]


@dataclass(frozen=True, slots=True)
class VersaoProposta:
    numero: int
    repetida: bool
    nota: float | None
    slots: dict
    base: dict
    tentativas_restantes: int


@dataclass(frozen=True, slots=True)
class PropostaNegada:
    codigos: tuple[str, ...]
    detalhe: str
    violacoes: list[dict]
    tentativas_restantes: int


class FonteDeDados(Protocol):
    def identidade(self) -> Identidade | None: ...

    def vagas(self, filtro: FiltroDeVagas) -> VagasLidas: ...

    def vaga(self, vaga_id: int, dias: int) -> VagaLida | None: ...

    def conteudo(self) -> tuple[Blocos, Inventario] | None: ...

    def curriculo(self, vaga_id: int) -> CurriculoGravado | None: ...

    def sistema_ativo(self) -> bool: ...

    def propor(
        self, vaga: VagaLida, familia: str, idioma: str, slots: object
    ) -> VersaoProposta | PropostaNegada: ...
