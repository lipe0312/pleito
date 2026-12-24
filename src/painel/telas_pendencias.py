from __future__ import annotations

import hashlib
import hmac
from collections.abc import Callable

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response

from src.config import carregar
from src.painel.curriculos import TIPO_VAGA, RepositorioCurriculos
from src.painel.links import dominio_do_link
from src.painel.renderizar import HtmlSeguro, juntar, modelo, renderizar
from src.painel.telas import Contexto, montar_pagina, pagina_erro
from src.pendencias.leitura import (
    JA_RESOLVIDA,
    Material,
    RegistroRecusado,
    RepositorioMateriais,
)

PDF_OK = "ok"
PDF_AUSENTE = "sem_pdf"
PDF_DIFERENTE = "pdf_diferente"
SEM_APROVACAO = "sem_aprovacao"
NAO_ESPERA = "nao_espera"
STATUS_DO_PDF = {PDF_AUSENTE: 404, PDF_DIFERENTE: 409, SEM_APROVACAO: 409, NAO_ESPERA: 409}
ESTADO_APROVADA = "aprovada"


def impedimento(material: Material) -> str | None:
    if material.tem_candidatura:
        return "ja_aplicada"
    if material.estado_vaga != ESTADO_APROVADA:
        return "vaga_fora_de_aprovada"
    return None


def pdf_aprovado(material: Material, curriculos: RepositorioCurriculos) -> tuple[str, bytes]:
    if material.hash_aprovado is None:
        return NAO_ESPERA if impedimento(material) else SEM_APROVACAO, b""
    try:
        conteudo = curriculos.pdf(TIPO_VAGA, str(material.vaga_id))
    except (OSError, ValueError):
        conteudo = None
    if conteudo is None:
        return PDF_AUSENTE, b""
    if not hmac.compare_digest(hashlib.sha256(conteudo).digest(), material.hash_aprovado):
        return PDF_DIFERENTE, b""
    return PDF_OK, conteudo


def _link(url: str) -> HtmlSeguro:
    textos = carregar("pendencias")["textos"]
    dominio = dominio_do_link(url, carregar("painel")["link_de_vaga"]["esquemas"])
    if dominio is None:
        return renderizar(modelo("texto.html"), texto=textos["link_recusado"])
    return renderizar(
        modelo("pendencia_link.html"), url=url, texto=textos["ver_vaga"].format(dominio=dominio)
    )


def _curriculo(material: Material, situacao: str) -> HtmlSeguro:
    configuracao = carregar("pendencias")
    textos = configuracao["textos"]
    if situacao != PDF_OK:
        return renderizar(modelo("aviso_erro.html"), texto=textos[situacao])
    return renderizar(
        modelo("pendencia_pdf.html"),
        rota=f"{configuracao['rota']}/{material.id}/pdf",
        texto=textos["baixar_pdf"].format(nome=configuracao["pdf"]),
    )


def _respostas(material: Material) -> HtmlSeguro:
    textos = carregar("pendencias")["textos"]
    if not material.respostas:
        return renderizar(modelo("vazio.html"), texto=textos["sem_respostas"])
    itens = [
        renderizar(
            modelo("pendencia_resposta.html"),
            alvo=f"resposta-{resposta.id}",
            pergunta=resposta.pergunta,
            resposta=resposta.resposta,
            copiar=textos["copiar"],
            copiado=textos["copiado"],
            rotulo=textos["copiar"],
            falha=textos["falha_ao_copiar"],
        )
        for resposta in material.respostas
    ]
    return renderizar(modelo("lista.html"), itens=juntar(itens))

def _acoes(material: Material, situacao: str, erro: str = "") -> HtmlSeguro:
    configuracao = carregar("pendencias")
    textos = configuracao["textos"]["acoes"]
    rota = f"{configuracao['rota']}/{material.id}"
    visto = "" if material.aprovacao_id is None else str(material.aprovacao_id)
    if impedimento(material):
        aplicar = renderizar(modelo("texto.html"), texto=textos[impedimento(material)])
    elif situacao == PDF_OK:
        aplicar = renderizar(
            modelo("pendencia_aplicar.html"),
            resumo=textos["aplicar_resumo"],
            efeito=textos["aplicar_efeito"],
            rota=f"{rota}/aplicada",
            confirmar=textos["aplicar_confirmar"],
            aprovacao=visto,
        )
    else:
        aplicar = renderizar(modelo("texto.html"), texto=textos["aplicar_indisponivel"])
    return renderizar(
        modelo("pendencia_acoes.html"),
        aplicar=aplicar,
        aberto="open" if erro else "",
        foco="autofocus" if erro else "",
        aprovacao=visto,
        resumo=textos["descartar_resumo"],
        efeito=textos["descartar_efeito"],
        rota=f"{rota}/descartar",
        rotulo_motivo=textos["motivo"],
        motivo_max=carregar("painel")["motivo_max_chars"],
        confirmar=textos["descartar_confirmar"],
        erro=renderizar(modelo("aviso_erro.html"), texto=erro) if erro else HtmlSeguro(""),
    )


def _resultado(texto: str, classe: str, status: int = 200) -> HTMLResponse:
    textos = carregar("pendencias")["textos"]
    fragmento = renderizar(
        modelo("pendencia_resultado.html"),
        classe=classe,
        texto=texto,
        rota_hoje="/hoje",
        voltar=textos["voltar"],
    )
    return HTMLResponse(fragmento, status_code=status)


def _recusa(chave: str) -> HTMLResponse:
    textos = carregar("pendencias")["textos"]["acoes"]
    return _resultado(textos[chave], "erro-form", 409)


def _chave_da_orientacao(material: Material, situacao: str) -> str:
    if impedimento(material):
        return "orientacao_sem_registro"
    return "orientacao" if situacao == PDF_OK else "orientacao_sem_pdf"


def pagina_pendencia(material: Material, situacao: str, contexto: Contexto) -> HtmlSeguro:
    textos = carregar("pendencias")["textos"]
    comum = carregar("painel")["textos"]["comum"]
    conteudo = renderizar(
        modelo("pendencia.html"),
        rota_hoje="/hoje",
        voltar=textos["voltar"],
        titulo=textos["titulo"],
        vaga=material.titulo,
        empresa=material.empresa or comum["sem_empresa"],
        orientacao=textos[_chave_da_orientacao(material, situacao)],
        rotulo_vaga=textos["vaga"],
        link=_link(material.url),
        rotulo_curriculo=textos["curriculo"],
        curriculo=_curriculo(material, situacao),
        rotulo_respostas=textos["respostas"],
        respostas=_respostas(material),
        rotulo_acoes=textos["acoes"]["titulo"],
        acoes=_acoes(material, situacao),
    )
    return montar_pagina(contexto, "hoje", textos["titulo"], conteudo)


def _nao_encontrada(contexto: Contexto) -> HTMLResponse:
    textos = carregar("pendencias")["textos"]["nao_encontrada"]
    conteudo = renderizar(modelo("erro.html"), titulo=textos["titulo"], corpo=textos["corpo"])
    return HTMLResponse(
        montar_pagina(contexto, "hoje", textos["titulo"], conteudo), status_code=404
    )


def registrar_rotas(
    aplicacao: FastAPI,
    materiais: RepositorioMateriais,
    curriculos: RepositorioCurriculos,
    contexto: Callable[[], Contexto],
    falhas_de_leitura: tuple,
    ler_campos: Callable,
    corpo_grande: type[Exception],
) -> None:
    rota = carregar("pendencias")["rota"]

    @aplicacao.get(rota + "/{ident}", response_class=HTMLResponse)
    def uma_pendencia(ident: int) -> HTMLResponse:
        atual = contexto()
        try:
            material = materiais.material(ident)
        except falhas_de_leitura:
            return HTMLResponse(pagina_erro(atual, "erro"), status_code=503)
        if material is None:
            return _nao_encontrada(atual)
        situacao, _ = pdf_aprovado(material, curriculos)
        return HTMLResponse(pagina_pendencia(material, situacao, atual))

    @aplicacao.get(rota + "/{ident}/pdf")
    def pdf_da_pendencia(ident: int) -> Response:
        atual = contexto()
        try:
            material = materiais.material(ident)
        except falhas_de_leitura:
            return HTMLResponse(pagina_erro(atual, "erro"), status_code=503)
        if material is None:
            return _nao_encontrada(atual)
        situacao, conteudo = pdf_aprovado(material, curriculos)
        if situacao != PDF_OK:
            texto = carregar("pendencias")["textos"][situacao]
            return PlainTextResponse(texto, status_code=STATUS_DO_PDF[situacao])
        nome = carregar("pendencias")["pdf"]
        return Response(
            conteudo,
            media_type=carregar("painel")["http"]["tipo_pdf"],
            headers={"Content-Disposition": f'attachment; filename="{nome}"'},
        )

    def aberta(ident: int) -> Material:
        try:
            material = materiais.material(ident)
        except falhas_de_leitura as erro:
            raise RegistroRecusado("indisponivel") from erro
        if material is None:
            raise RegistroRecusado(JA_RESOLVIDA)
        return material

    async def enviados(requisicao: Request) -> dict[str, str] | None:
        try:
            return await ler_campos(requisicao, carregar("painel")["corpo_max_bytes"])
        except corpo_grande:
            return None

    def grande_demais() -> PlainTextResponse:
        http = carregar("painel")["http"]
        return PlainTextResponse(
            http["mensagens"]["corpo_grande"], status_code=http["status_corpo_grande"]
        )

    def mudou(material: Material, campos: dict[str, str]) -> bool:
        atual = "" if material.aprovacao_id is None else str(material.aprovacao_id)
        return campos.get("aprovacao_id") != atual

    @aplicacao.post(rota + "/{ident}/aplicada", response_class=HTMLResponse)
    async def aplicada(ident: int, requisicao: Request) -> Response:
        textos = carregar("pendencias")["textos"]
        campos = await enviados(requisicao)
        if campos is None:
            return grande_demais()
        try:
            material = aberta(ident)
            if chave := impedimento(material):
                return _recusa(chave)
            if material.aprovacao_id is None:
                return _resultado(textos[SEM_APROVACAO], "erro-form", 409)
            if mudou(material, campos):
                return _recusa("curriculo_mudou")
            situacao, _ = pdf_aprovado(material, curriculos)
            if situacao != PDF_OK:
                return _resultado(textos[situacao], "erro-form", 409)
            materiais.marcar_aplicada(ident, material.aprovacao_id)
        except RegistroRecusado as erro:
            return _recusa(erro.chave)
        return _resultado(textos["acoes"]["aplicada"], "detalhe")

    @aplicacao.post(rota + "/{ident}/descartar", response_class=HTMLResponse)
    async def descartar(ident: int, requisicao: Request) -> Response:
        textos = carregar("pendencias")["textos"]["acoes"]
        campos = await enviados(requisicao)
        if campos is None:
            return grande_demais()
        motivo = campos.get("motivo", "").strip()
        maximo = carregar("painel")["motivo_max_chars"]
        try:
            material = aberta(ident)
            if mudou(material, campos):
                return _recusa("descarte_mudou")
            if not motivo or len(motivo) > maximo:
                chave = "motivo_longo" if motivo else "motivo_vazio"
                situacao, _ = pdf_aprovado(material, curriculos)
                erro = textos[chave].format(max=maximo)
                return HTMLResponse(_acoes(material, situacao, erro), status_code=422)
            materiais.descartar(ident, motivo)
        except RegistroRecusado as erro:
            return _recusa(erro.chave)
        return _resultado(textos["descartada"], "detalhe")
