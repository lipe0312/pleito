from __future__ import annotations

from collections.abc import Awaitable, Callable

import psycopg
import yaml
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from starlette.concurrency import run_in_threadpool

from src.config import carregar
from src.db.conexao import ConfiguracaoBancoInvalida
from src.painel import decisoes, telas_decisao
from src.painel.decisoes import (
    DecisaoDeVagaRecusada,
    FontesDeDecisao,
    abrir_vaga,
    fila_de_decisao,
    motivo_limpo,
)
from src.painel.telas import Contexto, pagina_erro

FALHAS_DE_BANCO = (psycopg.Error, ConfiguracaoBancoInvalida)
FALHAS_DE_ARQUIVO = (OSError, ValueError, KeyError, TypeError, yaml.YAMLError)
ACOES = ("aprovar", "rejeitar", "refazer", "adiar")

LerFormulario = Callable[[Request], Awaitable[dict[str, str] | Response]]


def registrar_rotas_de_decisao(
    aplicacao: FastAPI,
    fontes: FontesDeDecisao,
    contexto: Callable[[], Contexto],
    ler_formulario: LerFormulario,
) -> None:
    configuracao = carregar("painel")
    rota = configuracao["aprovacao"]["rota"]
    status = configuracao["aprovacao"]["status"]
    textos = configuracao["textos"]["aprovacao"]
    mensagens = configuracao["http"]["mensagens"]

    def pagina(montar: Callable[[Contexto], str]) -> HTMLResponse:
        atual = contexto()
        try:
            return HTMLResponse(montar(atual))
        except FALHAS_DE_BANCO:
            return HTMLResponse(pagina_erro(atual, "erro"), status_code=503)
        except FALHAS_DE_ARQUIVO:
            return HTMLResponse(pagina_erro(atual, "erro_dados"), status_code=503)

    def recusar(vaga_id: int, chave: str, acao: str, campos: dict[str, str]) -> HTMLResponse:
        expira = ""
        if chave in configuracao["aprovacao"]["erros_que_mantem_o_formulario"]:
            aberta = abrir_vaga(fontes, vaga_id)
            if aberta is not None and str(aberta.atual.id) == campos.get("versao_id"):
                erro = telas_decisao.Erro(chave, acao, motivo_limpo(campos.get("motivo", "")))
                corpo = telas_decisao.bloco_de_decisao(aberta, erro)
                return HTMLResponse(corpo, status_code=status[chave])
            chave = "versao_mudou"
        elif chave == "ja_aprovada":
            aberta = abrir_vaga(fontes, vaga_id)
            if aberta is not None and aberta.vaga.aprovacao_expira_em:
                expira = telas_decisao.quando(aberta.vaga.aprovacao_expira_em)
            else:
                chave = "estado_mudou"
        corpo = telas_decisao.bloco_recusado(vaga_id, chave, expira)
        return HTMLResponse(corpo, status_code=status[chave])

    def executar(vaga_id: int, acao: str, campos: dict[str, str]) -> tuple[str, str | None]:
        agora = contexto().agora
        quando = telas_decisao.quando(agora)
        por = configuracao["aprovador"]
        versao = campos.get("versao_id", "")
        motivo = campos.get("motivo", "")
        confirmado = campos.get("confirmo") == "sim"
        feito = textos["feito"][acao]
        aviso, expira = None, ""
        if acao == "aprovar":
            feita, aviso = decisoes.aprovar_vaga(
                fontes,
                vaga_id,
                versao,
                campos.get("hash_pdf", ""),
                confirmado,
                por,
                agora,
            )
            expira = telas_decisao.quando(feita.expira_em)
        elif acao == "rejeitar":
            motivo = decisoes.rejeitar_vaga(fontes, vaga_id, versao, motivo, confirmado, por)
        elif acao == "refazer":
            motivo, aviso = decisoes.refazer_vaga(fontes, vaga_id, versao, motivo, por)
        else:
            decisoes.adiar_vaga(fontes, vaga_id, versao, por)
        return feito.format(por=por, quando=quando, motivo=motivo, expira=expira), aviso

    def decidir(vaga_id: int, acao: str, campos: dict[str, str]) -> HTMLResponse:
        try:
            try:
                texto, aviso = executar(vaga_id, acao, campos)
            except DecisaoDeVagaRecusada as erro:
                return recusar(vaga_id, erro.chave, acao, campos)
        except FALHAS_DE_BANCO:
            corpo = telas_decisao.bloco_recusado(vaga_id, "falha_banco")
            return HTMLResponse(corpo, status_code=status["falha_banco"])
        except FALHAS_DE_ARQUIVO:
            corpo = telas_decisao.bloco_recusado(vaga_id, "falha_dados")
            return HTMLResponse(corpo, status_code=status["falha_dados"])
        return HTMLResponse(telas_decisao.bloco_feito(vaga_id, texto, aviso))

    @aplicacao.get(rota, response_class=HTMLResponse)
    def fila_de_aprovacao() -> HTMLResponse:
        return pagina(
            lambda atual: telas_decisao.pagina_fila(fila_de_decisao(fontes), atual)
        )

    @aplicacao.get(rota + "/{vaga_id:int}", response_class=HTMLResponse)
    def vaga_para_decidir(vaga_id: int) -> HTMLResponse:
        atual = contexto()
        try:
            aberta = abrir_vaga(fontes, vaga_id)
            if aberta is not None:
                return HTMLResponse(telas_decisao.pagina_vaga(aberta, atual))
        except FALHAS_DE_BANCO:
            return HTMLResponse(pagina_erro(atual, "erro"), status_code=503)
        except FALHAS_DE_ARQUIVO:
            return HTMLResponse(pagina_erro(atual, "erro_dados"), status_code=503)
        return HTMLResponse(pagina_erro(atual, "vaga_nao_encontrada"), status_code=404)

    @aplicacao.get(
        configuracao["pdf"]["prefixo_rota"] + "aprovacao/{vaga_id:int}/{versao_id:int}"
    )
    def pdf_da_decisao(vaga_id: int, versao_id: int) -> Response:
        try:
            aberta = abrir_vaga(fontes, vaga_id)
            if aberta is None or versao_id not in {v.id for v in aberta.vaga.versoes}:
                return PlainTextResponse(mensagens["pdf_nao_encontrado"], status_code=404)
            conteudo = fontes.material.pdf_da_vaga(vaga_id)
        except (*FALHAS_DE_BANCO, *FALHAS_DE_ARQUIVO):
            return PlainTextResponse(mensagens["pdf_indisponivel"], status_code=503)
        if conteudo is None:
            return PlainTextResponse(mensagens["pdf_nao_encontrado"], status_code=404)
        if versao_id != aberta.atual.id or not decisoes.pdf_e_da_versao(conteudo, aberta.atual):
            return PlainTextResponse(mensagens["pdf_de_outra_versao"], status_code=409)
        return Response(conteudo, media_type=configuracao["http"]["tipo_pdf"])

    @aplicacao.post(rota + "/{vaga_id:int}/{acao}", response_class=HTMLResponse)
    async def decidir_vaga(vaga_id: int, acao: str, requisicao: Request) -> Response:
        if acao not in ACOES:
            return PlainTextResponse(mensagens["acao_desconhecida"], status_code=404)
        campos = await ler_formulario(requisicao)
        if isinstance(campos, Response):
            return campos
        return await run_in_threadpool(decidir, vaga_id, acao, campos)
