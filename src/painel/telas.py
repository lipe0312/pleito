from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from src.config import carregar
from src.painel.links import dominio_do_link
from src.painel.renderizar import HtmlSeguro, juntar, modelo, renderizar
from src.painel.repositorio import (
    Candidatura,
    EventoDoDia,
    PendenciaAberta,
    RepositorioLeitura,
    UltimoEvento,
    VagaDoDia,
    VagasDoDia,
    corte_de_vaga_boa,
    intervalo_do_dia,
)

CLASSE_NEUTRA = "neutro"


@dataclass(frozen=True, slots=True)
class Contexto:
    csrf_cabecalho: str
    csrf_token: str
    ficticio: bool
    agora: datetime


def _fuso() -> ZoneInfo:
    return ZoneInfo(carregar("painel")["fuso"])


def momento_local(momento: datetime) -> datetime:
    return momento.astimezone(_fuso())


def montar_selo(classe: str, texto: str) -> HtmlSeguro:
    return renderizar(modelo("selo.html"), classe=classe, texto=texto)


def _tipo(tipo: str) -> tuple[str, str]:
    conhecido = carregar("painel")["tipos_evento"].get(tipo)
    if conhecido is None:
        return tipo, CLASSE_NEUTRA
    return conhecido["rotulo"], conhecido["classe"]


def lista_ou_vazio(itens: list[HtmlSeguro], texto_vazio: str) -> HtmlSeguro:
    if not itens:
        return renderizar(modelo("vazio.html"), texto=texto_vazio)
    return renderizar(modelo("lista.html"), itens=juntar(itens))


def juntar_meta(*partes: str | None) -> str:
    return " · ".join(parte for parte in partes if parte)


def montar_pagina(contexto: Contexto, atual: str, titulo: str, conteudo: HtmlSeguro) -> HtmlSeguro:
    configuracao = carregar("painel")
    textos = configuracao["textos"]
    navegacao = juntar(
        [
            renderizar(
                modelo("nav_item.html"),
                rota=item["rota"],
                rotulo=item["rotulo"],
                atual="page" if item["chave"] == atual else "false",
            )
            for item in configuracao["navegacao"]
        ]
    )
    aviso = (
        renderizar(modelo("aviso.html"), texto=textos["comum"]["ficticio"])
        if contexto.ficticio
        else HtmlSeguro("")
    )
    return renderizar(
        modelo("base.html"),
        titulo=titulo,
        htmx_config=json.dumps(configuracao["htmx"]),
        pagina=textos["pagina"],
        csrf_cabecalho=contexto.csrf_cabecalho,
        csrf_token=contexto.csrf_token,
        rotulo_navegacao=textos["comum"]["navegacao"],
        navegacao=navegacao,
        aviso=aviso,
        conteudo=conteudo,
    )


def _item_evento(evento: EventoDoDia) -> HtmlSeguro:
    configuracao = carregar("painel")
    comum = configuracao["textos"]["comum"]
    rotulo, classe = _tipo(evento.tipo)
    selos = [montar_selo(classe, rotulo)]
    if not evento.autenticado:
        selos.append(montar_selo("atencao", comum["nao_autenticado"]))
    if evento.fila and evento.fila != evento.tipo:
        fila_rotulo, fila_classe = _tipo(evento.fila)
        selos.append(montar_selo(fila_classe, fila_rotulo))
    momento = momento_local(evento.recebido_em)
    return renderizar(
        modelo("item_evento.html"),
        classe=classe,
        iso=momento.isoformat(),
        hora=momento.strftime(configuracao["formato_hora"]),
        titulo=evento.vaga or comum["sem_vaga"],
        meta=juntar_meta(evento.empresa, evento.remetente),
        selos=juntar(selos),
    )


def _item_pendencia(pendencia: PendenciaAberta) -> HtmlSeguro:
    configuracao = carregar("painel")
    momento = momento_local(pendencia.criada_em)
    material = carregar("pendencias")
    if pendencia.categoria == material["categoria"]:
        return renderizar(
            modelo("item_pendencia_material.html"),
            iso=momento.isoformat(),
            quando=momento.strftime(configuracao["formato_data"]),
            categoria=material["textos"]["rotulo"],
            detalhe=pendencia.detalhe,
            meta=juntar_meta(pendencia.vaga, pendencia.empresa),
            rota=f"{material['rota']}/{pendencia.id}",
            abrir=material["textos"]["abrir_material"],
        )
    return renderizar(
        modelo("item_pendencia.html"),
        iso=momento.isoformat(),
        quando=momento.strftime(configuracao["formato_data"]),
        categoria=pendencia.categoria,
        detalhe=pendencia.detalhe,
        meta=juntar_meta(pendencia.vaga, pendencia.empresa),
    )


def _cortar(texto: str) -> str:
    maximo = carregar("painel")["texto_max_chars"]
    if len(texto) <= maximo:
        return texto
    return texto[: maximo - 1] + "…"


def _link_da_vaga(url: str) -> HtmlSeguro:
    configuracao = carregar("painel")
    textos = configuracao["textos"]["hoje"]
    dominio = dominio_do_link(url, configuracao["link_de_vaga"]["esquemas"])
    if dominio is None:
        return renderizar(modelo("texto.html"), texto=textos["link_recusado"])
    return renderizar(
        modelo("link_externo.html"), url=url, texto=textos["ver_vaga"].format(dominio=dominio)
    )


def _fatos(vaga: VagaDoDia) -> str:
    configuracao = carregar("painel")
    fatos = configuracao["fatos_da_vaga"]
    textos = configuracao["textos"]
    return juntar_meta(
        vaga.empresa or textos["comum"]["sem_empresa"],
        fatos["senioridade"].get(vaga.senioridade, vaga.senioridade),
        fatos["modelo"].get(vaga.modelo, vaga.modelo),
        _cortar(vaga.local) if vaga.local else fatos["pais"].get(vaga.pais, vaga.pais),
        textos["hoje"]["empresa_alvo"] if vaga.alvo else None,
    )


def _alerta(codigo: str) -> tuple[str, str]:
    conhecido = carregar("painel")["alertas_da_vaga"].get(codigo)
    if conhecido is None:
        return codigo, CLASSE_NEUTRA
    return conhecido["rotulo"], conhecido["classe"]


def _motivo(vaga: VagaDoDia) -> str:
    textos = carregar("painel")["textos"]["hoje"]
    if not vaga.pontuada:
        return textos["motivo_pre_nota"]
    return vaga.justificativa or textos["sem_motivo"]


def _item_vaga(vaga: VagaDoDia) -> HtmlSeguro:
    textos = carregar("painel")["textos"]["hoje"]
    alertas = [_alerta(codigo) for codigo in vaga.alertas]
    classes = {classe for _, classe in alertas}
    destaque = next((c for c in ("erro", "atencao") if c in classes), CLASSE_NEUTRA)
    return renderizar(
        modelo("item_vaga.html"),
        classe=destaque,
        titulo=_cortar(vaga.titulo),
        meta=_fatos(vaga),
        fonte=textos["fonte"].format(fonte=_cortar(vaga.fonte)),
        link=_link_da_vaga(vaga.url),
        motivo=_motivo(vaga),
        selos=juntar([montar_selo(classe, rotulo) for rotulo, classe in alertas]),
        nota=vaga.nota,
        classe_nota="final" if vaga.pontuada else "pre",
        tipo_nota=textos["nota_final" if vaga.pontuada else "nota_pre"],
    )


def _lista_de_vagas(do_dia: VagasDoDia, ha_descartes: bool) -> HtmlSeguro:
    textos = carregar("painel")["textos"]["hoje"]
    itens = [_item_vaga(vaga) for vaga in do_dia.vagas]
    vazio = textos["sem_vagas"].format(corte=corte_de_vaga_boa())
    if ha_descartes:
        vazio = f"{vazio} {textos['ver_descartes']}"
    lista = lista_ou_vazio(itens, vazio)
    if do_dia.total <= len(itens):
        return lista
    aviso = textos["mais_vagas"].format(mostradas=len(itens), total=do_dia.total)
    return juntar([lista, renderizar(modelo("nota_de_lista.html"), texto=aviso)])


def _lista_de_descartes(descartes: dict[str, int]) -> HtmlSeguro:
    configuracao = carregar("painel")
    rotulos = configuracao["motivos_descarte"]
    itens = [
        renderizar(modelo("item_descarte.html"), motivo=rotulos.get(codigo, codigo), total=total)
        for codigo, total in descartes.items()
    ]
    return lista_ou_vazio(itens, configuracao["textos"]["hoje"]["sem_descartes"])


def pagina_hoje(repositorio: RepositorioLeitura, contexto: Contexto) -> HtmlSeguro:
    configuracao = carregar("painel")
    textos = configuracao["textos"]["hoje"]
    agora = momento_local(contexto.agora)
    inicio, fim = intervalo_do_dia(agora)
    do_dia = repositorio.vagas_do_dia(inicio, fim, configuracao["limite_vagas_dia"])
    descartes = repositorio.descartes_do_dia(inicio, fim)
    eventos = repositorio.eventos_do_dia(inicio, fim)
    pendencias = repositorio.pendencias_abertas()
    conteudo = renderizar(
        modelo("hoje.html"),
        titulo=textos["titulo"],
        dia=agora.strftime(configuracao["formato_dia"]),
        rotulo_vagas=textos["vagas"],
        total_vagas=do_dia.total,
        vagas=_lista_de_vagas(do_dia, bool(descartes)),
        rotulo_descartes=textos["descartes"],
        total_descartes=sum(descartes.values()),
        descartes=_lista_de_descartes(descartes),
        rotulo_eventos=textos["eventos"],
        total_eventos=len(eventos),
        eventos=lista_ou_vazio([_item_evento(e) for e in eventos], textos["sem_eventos"]),
        rotulo_pendencias=textos["pendencias"],
        total_pendencias=len(pendencias),
        pendencias=lista_ou_vazio(
            [_item_pendencia(p) for p in pendencias], textos["sem_pendencias"]
        ),
    )
    return montar_pagina(contexto, "hoje", textos["titulo"], conteudo)


def _ultimo_evento(ultimo: UltimoEvento | None) -> HtmlSeguro:
    configuracao = carregar("painel")
    textos = configuracao["textos"]["candidaturas"]
    if ultimo is None:
        return renderizar(modelo("sem_ultimo_evento.html"), texto=textos["sem_evento"])
    rotulo, classe = _tipo(ultimo.tipo)
    momento = momento_local(ultimo.recebido_em)
    return renderizar(
        modelo("ultimo_evento.html"),
        rotulo=textos["ultimo_evento"],
        selo=montar_selo(classe, rotulo),
        iso=momento.isoformat(),
        quando=momento.strftime(configuracao["formato_data"]),
        remetente=ultimo.remetente,
    )


def _item_candidatura(candidatura: Candidatura) -> HtmlSeguro:
    comum = carregar("painel")["textos"]["comum"]
    ultimo = candidatura.ultimo_evento
    classe = _tipo(ultimo.tipo)[1] if ultimo else CLASSE_NEUTRA
    return renderizar(
        modelo("item_candidatura.html"),
        classe=classe,
        titulo=candidatura.titulo,
        empresa=candidatura.empresa or comum["sem_empresa"],
        ultimo=_ultimo_evento(ultimo),
    )


def pagina_candidaturas(repositorio: RepositorioLeitura, contexto: Contexto) -> HtmlSeguro:
    configuracao = carregar("painel")
    textos = configuracao["textos"]["candidaturas"]
    etapas = configuracao["etapas_candidatura"]
    candidaturas = repositorio.candidaturas([etapa["estado"] for etapa in etapas])
    por_estado: dict[str, list[Candidatura]] = defaultdict(list)
    for candidatura in candidaturas:
        por_estado[candidatura.estado].append(candidatura)
    secoes = [
        renderizar(
            modelo("secao_etapa.html"),
            estado=etapa["estado"],
            rotulo=etapa["rotulo"],
            total=len(por_estado[etapa["estado"]]),
            itens=lista_ou_vazio([_item_candidatura(c) for c in por_estado[etapa["estado"]]], ""),
        )
        for etapa in etapas
        if por_estado[etapa["estado"]]
    ]
    corpo = (
        juntar(secoes)
        if secoes
        else renderizar(modelo("vazio.html"), texto=textos["vazio"])
    )
    conteudo = renderizar(modelo("candidaturas.html"), titulo=textos["titulo"], etapas=corpo)
    return montar_pagina(contexto, "candidaturas", textos["titulo"], conteudo)


def pagina_erro(contexto: Contexto, chave: str = "erro") -> HtmlSeguro:
    textos = carregar("painel")["textos"][chave]
    conteudo = renderizar(modelo("erro.html"), titulo=textos["titulo"], corpo=textos["corpo"])
    return montar_pagina(contexto, "", textos["titulo"], conteudo)
