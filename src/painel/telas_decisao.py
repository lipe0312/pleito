from __future__ import annotations

from src.config import carregar
from src.gerador.configuracao import configuracao_gerador
from src.painel.decisoes import (
    ACAO_REFAZER,
    APROVADA,
    Comparacao,
    ResumoDeTentativa,
    VagaAberta,
    VagaNaFila,
    Versao,
)
from src.painel.links import dominio_do_link
from src.painel.renderizar import HtmlSeguro, juntar, modelo, renderizar
from src.painel.telas import (
    CLASSE_NEUTRA,
    Contexto,
    juntar_meta,
    lista_ou_vazio,
    montar_pagina,
    montar_selo,
)
from src.painel.telas_curriculos import _slot_do_diff, _violacao, secao

PAGINA = "aprovacoes"
VAZIO = HtmlSeguro("")


def _config() -> dict:
    return carregar("painel")["aprovacao"]


def _textos() -> dict:
    return carregar("painel")["textos"]["aprovacao"]


def rota_da_vaga(vaga_id: int) -> str:
    return f"{_config()['rota']}/{vaga_id}"


def rota_da_acao(vaga_id: int, acao: str) -> str:
    return f"{rota_da_vaga(vaga_id)}/{acao}"


def rota_do_pdf(vaga_id: int, versao_id: int) -> str:
    return f"{carregar('painel')['pdf']['prefixo_rota']}aprovacao/{vaga_id}/{versao_id}"


def _cortar(texto: str) -> str:
    limite = carregar("painel")["texto_max_chars"]
    return texto if len(texto) <= limite else texto[: limite - 1].rstrip() + "…"


def _meta_da_versao(numero: int, familia: str, idioma: str) -> str:
    return _textos()["meta_versao"].format(numero=numero, familia=familia, idioma=idioma)


def _origem(origem: str, agente: str | None) -> str:
    return _textos()["origem"].get(origem, origem).format(agente=agente or "")


def _empresa(empresa: str | None) -> str:
    return empresa or carregar("painel")["textos"]["comum"]["sem_empresa"]


def _nota(nota: int | None) -> object:
    return _textos()["sem_nota"] if nota is None else nota


def _selos_de_estado(estado: str, aprovacao_valida: bool, adiada: bool) -> list[HtmlSeguro]:
    textos = _textos()
    selos = []
    if estado == APROVADA and aprovacao_valida:
        selos.append(montar_selo("ok", textos["selo_aprovada"]))
    if adiada:
        selos.append(montar_selo("atencao", textos["selo_adiada"]))
    return selos


def _item_da_fila(vaga: VagaNaFila) -> HtmlSeguro:
    selos = _selos_de_estado(vaga.estado, vaga.aprovacao_valida, vaga.adiada)
    if vaga.agente:
        selos.append(montar_selo(CLASSE_NEUTRA, _origem("agente", vaga.agente)))
    return renderizar(
        modelo("decisao_item.html"),
        classe=CLASSE_NEUTRA,
        rota=rota_da_vaga(vaga.id),
        titulo=_cortar(vaga.titulo),
        meta=juntar_meta(
            _cortar(_empresa(vaga.empresa)),
            _cortar(vaga.fonte),
            _meta_da_versao(vaga.numero, vaga.familia, vaga.idioma),
        ),
        selos=juntar(selos),
        nota=_nota(vaga.nota),
        rotulo_nota=_textos()["rotulo_nota"],
    )


def pagina_fila(vagas: list[VagaNaFila], contexto: Contexto) -> HtmlSeguro:
    textos = _textos()
    conteudo = juntar(
        [
            renderizar(modelo("titulo_pagina.html"), titulo=textos["titulo"]),
            secao(
                "fila",
                textos["fila"],
                lista_ou_vazio([_item_da_fila(v) for v in vagas], textos["sem_vagas"]),
                len(vagas),
            ),
        ]
    )
    return montar_pagina(contexto, PAGINA, textos["titulo"], conteudo)


def _link_da_vaga(url: str) -> HtmlSeguro:
    configuracao = carregar("painel")
    textos = configuracao["textos"]["hoje"]
    dominio = dominio_do_link(url, configuracao["link_de_vaga"]["esquemas"])
    if dominio is None:
        return renderizar("{{texto}}", texto=textos["link_recusado"])
    return renderizar(
        modelo("link_externo.html"), url=url, texto=textos["ver_vaga"].format(dominio=dominio)
    )


def _vazio(texto: str) -> HtmlSeguro:
    return renderizar(modelo("vazio.html"), texto=texto)


def _pdf(aberta: VagaAberta) -> HtmlSeguro:
    textos = _textos()
    if not aberta.pdf_confere:
        return _vazio(textos["pdf_indisponivel"])
    return renderizar(
        modelo("pdf_embutido.html"),
        origem=rota_do_pdf(aberta.vaga.id, aberta.atual.id),
        titulo=textos["titulo_pdf"].format(numero=aberta.atual.numero),
        abrir=textos["abrir_pdf"],
    )


def _diff(comparacao: Comparacao | None, base: str, sem_comparacao: str) -> HtmlSeguro:
    if comparacao is None:
        return _vazio(sem_comparacao)
    linha = renderizar(modelo("linha_base.html"), texto=base.format(base=comparacao.base))
    if not comparacao.linhas:
        return juntar([linha, _vazio(_textos()["sem_mudanca"])])
    itens = juntar([_slot_do_diff(d) for d in comparacao.linhas])
    return juntar([linha, renderizar(modelo("lista_diff.html"), itens=itens)])


def _regras(aberta: VagaAberta) -> HtmlSeguro:
    textos = carregar("painel")["textos"]["curriculo"]
    violacoes = aberta.material.violacoes
    if violacoes is None:
        return _vazio(_textos()["sem_regras"])
    return lista_ou_vazio([_violacao(v) for v in violacoes], textos["sem_violacoes"])


def _tentativa(tentativa: ResumoDeTentativa) -> HtmlSeguro:
    textos = _textos()
    if tentativa.aprovado is None:
        resultado, classe = textos["tentativa_sem_resultado"], CLASSE_NEUTRA
    elif tentativa.aprovado:
        resultado, classe = textos["tentativa_passou"], "ok"
    else:
        codigos = ", ".join(tentativa.bloqueios) or textos["sem_codigo"]
        resultado, classe = textos["tentativa_recusada"].format(codigos=codigos), "erro"
    return renderizar(
        modelo("decisao_registro.html"),
        classe=CLASSE_NEUTRA,
        titulo=textos["tentativa"].format(numero=tentativa.numero),
        meta=textos["custo"].format(valor=tentativa.custo_usd.replace(".", ",")),
        selos=montar_selo(classe, resultado),
    )


def _item_de_versao(versao: Versao) -> HtmlSeguro:
    return renderizar(
        modelo("decisao_registro.html"),
        classe=CLASSE_NEUTRA,
        titulo=_meta_da_versao(versao.numero, versao.familia, versao.idioma),
        meta=_origem(versao.origem, versao.agente),
        selos=VAZIO,
    )


def _erro(chave: str) -> str:
    maximo = carregar("painel")["motivo_max_chars"]
    return _textos()["erros"][chave].format(max=maximo)


def _form_de_aprovar(aberta: VagaAberta) -> HtmlSeguro:
    textos = _textos()
    if aberta.impedimento:
        return renderizar(modelo("decisao_erro.html"), texto=_erro(aberta.impedimento))
    return renderizar(
        modelo("decisao_aprovar.html"),
        rota=rota_da_acao(aberta.vaga.id, "aprovar"),
        versao_id=aberta.atual.id,
        hash_pdf=aberta.atual.hash_pdf.hex(),
        confirmacao=textos["confirmacao"].format(numero=aberta.atual.numero),
        aprovar=textos["aprovar"],
        efeito=textos["efeito_aprovar"].format(horas=_config()["validade_horas"]),
    )


def _form_de_motivo(
    aberta: VagaAberta, acao: str, maximo: int, classe: str, efeito: str
) -> HtmlSeguro:
    textos = _textos()
    return renderizar(
        modelo("decisao_motivo.html"),
        rota=rota_da_acao(aberta.vaga.id, acao),
        versao_id=aberta.atual.id,
        rotulo_motivo=textos[f"motivo_{acao}"],
        motivo_max=maximo,
        classe=classe,
        botao=textos[acao],
        efeito=efeito,
    )


def _aviso(texto: str) -> HtmlSeguro:
    return renderizar(modelo("decisao_aviso.html"), texto=texto)


def _refazer(aberta: VagaAberta) -> list[HtmlSeguro]:
    textos = _textos()
    maximo = configuracao_gerador().laco.refacoes_max
    pedidos = [
        _aviso(textos["pedido_anterior"].format(motivo=pedido.motivo))
        for pedido in aberta.vaga.pedidos
        if pedido.acao == ACAO_REFAZER and pedido.versao_id == aberta.atual.id
    ]
    if not aberta.refacoes_restantes:
        return [*pedidos, _aviso(textos["sem_refacoes"].format(maximo=maximo))]
    efeito = textos["efeito_refazer"].format(restantes=aberta.refacoes_restantes, maximo=maximo)
    formulario = _form_de_motivo(
        aberta, "refazer", configuracao_gerador().laco.motivo_max_chars, "", efeito
    )
    return [*pedidos, formulario]


def bloco_de_decisao(aberta: VagaAberta, erro: str | None = None) -> HtmlSeguro:
    textos = _textos()
    partes = [renderizar(modelo("decisao_erro.html"), texto=_erro(erro))] if erro else []
    if not aberta.pode_aprovar:
        chave = "ja_aprovada" if aberta.vaga.estado == APROVADA else "fora_da_fila"
        partes.append(_vazio(textos[chave]))
    elif not aberta.aguarda_decisao:
        partes += [_aviso(textos["aprovacao_vencida"]), _form_de_aprovar(aberta)]
    else:
        partes.append(_form_de_aprovar(aberta))
        partes += _refazer(aberta)
        partes.append(
            renderizar(
                modelo("decisao_adiar.html"),
                rota=rota_da_acao(aberta.vaga.id, "adiar"),
                versao_id=aberta.atual.id,
                adiar=textos["adiar"],
                efeito=textos["efeito_adiar"],
            )
        )
        partes.append(
            _form_de_motivo(
                aberta,
                "rejeitar",
                carregar("painel")["motivo_max_chars"],
                "botao--perigo",
                textos["efeito_rejeitar"],
            )
        )
    return renderizar(modelo("decisao_bloco.html"), conteudo=juntar(partes))


def bloco_feito(vaga_id: int, texto: str, aviso: str | None) -> HtmlSeguro:
    textos = _textos()
    adiante = _aviso(textos["avisos"][aviso]) if aviso else VAZIO
    return renderizar(
        modelo("decisao_feita.html"),
        texto=texto,
        aviso=adiante,
        rota=_config()["rota"],
        link=textos["voltar"],
    )


def bloco_recusado(vaga_id: int, chave: str) -> HtmlSeguro:
    return renderizar(
        modelo("decisao_recusada.html"),
        texto=_erro(chave),
        rota=rota_da_vaga(vaga_id),
        link=_textos()["recarregar"],
    )


def pagina_vaga(aberta: VagaAberta, contexto: Contexto) -> HtmlSeguro:
    configuracao = carregar("painel")
    textos = _textos()
    vaga, atual = aberta.vaga, aberta.atual
    selos = _selos_de_estado(vaga.estado, vaga.aprovacao_valida, False)
    selos.append(
        montar_selo(CLASSE_NEUTRA, _meta_da_versao(atual.numero, atual.familia, atual.idioma))
    )
    selos.append(montar_selo(CLASSE_NEUTRA, _origem(atual.origem, atual.agente)))
    if aberta.impedimento:
        selos.append(montar_selo("erro", textos["selo"][aberta.impedimento]))
    alertas = configuracao["alertas_da_vaga"]
    for codigo in vaga.alertas:
        alerta = alertas.get(codigo, {"rotulo": codigo, "classe": CLASSE_NEUTRA})
        selos.append(montar_selo(alerta["classe"], alerta["rotulo"]))
    sem_anterior = textos["sem_anterior"] if aberta.anterior is None else textos["sem_slots"]
    versoes = [_item_de_versao(v) for v in reversed(vaga.versoes)]
    secoes = juntar(
        [
            secao("pdf", textos["pdf"], _pdf(aberta)),
            secao(
                "familia",
                textos["diff_familia"],
                _diff(aberta.material.diff_familia, textos["base_familia"], textos["sem_familia"]),
            ),
            secao(
                "anterior",
                textos["diff_anterior"],
                _diff(aberta.material.diff_anterior, textos["base_anterior"], sem_anterior),
            ),
            secao("regras", textos["regras"], _regras(aberta)),
            secao(
                "tentativas",
                textos["tentativas"],
                lista_ou_vazio(
                    [_tentativa(t) for t in aberta.material.tentativas], textos["sem_tentativas"]
                ),
                len(aberta.material.tentativas),
            ),
            secao("versoes", textos["versoes"], lista_ou_vazio(versoes, ""), len(versoes)),
            secao("sua-decisao", textos["sua_decisao"], bloco_de_decisao(aberta)),
        ]
    )
    nota = textos["nota"].format(nota=_nota(vaga.nota))
    conteudo = renderizar(
        modelo("decisao_vaga.html"),
        rota_lista=_config()["rota"],
        voltar=textos["voltar"],
        titulo=vaga.titulo,
        meta=juntar_meta(_empresa(vaga.empresa), vaga.fonte, nota),
        link=_link_da_vaga(vaga.url),
        selos=juntar(selos),
        justificativa=vaga.justificativa or carregar("painel")["textos"]["hoje"]["sem_motivo"],
        ir_para_decisao=textos["ir_para_decisao"],
        secoes=secoes,
    )
    return montar_pagina(contexto, PAGINA, vaga.titulo, conteudo)
