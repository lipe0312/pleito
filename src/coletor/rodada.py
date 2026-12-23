from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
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


class UltimasConsultas:
    def __init__(self, caminho: Path) -> None:
        self.caminho = caminho

    def _ler(self) -> dict[str, str]:
        if not self.caminho.is_file():
            return {}
        return json.loads(self.caminho.read_text(encoding="utf-8"))

    def liberada(self, slug: str, intervalo_min: int, agora: datetime) -> bool:
        ultima = self._ler().get(slug)
        if ultima is None:
            return True
        return agora - datetime.fromisoformat(ultima) >= timedelta(minutes=intervalo_min)

    def registrar(self, slug: str, agora: datetime) -> None:
        consultas = {**self._ler(), slug: agora.isoformat()}
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        temporario = self.caminho.with_name(self.caminho.name + ".tmp")
        temporario.write_text(json.dumps(consultas, indent=1), encoding="utf-8")
        os.replace(temporario, self.caminho)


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
    coletas = []
    for slug in config["fontes"]:
        coleta = ColetaDaFonte(fonte=slug)
        coletas.append(coleta)
        try:
            exigir_termos_permitidos(slug)
            fonte = carregar("fontes")["fontes"][slug]
            intervalo = int(fonte.get("intervalo_min_entre_consultas", 0))
            if intervalo and not consultas.liberada(slug, intervalo, agora):
                coleta.adiada = True
                continue
            if intervalo:
                consultas.registrar(slug, agora)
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
