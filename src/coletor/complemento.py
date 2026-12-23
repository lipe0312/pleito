from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

from src.coletor import ashby, greenhouse
from src.coletor.base import ColetorHttp
from src.coletor.conformidade import (
    DominioNaoPermitido,
    TermosNaoPermitem,
    consultar_robots,
    exigir_termos_permitidos,
)
from src.coletor.contratos import VagaBruta
from src.coletor.repositorio import (
    VagaSemDescricao,
    completar_descricao,
    id_da_vaga_no_ats,
    vagas_sem_descricao,
)
from src.config import carregar
from src.db.auditoria import registrar_auditoria

ATOR = "coletor"
ACAO = "completar_descricao_pelo_ats"
SEPARADORES_DE_LOCAL = r"[,(|/;]|\s-\s"


@dataclass(frozen=True, slots=True)
class Leitor:
    coletor: type[ColetorHttp]
    endpoint: str
    traduzir: Callable[[dict, str, ColetorHttp], list]


LEITORES = {
    "greenhouse": Leitor(greenhouse.FonteGreenhouse, greenhouse.API, greenhouse.parse_jobs),
    "ashby": Leitor(ashby.FonteAshby, ashby.API, ashby.parse_board),
}


@dataclass(slots=True)
class ResumoComplemento:
    pendentes: int = 0
    completadas: int = 0
    sem_par: int = 0
    ambiguas: int = 0
    falhas: list[str] = field(default_factory=list)


def _palavras(texto: str) -> list[str]:
    sem_acento = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.findall(r"[a-z0-9+#]+", sem_acento.lower())


def _nome(texto: str) -> str:
    return "".join(_palavras(texto))


def similaridade_de_titulo(um: str, outro: str) -> float:
    a, b = set(_palavras(um)), set(_palavras(outro))
    return len(a & b) / len(a | b) if a | b else 0.0


def _partes_do_local(texto: str, config: dict) -> list[set[str]]:
    ignorado = set(config["local_ignorado"])
    iguais = config["local_equivalencias"]
    partes = (
        {iguais.get(p, p) for p in _palavras(trecho)} - ignorado
        for trecho in re.split(SEPARADORES_DE_LOCAL, texto or "")
    )
    return [parte for parte in partes if parte]


def locais_compativeis(do_alerta: str, do_ats: str, config: dict) -> bool:
    alerta, ats = _partes_do_local(do_alerta, config), _partes_do_local(do_ats, config)
    if not alerta or not ats:
        return True
    return alerta[0] <= set().union(*ats) or ats[0] <= set().union(*alerta)


def _boards(slug: str) -> dict[str, str]:
    config = carregar("fontes")
    boards = {_nome(board): board for board in config["fontes"][slug].get("boards", [])}
    for empresa in config.get("empresas_alvo") or []:
        if board := (empresa.get("ats") or {}).get(slug):
            boards[_nome(empresa["nome"])] = board
    return boards


class _Consultas:
    def __init__(self, cliente: httpx.Client | None, resumo: ResumoComplemento) -> None:
        self.cliente = cliente
        self.resumo = resumo
        self.coletores: dict[str, ColetorHttp] = {}
        self.vagas: dict[tuple[str, str], list[VagaBruta]] = {}

    def fontes_liberadas(self) -> list[str]:
        liberadas = []
        for slug in carregar("fontes")["complemento"]["fontes"]:
            try:
                exigir_termos_permitidos(slug)
            except TermosNaoPermitem as exc:
                self.resumo.falhas.append(str(exc))
                continue
            if slug in LEITORES:
                liberadas.append(slug)
        return liberadas

    def do_board(self, slug: str, board: str) -> list[VagaBruta]:
        if (slug, board) not in self.vagas:
            self.vagas[(slug, board)] = self._baixar(slug, board)
        return self.vagas[(slug, board)]

    def _baixar(self, slug: str, board: str) -> list[VagaBruta]:
        leitor = LEITORES[slug]
        coletor = self.coletores.setdefault(slug, leitor.coletor(client=self.cliente))
        url = leitor.endpoint.format(board=board)
        try:
            if not consultar_robots(url, coletor._client).permitido:
                raise ValueError("robots.txt proibe")
            resposta = coletor._buscar(url)
            if resposta.status_code != 200:
                raise ValueError(f"status {resposta.status_code}")
            payload = resposta.json()
            if not isinstance(payload, dict):
                raise ValueError("resposta fora do formato")
            return leitor.traduzir(payload, board, coletor)
        except (httpx.HTTPError, DominioNaoPermitido, ValueError) as exc:
            self.resumo.falhas.append(f"{slug}/{board}: {exc}")
            return []

    def fechar(self) -> None:
        for coletor in self.coletores.values():
            coletor.fechar()


def _pares(
    vaga: VagaSemDescricao, candidatas: list[VagaBruta], config: dict
) -> list[tuple[float, VagaBruta]]:
    pontuadas = (
        (similaridade_de_titulo(vaga.titulo, c.titulo), c)
        for c in candidatas
        if locais_compativeis(vaga.local, c.local, config)
    )
    minima = float(config["similaridade_titulo_minima"])
    aceitas = [(nota, c) for nota, c in pontuadas if nota >= minima]
    return sorted(aceitas, key=lambda par: par[0], reverse=True)


def _gravar(conexao, vaga_id: int, escolhida: VagaBruta, descricao: str) -> bool:
    try:
        existente = id_da_vaga_no_ats(conexao, escolhida.fonte, escolhida.id_externo)
        gravou = completar_descricao(conexao, vaga_id, descricao)
        if gravou:
            registrar_auditoria(
                conexao,
                ATOR,
                ACAO,
                "vaga",
                str(vaga_id),
                antes={"descricao": ""},
                depois={
                    "fonte": escolhida.fonte,
                    "url": escolhida.url,
                    "id_externo": escolhida.id_externo,
                    "vaga_existente_id": existente if existente != vaga_id else None,
                },
            )
        conexao.commit()
    except BaseException:
        conexao.rollback()
        raise
    return gravou


def completar_vagas(conexao, cliente: httpx.Client | None = None) -> ResumoComplemento:
    config = carregar("fontes")["complemento"]
    pendentes = vagas_sem_descricao(conexao)
    conexao.commit()
    resumo = ResumoComplemento(pendentes=len(pendentes))
    consultas = _Consultas(cliente, resumo)
    fontes = consultas.fontes_liberadas() if pendentes else []
    boards = {slug: _boards(slug) for slug in fontes}
    try:
        for vaga in pendentes:
            candidatas = [
                candidata
                for slug in fontes
                if (board := boards[slug].get(_nome(vaga.empresa)))
                for candidata in consultas.do_board(slug, board)
                if greenhouse.limpar_html(candidata.descricao)
            ]
            pares = _pares(vaga, candidatas, config)
            if not pares:
                resumo.sem_par += 1
                continue
            if len(pares) > 1 and pares[0][0] - pares[1][0] < float(config["folga_minima"]):
                resumo.ambiguas += 1
                continue
            escolhida = pares[0][1]
            descricao = greenhouse.limpar_html(escolhida.descricao)
            resumo.completadas += _gravar(conexao, vaga.id, escolhida, descricao)
    finally:
        consultas.fechar()
    return resumo
