from __future__ import annotations

import hashlib
import logging
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Protocol

from src.config import carregar
from src.db.pedidos_refacao import ACAO_PEDIR as ACAO_REFAZER
from src.gerador.configuracao import configuracao_gerador
from src.painel.curriculos import LinhaDeDiff, Violacao

LOG = logging.getLogger("pleito.painel")

AGUARDANDO = "aguardando_aprovacao"
APROVADA = "aprovada"
REJEITADA = "rejeitada_pelo_filipe"

ACAO_APROVAR = "aprovar_vaga"
ACAO_REJEITAR = "rejeitar_vaga"
ACAO_ADIAR = "adiar_vaga"


class DecisaoDeVagaRecusada(Exception):
    def __init__(self, chave: str) -> None:
        super().__init__(chave)
        self.chave = chave


@dataclass(frozen=True, slots=True)
class Versao:
    id: int
    numero: int
    familia: str
    idioma: str
    origem: str
    agente: str | None
    hash_pdf: bytes
    validacao: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class Pedido:
    acao: str
    versao_id: int
    motivo: str


@dataclass(frozen=True, slots=True)
class VagaEmDecisao:
    id: int
    titulo: str
    empresa: str | None
    fonte: str
    url: str
    nota: int | None
    estado: str
    justificativa: str | None
    alertas: tuple[str, ...]
    versoes: tuple[Versao, ...]
    aprovacao_expira_em: datetime | None
    pedidos: tuple[Pedido, ...]
    pontuada: bool = True

    @property
    def aprovacao_valida(self) -> bool:
        return self.aprovacao_expira_em is not None


@dataclass(frozen=True, slots=True)
class VagaNaFila:
    id: int
    titulo: str
    empresa: str | None
    fonte: str
    nota: int | None
    estado: str
    numero: int
    familia: str
    idioma: str
    agente: str | None
    aprovacao_valida: bool
    adiada: bool
    alertas: tuple[str, ...]
    validacao: Mapping[str, object]
    com_bloqueio: bool = False
    pontuada: bool = True


@dataclass(frozen=True, slots=True)
class Comparacao:
    base: str
    linhas: tuple[LinhaDeDiff, ...]


@dataclass(frozen=True, slots=True)
class ResumoDeTentativa:
    numero: int
    aprovado: bool | None
    bloqueios: tuple[str, ...]
    custo_usd: str


@dataclass(frozen=True, slots=True)
class Material:
    pdf_sha256: str | None
    violacoes: tuple[Violacao, ...] | None
    diff_familia: Comparacao | None
    diff_anterior: Comparacao | None
    tentativas: tuple[ResumoDeTentativa, ...]


@dataclass(frozen=True, slots=True)
class AprovacaoFeita:
    vaga_id: int
    versao_id: int
    aprovacao_id: int
    hash_pdf: str
    expira_em: datetime


@dataclass(frozen=True, slots=True)
class PedidoDeRefacao:
    vaga_id: int
    versao_id: int
    familia: str
    idioma: str
    motivo: str


class RepositorioDecisoes(Protocol):
    def listar(self) -> list[VagaNaFila]: ...

    def vaga(self, vaga_id: int) -> VagaEmDecisao | None: ...

    def aprovar(
        self, vaga_id: int, versao_id: int, hash_pdf: bytes, expira_em: datetime, registro: dict
    ) -> int: ...

    def rejeitar(self, vaga_id: int, versao_id: int, motivo: str, registro: dict) -> None: ...

    def registrar(
        self, vaga_id: int, acao: str, registro: dict, maximo: int | None = None
    ) -> bool: ...


class MaterialDaVaga(Protocol):
    def ler(self, vaga_id: int, atual: Versao, anterior: Versao | None) -> Material: ...

    def refacoes(self, vaga_id: int) -> int: ...

    def pdf_da_vaga(self, vaga_id: int) -> bytes | None: ...

    def violacoes_da_vaga(self, vaga_id: int) -> tuple[Violacao, ...] | None: ...


def nao_fazer_nada(feita: AprovacaoFeita) -> None:
    return None


def registrar_no_log(pedido: PedidoDeRefacao) -> None:
    LOG.info("pedido de refacao registrado para a vaga %s", pedido.vaga_id)


@dataclass(frozen=True, slots=True)
class FontesDeDecisao:
    repositorio: RepositorioDecisoes
    material: MaterialDaVaga
    depois_de_aprovar: Callable[[AprovacaoFeita], None] = nao_fazer_nada
    pedir_refacao: Callable[[PedidoDeRefacao], None] = registrar_no_log


@dataclass(frozen=True, slots=True)
class VagaAberta:
    vaga: VagaEmDecisao
    atual: Versao
    anterior: Versao | None
    material: Material
    impedimento: str | None
    refacoes_feitas: int

    @property
    def refacoes_restantes(self) -> int:
        return max(configuracao_gerador().laco.refacoes_max - self.refacoes_feitas, 0)

    @property
    def pdf_confere(self) -> bool:
        return self.material.pdf_sha256 == self.atual.hash_pdf.hex()

    @property
    def aguarda_decisao(self) -> bool:
        return self.vaga.estado == AGUARDANDO and not self.vaga.aprovacao_valida

    @property
    def aprovacao_vencida(self) -> bool:
        return self.vaga.estado == APROVADA and not self.vaga.aprovacao_valida

    @property
    def pode_aprovar_ou_rejeitar(self) -> bool:
        return self.aguarda_decisao or self.aprovacao_vencida

    @property
    def adiada(self) -> bool:
        return any(
            p.acao == ACAO_ADIAR and p.versao_id == self.atual.id for p in self.vaga.pedidos
        )


def pdf_e_da_versao(conteudo: bytes, versao: Versao) -> bool:
    return hashlib.sha256(conteudo).digest() == versao.hash_pdf


def motivo_limpo(texto: str) -> str:
    visivel = "".join(
        c for c in texto if c.isspace() or not unicodedata.category(c).startswith("C")
    )
    return " ".join(visivel.split())


def tem_bloqueio(
    validacao: Mapping[str, object], violacoes: tuple[Violacao, ...] | None
) -> bool:
    negam = set(carregar("painel")["curriculos"]["niveis_que_negam_selo"])
    no_arquivo = any(v.nivel in negam for v in violacoes or ())
    return validacao.get("aprovado") is False or bool(validacao.get("bloqueios")) or no_arquivo


def fila_de_decisao(fontes: FontesDeDecisao) -> list[VagaNaFila]:
    def marcar(vaga: VagaNaFila) -> VagaNaFila:
        try:
            violacoes = fontes.material.violacoes_da_vaga(vaga.id)
        except (OSError, ValueError, KeyError, TypeError):
            LOG.warning("nao consegui ler a validacao da vaga %s", vaga.id)
            violacoes = None
        return replace(vaga, com_bloqueio=tem_bloqueio(vaga.validacao, violacoes))

    return [marcar(vaga) for vaga in fontes.repositorio.listar()]


def impedimento_de_aprovacao(versao: Versao, material: Material) -> str | None:
    validacao = versao.validacao
    if tem_bloqueio(validacao, material.violacoes):
        return "com_bloqueio"
    if material.pdf_sha256 != versao.hash_pdf.hex():
        return "pdf_diferente"
    if validacao.get("aprovado") is not True or material.violacoes is None:
        return "sem_validacao"
    return None


def abrir_vaga(fontes: FontesDeDecisao, vaga_id: int) -> VagaAberta | None:
    vaga = fontes.repositorio.vaga(vaga_id)
    if vaga is None or not vaga.versoes:
        return None
    atual = vaga.versoes[-1]
    anterior = vaga.versoes[-2] if len(vaga.versoes) > 1 else None
    material = fontes.material.ler(vaga_id, atual, anterior)
    pedidas = sum(1 for pedido in vaga.pedidos if pedido.acao == ACAO_REFAZER)
    return VagaAberta(
        vaga=vaga,
        atual=atual,
        anterior=anterior,
        material=material,
        impedimento=impedimento_de_aprovacao(atual, material),
        refacoes_feitas=max(pedidas, fontes.material.refacoes(vaga_id)),
    )


def _abrir_na_versao(fontes: FontesDeDecisao, vaga_id: int, versao_vista: str) -> VagaAberta:
    aberta = abrir_vaga(fontes, vaga_id)
    if aberta is None:
        raise DecisaoDeVagaRecusada("vaga_inexistente")
    if versao_vista != str(aberta.atual.id):
        raise DecisaoDeVagaRecusada("versao_mudou")
    return aberta


def _exigir(permitido: bool, aberta: VagaAberta) -> None:
    if aberta.vaga.aprovacao_valida and aberta.vaga.estado == APROVADA:
        raise DecisaoDeVagaRecusada("ja_aprovada")
    if not permitido:
        raise DecisaoDeVagaRecusada("fora_da_fila")


def _exigir_motivo(texto: str, maximo: int) -> str:
    motivo = motivo_limpo(texto)
    if not motivo:
        raise DecisaoDeVagaRecusada("motivo_vazio")
    if len(motivo) > maximo:
        raise DecisaoDeVagaRecusada("motivo_longo")
    return motivo


def _registro(versao: Versao, por: str, **extras: object) -> dict:
    return {"por": por, "versao_id": versao.id, "hash_pdf": versao.hash_pdf.hex(), **extras}


def aprovar_vaga(
    fontes: FontesDeDecisao,
    vaga_id: int,
    versao_vista: str,
    hash_visto: str,
    confirmado: bool,
    por: str,
    agora: datetime,
) -> tuple[AprovacaoFeita, str | None]:
    aberta = _abrir_na_versao(fontes, vaga_id, versao_vista)
    atual = aberta.atual
    if hash_visto != atual.hash_pdf.hex():
        raise DecisaoDeVagaRecusada("versao_mudou")
    _exigir(aberta.pode_aprovar_ou_rejeitar, aberta)
    if aberta.impedimento:
        raise DecisaoDeVagaRecusada(aberta.impedimento)
    if not confirmado:
        raise DecisaoDeVagaRecusada("sem_confirmacao")
    expira_em = agora + timedelta(hours=carregar("painel")["aprovacao"]["validade_horas"])
    aprovacao_id = fontes.repositorio.aprovar(
        vaga_id, atual.id, atual.hash_pdf, expira_em, _registro(atual, por)
    )
    feita = AprovacaoFeita(vaga_id, atual.id, aprovacao_id, atual.hash_pdf.hex(), expira_em)
    try:
        fontes.depois_de_aprovar(feita)
    except Exception:
        LOG.exception("falha no passo depois de aprovar a vaga %s", vaga_id)
        return feita, "passo_seguinte_falhou"
    return feita, None


def rejeitar_vaga(
    fontes: FontesDeDecisao,
    vaga_id: int,
    versao_vista: str,
    texto: str,
    confirmado: bool,
    por: str,
) -> str:
    aberta = _abrir_na_versao(fontes, vaga_id, versao_vista)
    _exigir(aberta.pode_aprovar_ou_rejeitar, aberta)
    motivo = _exigir_motivo(texto, carregar("painel")["motivo_max_chars"])
    if not confirmado:
        raise DecisaoDeVagaRecusada("sem_confirmacao_rejeitar")
    registro = _registro(aberta.atual, por, motivo=motivo)
    fontes.repositorio.rejeitar(vaga_id, aberta.atual.id, motivo, registro)
    return motivo


def refazer_vaga(
    fontes: FontesDeDecisao, vaga_id: int, versao_vista: str, texto: str, por: str
) -> tuple[str, str | None]:
    aberta = _abrir_na_versao(fontes, vaga_id, versao_vista)
    _exigir(aberta.aguarda_decisao, aberta)
    motivo = _exigir_motivo(texto, configuracao_gerador().laco.motivo_max_chars)
    atual = aberta.atual
    if Pedido(ACAO_REFAZER, atual.id, motivo) in aberta.vaga.pedidos:
        raise DecisaoDeVagaRecusada("refacao_ja_pedida")
    if not aberta.refacoes_restantes:
        raise DecisaoDeVagaRecusada("refacoes_esgotadas")
    registro = _registro(atual, por, motivo=motivo)
    maximo = configuracao_gerador().laco.refacoes_max
    if not fontes.repositorio.registrar(vaga_id, ACAO_REFAZER, registro, maximo=maximo):
        raise DecisaoDeVagaRecusada("refacao_ja_pedida")
    try:
        fontes.pedir_refacao(
            PedidoDeRefacao(vaga_id, atual.id, atual.familia, atual.idioma, motivo)
        )
    except Exception:
        LOG.exception("falha ao iniciar a refacao da vaga %s", vaga_id)
        return motivo, "refacao_nao_iniciada"
    return motivo, None


def adiar_vaga(fontes: FontesDeDecisao, vaga_id: int, versao_vista: str, por: str) -> None:
    aberta = _abrir_na_versao(fontes, vaga_id, versao_vista)
    _exigir(aberta.aguarda_decisao, aberta)
    fontes.repositorio.registrar(vaga_id, ACAO_ADIAR, _registro(aberta.atual, por))
