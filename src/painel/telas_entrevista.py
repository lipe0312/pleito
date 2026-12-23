from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from src.calendar.agenda import FALHAS_DE_BANCO, SEM_BANCO, Agenda, ItemDaAgenda
from src.calendar.cliente import Estado
from src.calendar.eventos import (
    CompromissoDoEmail,
    Impedimento,
    Proposta,
    descricao_do_evento,
    titulo_do_evento,
)
from src.config import carregar
from src.painel.renderizar import HtmlSeguro, juntar, modelo, renderizar
from src.painel.telas import (
    CLASSE_NEUTRA,
    Contexto,
    juntar_meta,
    lista_ou_vazio,
    momento_local,
    montar_pagina,
    montar_selo,
    pagina_erro,
)
from src.painel.telas_curriculos import secao

ROTA = "/entrevistas"
CHAVE = "entrevistas"
INEXISTENTE = "inexistente"
VAZIO = HtmlSeguro("")


def _textos() -> dict:
    return carregar("calendar")["tela"]


def _linha(texto: str) -> HtmlSeguro:
    return renderizar(modelo("linha_entrevista.html"), texto=texto)


def _rotulada(rotulo: str, valor: str) -> HtmlSeguro:
    return renderizar(modelo("linha_origem.html"), rotulo=rotulo, valor=valor)


def _nome_do_fuso(fuso: str) -> str:
    return _textos()["nomes_de_fuso"].get(fuso, fuso)


def _quando(proposta: Proposta) -> str:
    textos = _textos()
    inicio, fim = proposta.inicio, proposta.fim
    return textos["quando"].format(
        dia=textos["dias_da_semana"][inicio.weekday()],
        data=inicio.strftime(carregar("painel")["formato_dia"]),
        inicio=inicio.strftime(textos["formato_hora"]),
        fim=fim.strftime(textos["formato_hora"]),
        fuso=_nome_do_fuso(proposta.fuso),
    )


def _detalhes(item: ItemDaAgenda, proposta: Proposta, agenda: Agenda) -> HtmlSeguro:
    textos = _textos()
    linhas = [_linha(_quando(proposta))]
    local = momento_local(proposta.inicio)
    if local.utcoffset() != proposta.inicio.utcoffset():
        quando = local.strftime(textos["formato_local"])
        linhas.append(_linha(textos["horario_local"].format(quando=quando)))
    if proposta.fuso_presumido:
        linhas.append(_linha(textos["fuso_presumido"].format(fuso=_nome_do_fuso(proposta.fuso))))
    if proposta.duracao_presumida:
        minutos = agenda.cfg.duracao_padrao_min
        linhas.append(_linha(textos["duracao_presumida"].format(minutos=minutos)))
    linhas += [
        _rotulada(textos["rotulo_titulo"], titulo_do_evento(item.compromisso, agenda.cfg)),
        _rotulada(textos["rotulo_descricao"], descricao_do_evento(item.compromisso, agenda.cfg)),
    ]
    return juntar(linhas)


def _acao(item: ItemDaAgenda, ligada: bool) -> HtmlSeguro:
    if isinstance(item.avaliacao, Impedimento) or item.estado is Estado.CRIADO:
        return VAZIO
    textos = _textos()
    botao = "botao_repetir" if item.estado is Estado.INCERTO else "botao_criar"
    return renderizar(
        modelo("acao_entrevista.html"),
        efeito=textos["efeito_criar" if ligada else "efeito_simulacao"],
        rota=f"{ROTA}/{item.compromisso.id}/calendar",
        botao=textos[botao if ligada else "botao_simular"],
    )


def _selo(item: ItemDaAgenda, ligada: bool) -> tuple[str, str] | None:
    selos = _textos()["selos"]
    if isinstance(item.avaliacao, Impedimento):
        chave = "impedido"
    elif item.estado is not None:
        chave = item.estado.value
    elif not ligada:
        chave = "simulacao"
    else:
        return None
    return selos[chave]["classe"], selos[chave]["rotulo"]


def _meta(compromisso: CompromissoDoEmail) -> str:
    textos = _textos()
    quando = momento_local(compromisso.recebido_em).strftime(textos["formato_local"])
    recebido = textos["recebido"].format(
        dominio=compromisso.dominio or textos["sem_dominio"], quando=quando
    )
    return juntar_meta(compromisso.empresa, recebido)


def item_entrevista(item: ItemDaAgenda, agenda: Agenda, resultado: str = "") -> HtmlSeguro:
    textos = _textos()
    ligada = agenda.ligada()
    selo = _selo(item, ligada)
    if isinstance(item.avaliacao, Impedimento):
        detalhes = _linha(textos["impedimentos"][item.avaliacao.value])
    else:
        detalhes = _detalhes(item, item.avaliacao, agenda)
    if not resultado and item.estado is not None:
        resultado = textos["estados"][item.estado.value]
    return renderizar(
        modelo("item_entrevista.html"),
        classe=selo[0] if selo else CLASSE_NEUTRA,
        id=item.compromisso.id,
        titulo=item.compromisso.vaga or textos["sem_vaga"],
        meta=_meta(item.compromisso),
        detalhes=detalhes,
        resultado=_aviso(resultado) if resultado else VAZIO,
        acao=_acao(item, ligada),
        selos=montar_selo(*selo) if selo else VAZIO,
    )


def _aviso(texto: str) -> HtmlSeguro:
    return renderizar(modelo("resultado_entrevista.html"), texto=texto)


def pagina_entrevistas(agenda: Agenda, contexto: Contexto) -> HtmlSeguro:
    textos = _textos()
    itens = agenda.itens(contexto.agora)
    proximas = sorted(
        (item for item in itens if isinstance(item.avaliacao, Proposta)),
        key=lambda item: (item.avaliacao.inicio, item.compromisso.id),
    )
    conferir = [item for item in itens if isinstance(item.avaliacao, Impedimento)]
    partes = [renderizar(modelo("titulo_pagina.html"), titulo=textos["titulo"])]
    if not itens:
        partes.append(renderizar(modelo("vazio.html"), texto=textos["vazio"]))
    else:
        lista = lista_ou_vazio(
            [item_entrevista(item, agenda) for item in proximas], textos["sem_proximas"]
        )
        partes.append(secao("proximas", textos["proximas"], lista, len(proximas)))
    if conferir:
        lista = lista_ou_vazio([item_entrevista(item, agenda) for item in conferir], "")
        partes.append(secao("conferir", textos["conferir"], lista, len(conferir)))
    return montar_pagina(contexto, CHAVE, textos["titulo"], juntar(partes))


def _so_aviso(identificador: int, chave: str) -> HtmlSeguro:
    textos = _textos()
    return renderizar(
        modelo("item_entrevista.html"),
        classe=textos["selos"]["impedido"]["classe"],
        id=identificador,
        titulo=textos["titulo"],
        meta="",
        detalhes=VAZIO,
        resultado=_aviso(textos["resultados"][chave]),
        acao=VAZIO,
        selos=VAZIO,
    )


def responder_ao_clique(agenda: Agenda, identificador: int, agora: datetime) -> HTMLResponse:
    textos = _textos()
    status = textos["status"]
    try:
        resposta = agenda.clicar(identificador, agora)
    except FALHAS_DE_BANCO:
        return HTMLResponse(_so_aviso(identificador, SEM_BANCO), status_code=status[SEM_BANCO])
    if resposta is None:
        corpo = _so_aviso(identificador, INEXISTENTE)
        return HTMLResponse(corpo, status_code=status[INEXISTENTE])
    texto = textos["resultados"].get(resposta.chave, "")
    corpo = item_entrevista(resposta.item, agenda, texto)
    return HTMLResponse(corpo, status_code=status.get(resposta.chave, 200))


def registrar_entrevistas(
    aplicacao: FastAPI, agenda: Agenda, contexto: Callable[[], Contexto]
) -> None:
    @aplicacao.get(ROTA, response_class=HTMLResponse)
    def entrevistas() -> HTMLResponse:
        atual = contexto()
        try:
            return HTMLResponse(pagina_entrevistas(agenda, atual))
        except FALHAS_DE_BANCO:
            return HTMLResponse(pagina_erro(atual), status_code=503)

    @aplicacao.post(ROTA + "/{identificador}/calendar", response_class=HTMLResponse)
    def criar_na_agenda(identificador: int) -> HTMLResponse:
        return responder_ao_clique(agenda, identificador, contexto().agora)
