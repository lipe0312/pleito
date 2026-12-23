from __future__ import annotations

import fcntl
import json
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path

import httpx

from src.coletor import (  # noqa: F401
    agregadores,
    ashby,
    greenhouse,
    personio,
    smartrecruiters,
    workable,
)
from src.coletor.base import registro
from src.coletor.conformidade import TermosNaoPermitem, exigir_termos_permitidos
from src.coletor.contratos import ResultadoColeta
from src.config import carregar

ESTADO_ILEGIVEL = "estado de frequencia ilegivel: regravado, consulta adiada"


@dataclass(slots=True)
class RelatorioFonte:
    fonte: str
    ligada: bool
    vagas: int = 0
    unicas: int = 0
    completude: float = 0.0
    erros: list[str] = field(default_factory=list)
    rende: bool = False


@dataclass(slots=True)
class ColetaDaFonte:
    fonte: str
    novas: int = 0
    repetidas: int = 0
    descartadas: int = 0
    adiada: bool = False
    aviso: str = ""
    erros: list[str] = field(default_factory=list)


def _erros(resultado: ResultadoColeta) -> list[str]:
    erros = [resultado.erro] if resultado.erro else []
    falhas = dict(resultado.evidencia.get("falhas") or {})
    falhas.update(
        (nome, valor)
        for nome, valor in resultado.evidencia.items()
        if isinstance(valor, str) and valor.startswith("status ")
    )
    erros += [f"{ident}: {msg}" for ident, msg in falhas.items()]
    if not erros and resultado.http_status not in (None, httpx.codes.OK):
        erros = [f"status {resultado.http_status}"]
    erros += [m.value for m in resultado.motivos if not erros]
    return erros


def rodar_fontes(cliente: httpx.Client | None = None, limite: int = 50) -> list[RelatorioFonte]:
    config = carregar("fontes")["ats"]
    minimo = config["relatorio"]
    relatorios = []
    for slug in config["fontes"]:
        try:
            exigir_termos_permitidos(slug)
        except TermosNaoPermitem as exc:
            relatorios.append(RelatorioFonte(fonte=slug, ligada=False, erros=[str(exc)]))
            continue
        coletor = registro()[slug](client=cliente)
        resultado = coletor.coletar(limite)
        coletor.fechar()
        completude = round(resultado.completude_media, 2)
        relatorios.append(
            RelatorioFonte(
                fonte=slug,
                ligada=True,
                vagas=len(resultado.vagas),
                unicas=resultado.unicas,
                completude=completude,
                erros=_erros(resultado),
                rende=len(resultado.vagas) >= int(minimo["vagas_minimas"])
                and completude >= float(minimo["completude_minima"]),
            )
        )
    return relatorios


class Reserva(StrEnum):
    LIBERADA = "liberada"
    ADIADA = "adiada"
    ILEGIVEL = "ilegivel"


class UltimasConsultas:
    def __init__(self, caminho: Path) -> None:
        self.caminho = caminho

    @contextmanager
    def _trava(self):
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        with self.caminho.with_name(self.caminho.name + ".trava").open("a") as arquivo:
            fcntl.flock(arquivo, fcntl.LOCK_EX)
            yield

    def _ler(self) -> dict[str, datetime]:
        if not self.caminho.is_file():
            return {}
        bruto = json.loads(self.caminho.read_text(encoding="utf-8"))
        if not isinstance(bruto, dict):
            raise ValueError("estado de frequencia precisa ser um objeto")
        consultas = {slug: datetime.fromisoformat(quando) for slug, quando in bruto.items()}
        if any(quando.tzinfo is None for quando in consultas.values()):
            raise ValueError("estado de frequencia sem fuso")
        return consultas

    def _gravar(self, consultas: dict[str, datetime]) -> None:
        bruto = {slug: quando.isoformat() for slug, quando in consultas.items()}
        temporario = self.caminho.with_name(self.caminho.name + ".tmp")
        temporario.write_text(json.dumps(bruto, indent=1), encoding="utf-8")
        os.replace(temporario, self.caminho)

    def reservar(
        self, slug: str, intervalo_min: int, agora: datetime, com_intervalo: list[str]
    ) -> Reserva:
        with self._trava():
            try:
                consultas = self._ler()
            except (ValueError, TypeError):
                self._gravar(dict.fromkeys(com_intervalo, agora))
                return Reserva.ILEGIVEL
            ultima = consultas.get(slug)
            if ultima is not None and agora - ultima < timedelta(minutes=intervalo_min):
                return Reserva.ADIADA
            self._gravar({**consultas, slug: agora})
            return Reserva.LIBERADA


def _intervalo(slug: str) -> int:
    fonte = carregar("fontes")["fontes"].get(slug) or {}
    return int(fonte.get("intervalo_min_entre_consultas", 0))


def _coletar_uma(
    coleta: ColetaDaFonte, destino, cliente: httpx.Client | None, limite: int
) -> None:
    coletor = registro()[coleta.fonte](client=cliente)
    try:
        resultado = coletor.coletar(limite)
    finally:
        coletor.fechar()
    coleta.erros = _erros(resultado)
    if resultado.vagas:
        gravado = destino.gravar(resultado.vagas)
        coleta.novas, coleta.repetidas = gravado.inseridas, gravado.duplicadas


def coletar_e_gravar(
    destino, dados: Path, agora: datetime, cliente: httpx.Client | None = None
) -> list[ColetaDaFonte]:
    config = carregar("fontes")["rodada_diaria"]
    consultas = UltimasConsultas(dados / config["estado"])
    com_intervalo = [slug for slug in config["fontes"] if _intervalo(slug)]
    coletas = []
    for slug in config["fontes"]:
        coleta = ColetaDaFonte(fonte=slug)
        coletas.append(coleta)
        try:
            exigir_termos_permitidos(slug)
            if intervalo := _intervalo(slug):
                reserva = consultas.reservar(slug, intervalo, agora, com_intervalo)
                if reserva is not Reserva.LIBERADA:
                    coleta.adiada = True
                    if reserva is Reserva.ILEGIVEL:
                        coleta.aviso = ESTADO_ILEGIVEL
                    continue
            _coletar_uma(coleta, destino, cliente, int(config["limite_por_fonte"]))
        except TermosNaoPermitem as erro:
            coleta.erros = [str(erro)]
        except Exception as erro:
            coleta.erros = [f"{type(erro).__name__}: {erro}"]
    return coletas


def formatar(relatorios: list[RelatorioFonte]) -> str:
    linhas = []
    for r in relatorios:
        estado = "ligada" if r.ligada else "desligada"
        corte = "" if r.rende or not r.ligada else " corte_sugerido"
        erros = "; ".join(r.erros) or "-"
        linhas.append(
            f"{r.fonte} {estado} vagas={r.vagas} unicas={r.unicas} "
            f"completude={r.completude:.2f}{corte} erros={erros}"
        )
    return "\n".join(linhas)


if __name__ == "__main__":
    print(formatar(rodar_fontes()))
