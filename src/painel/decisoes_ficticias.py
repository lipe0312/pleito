from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import yaml

from src.config import carregar
from src.painel.curriculos import LinhaDeDiff, Violacao
from src.painel.decisoes import (
    ACAO_ADIAR,
    ACAO_APROVAR,
    ACAO_REJEITAR,
    AGUARDANDO,
    APROVADA,
    REJEITADA,
    Comparacao,
    DecisaoDeVagaRecusada,
    Material,
    Pedido,
    ResumoDeTentativa,
    VagaEmDecisao,
    VagaNaFila,
    Versao,
)
from src.painel.ficticio import pdf_ficticio

VALIDACAO_LIMPA = {"aprovado": True, "bloqueios": [], "indicios": []}


def _sha(conteudo: bytes) -> bytes:
    return hashlib.sha256(conteudo).digest()


def _comparacao(bruta: dict | None) -> Comparacao | None:
    if bruta is None:
        return None
    linhas = tuple(
        LinhaDeDiff(d["nome"], tuple(d.get("saiu", [])), tuple(d.get("entrou", [])))
        for d in bruta.get("linhas", [])
    )
    return Comparacao(str(bruta.get("base", "")), linhas)


def _violacoes(brutas: list[dict] | None) -> tuple[Violacao, ...] | None:
    if brutas is None:
        return None
    campos = ("codigo", "regra", "nivel", "detalhe", "trecho", "sugestao")
    return tuple(Violacao(*(str(b.get(campo, "")) for campo in campos)) for b in brutas)


class DecisoesFicticias:
    def __init__(self, agora: datetime) -> None:
        self._agora = agora
        self._vagas: dict[int, VagaEmDecisao] = {}
        self._brutas: dict[int, dict] = {}
        self._pdfs: dict[int, bytes] = {}
        self.aprovacoes: list[dict] = []
        self.rejeicoes: list[dict] = []
        self.auditoria: list[dict] = []

    @classmethod
    def de_dados(cls, dados: dict, agora: datetime) -> DecisoesFicticias:
        ficticias = cls(agora)
        for bruta in dados.get("aprovacoes", []):
            ficticias._incluir(bruta)
        return ficticias

    @classmethod
    def de_arquivo(cls, caminho: Path, agora: datetime) -> DecisoesFicticias:
        with Path(caminho).open(encoding="utf-8") as arquivo:
            return cls.de_dados(yaml.safe_load(arquivo) or {}, agora)

    def _incluir(self, bruta: dict) -> None:
        ident = bruta["id"]
        versoes = []
        for posicao, dados in enumerate(bruta["versoes"], start=1):
            pdf = pdf_ficticio(dados.get("texto_pdf", [bruta["titulo"]]))
            validacao = (
                bruta.get("validacao", VALIDACAO_LIMPA)
                if posicao == len(bruta["versoes"])
                else VALIDACAO_LIMPA
            )
            versoes.append(
                Versao(
                    id=dados["id"],
                    numero=dados["numero"],
                    familia=dados["familia"],
                    idioma=dados["idioma"],
                    origem=dados["origem"],
                    agente=dados.get("agente"),
                    hash_pdf=_sha(pdf),
                    validacao=validacao,
                )
            )
            self._pdfs[ident] = pdf
        self._brutas[ident] = bruta
        self._vagas[ident] = VagaEmDecisao(
            id=ident,
            titulo=bruta["titulo"],
            empresa=bruta.get("empresa"),
            fonte=bruta["fonte"],
            url=bruta["url"],
            nota=bruta.get("nota"),
            estado=bruta.get("estado", AGUARDANDO),
            justificativa=bruta.get("justificativa"),
            alertas=tuple(bruta.get("alertas", [])),
            versoes=tuple(versoes),
            aprovacao_expira_em=None,
            pedidos=(),
            pontuada=bruta.get("pontuada", True),
        )

    def listar(self) -> list[VagaNaFila]:
        estados = carregar("painel")["aprovacao"]["estados_na_fila"]
        na_fila = [
            VagaNaFila(
                id=vaga.id,
                titulo=vaga.titulo,
                empresa=vaga.empresa,
                fonte=vaga.fonte,
                nota=vaga.nota,
                estado=vaga.estado,
                numero=vaga.versoes[-1].numero,
                familia=vaga.versoes[-1].familia,
                idioma=vaga.versoes[-1].idioma,
                agente=vaga.versoes[-1].agente,
                aprovacao_valida=vaga.aprovacao_valida,
                adiada=Pedido(ACAO_ADIAR, vaga.versoes[-1].id, "") in vaga.pedidos,
                alertas=vaga.alertas,
                validacao=vaga.versoes[-1].validacao,
                pontuada=vaga.pontuada,
            )
            for vaga in self._vagas.values()
            if vaga.estado in estados
        ]
        return sorted(na_fila, key=lambda v: (v.nota or 0, v.id), reverse=True)

    def vaga(self, vaga_id: int) -> VagaEmDecisao | None:
        return self._vagas.get(vaga_id)

    def _exigir(self, vaga_id: int, versao_id: int, estados: tuple[str, ...]) -> VagaEmDecisao:
        vaga = self._vagas[vaga_id]
        if vaga.versoes[-1].id != versao_id:
            raise DecisaoDeVagaRecusada("versao_mudou")
        if vaga.estado not in estados:
            raise DecisaoDeVagaRecusada("fora_da_fila")
        if vaga.aprovacao_valida:
            raise DecisaoDeVagaRecusada("ja_aprovada")
        return vaga

    def aprovar(
        self, vaga_id: int, versao_id: int, hash_pdf: bytes, expira_em: datetime, registro: dict
    ) -> int:
        vaga = self._exigir(vaga_id, versao_id, (AGUARDANDO, APROVADA))
        if vaga.versoes[-1].hash_pdf != hash_pdf:
            raise DecisaoDeVagaRecusada("versao_mudou")
        self.aprovacoes.append(
            {
                "vaga_id": vaga_id,
                "versao_id": versao_id,
                "hash_aprovado": hash_pdf,
                "expira_em": expira_em,
            }
        )
        self._vagas[vaga_id] = replace(vaga, estado=APROVADA, aprovacao_expira_em=expira_em)
        self._gravar(vaga_id, ACAO_APROVAR, registro)
        return len(self.aprovacoes)

    def rejeitar(self, vaga_id: int, versao_id: int, motivo: str, registro: dict) -> None:
        vaga = self._exigir(vaga_id, versao_id, (AGUARDANDO, APROVADA))
        self.rejeicoes.append({"vaga_id": vaga_id, "versao_id": versao_id, "motivo": motivo})
        self._vagas[vaga_id] = replace(vaga, estado=REJEITADA)
        self._gravar(vaga_id, ACAO_REJEITAR, registro)

    def registrar(
        self, vaga_id: int, acao: str, registro: dict, maximo: int | None = None
    ) -> bool:
        vaga = self._vagas[vaga_id]
        if vaga.aprovacao_valida:
            raise DecisaoDeVagaRecusada("ja_aprovada")
        self._exigir(vaga_id, registro["versao_id"], (AGUARDANDO,))
        pedido = Pedido(acao, registro["versao_id"], str(registro.get("motivo", "")))
        if pedido in vaga.pedidos:
            return False
        if maximo is not None and sum(p.acao == acao for p in vaga.pedidos) >= maximo:
            raise DecisaoDeVagaRecusada("refacoes_esgotadas")
        self._gravar(vaga_id, acao, registro)
        return True

    def _gravar(self, vaga_id: int, acao: str, registro: dict) -> None:
        vaga = self._vagas[vaga_id]
        pedido = Pedido(acao, registro["versao_id"], str(registro.get("motivo", "")))
        self.auditoria.append({"vaga_id": vaga_id, "acao": acao, "depois": registro})
        self._vagas[vaga_id] = replace(vaga, pedidos=(*vaga.pedidos, pedido))

    def ler(self, vaga_id: int, atual: Versao, anterior: Versao | None) -> Material:
        bruta = self._brutas[vaga_id]
        pdf = self.pdf_da_vaga(vaga_id)
        tentativas = tuple(
            ResumoDeTentativa(
                numero=t["numero"],
                aprovado=t.get("aprovado"),
                bloqueios=tuple(t.get("bloqueios", [])),
                custo_usd=str(t.get("custo_usd", "0")),
            )
            for t in bruta.get("tentativas", [])
        )
        return Material(
            pdf_sha256=_sha(pdf).hex() if pdf is not None else None,
            violacoes=_violacoes(bruta.get("violacoes", [])),
            diff_familia=_comparacao(bruta.get("diff_familia")),
            diff_anterior=_comparacao(bruta.get("diff_anterior")) if anterior else None,
            tentativas=tentativas,
        )

    def violacoes_da_vaga(self, vaga_id: int) -> tuple[Violacao, ...] | None:
        return _violacoes(self._brutas[vaga_id].get("violacoes", []))

    def refacoes(self, vaga_id: int) -> int:
        return int(self._brutas[vaga_id].get("refacoes", 0))

    def pdf_da_vaga(self, vaga_id: int) -> bytes | None:
        bruta = self._brutas.get(vaga_id)
        if bruta is None or bruta.get("pdf") == "ausente":
            return None
        return self._pdfs[vaga_id]

    def trocar_pdf(self, vaga_id: int, conteudo: bytes) -> None:
        self._pdfs[vaga_id] = conteudo

    def nova_versao(self, vaga_id: int, texto_pdf: list[str]) -> None:
        vaga = self._vagas[vaga_id]
        ultima = vaga.versoes[-1]
        pdf = pdf_ficticio(texto_pdf)
        nova = replace(ultima, id=ultima.id + 1, numero=ultima.numero + 1, hash_pdf=_sha(pdf))
        self._pdfs[vaga_id] = pdf
        self._vagas[vaga_id] = replace(
            vaga, versoes=(*vaga.versoes, nova), estado=AGUARDANDO, aprovacao_expira_em=None
        )
