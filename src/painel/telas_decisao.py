from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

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
    momento_local,
    montar_pagina,
    montar_selo,
)
from src.painel.telas_curriculos import _slot_do_diff, _violacao, secao

PAGINA = "aprovacoes"
VAZIO = HtmlSeguro("")
FOCO = HtmlSeguro(" autofocus")
FOCO_NO_BLOCO = HtmlSeguro(' tabindex="-1" autofocus')


@dataclass(frozen=True, slots=True)
class Erro:
    chave: str
    acao: str
    motivo: str


def _config() -> dict:
    return carregar("painel")["aprovacao"]


def _textos() -> dict:
    return carregar("painel")["textos"]["aprovacao"]


def quando(momento: datetime) -> str:
    return momento_local(momento).strftime(carregar("painel")["formato_data"])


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


def _sem_nota_final() -> str:
    return carregar("painel")["textos"]["hoje"]["motivo_pre_nota"]


def _selos_de_estado(estado: str, aprovacao_valida: bool, adiada: bool) -> list[HtmlSeguro]:
    textos = _textos()
    selos = []
    if estado == APROVADA and aprovacao_valida:
        selos.append(montar_selo("ok", textos["selo_aprovada"]))
    if adiada:
        selos.append(montar_selo("atencao", textos["selo_adiada"]))
    return selos


def _selos_de_alerta(alertas: tuple[str, ...]) -> list[HtmlSeguro]:
    conhecidos = carregar("painel")["alertas_da_vaga"]
    selos = []
    for codigo in alertas:
        alerta = conhecidos.get(codigo, {"rotulo": codigo, "classe": CLASSE_NEUTRA})
        selos.append(montar_selo(alerta["classe"], alerta["rotulo"]))
    return selos


def _item_da_fila(vaga: VagaNaFila) -> HtmlSeguro:
    selos = _selos_de_estado(vaga.estado, vaga.aprovacao_valida, vaga.adiada)
    if vaga.com_bloqueio:
        selos.append(montar_selo("erro", _textos()["selo"]["com_bloqueio"]))
    selos += _selos_de_alerta(vaga.alertas)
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
        classe_nota="final" if vaga.pontuada else "pre",
        rotulo_nota=_textos()["rotulo_nota" if vaga.pontuada else "rotulo_pre_nota"],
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
    embutido = renderizar(
        modelo("pdf_embutido.html"),
        origem=rota_do_pdf(aberta.vaga.id, aberta.atual.id),
        titulo=textos["titulo_pdf"].format(numero=aberta.atual.numero),
        abrir=textos["abrir_pdf"],
    )
    return renderizar(modelo("decisao_pdf.html"), pdf=embutido)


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


def _erro(chave: str, expira: str = "") -> str:
    valores = {
        "max": carregar("painel")["motivo_max_chars"],
        "maximo": configuracao_gerador().laco.refacoes_max,
        "expira": expira,
    }
    return _textos()["erros"][chave].format(**valores)


def _do_formulario(erro: Erro | None, acao: str) -> tuple[HtmlSeguro, HtmlSeguro, HtmlSeguro]:
    if erro is None or erro.acao != acao:
        return VAZIO, VAZIO, VAZIO
    mensagem = renderizar(modelo("decisao_erro_campo.html"), acao=acao, texto=_erro(erro.chave))
    descrito = renderizar(' aria-describedby="erro-{{acao}}"', acao=acao)
    return mensagem, descrito, FOCO


def _form_de_aprovar(aberta: VagaAberta, erro: Erro | None) -> HtmlSeguro:
    textos = _textos()
    if aberta.impedimento:
        return renderizar(modelo("decisao_erro.html"), texto=_erro(aberta.impedimento))
    mensagem, descrito, foco = _do_formulario(erro, "aprovar")
    return renderizar(
        modelo("decisao_aprovar.html"),
        rota=rota_da_acao(aberta.vaga.id, "aprovar"),
        versao_id=aberta.atual.id,
        hash_pdf=aberta.atual.hash_pdf.hex(),
        confirmacao=textos["confirmacao"].format(numero=aberta.atual.numero),
        descrito=descrito,
        foco=foco,
        erro=mensagem,
        aprovar=textos["aprovar"],
        efeito=textos["efeito_aprovar"].format(horas=_config()["validade_horas"]),
    )


def _form_de_motivo(
    aberta: VagaAberta,
    acao: str,
    maximo: int,
    classe: str,
    efeito: str,
    erro: Erro | None,
) -> HtmlSeguro:
    textos = _textos()
    mensagem, descrito, foco = _do_formulario(erro, acao)
    confirmacao = VAZIO
    if acao == "rejeitar":
        na_caixa = erro is not None and erro.chave == "sem_confirmacao_rejeitar"
        confirmacao = renderizar(
            modelo("decisao_confirmacao.html"),
            texto=textos["confirmacao_rejeitar"],
            descrito=descrito if na_caixa else VAZIO,
            foco=foco if na_caixa else VAZIO,
        )
        if na_caixa:
            descrito, foco = VAZIO, VAZIO
    return renderizar(
        modelo("decisao_motivo.html"),
        rota=rota_da_acao(aberta.vaga.id, acao),
        versao_id=aberta.atual.id,
        rotulo_motivo=textos[f"motivo_{acao}"],
        motivo_max=maximo,
        valor=erro.motivo if erro is not None and erro.acao == acao else "",
        descrito=descrito,
        foco=foco,
        confirmacao=confirmacao,
        erro=mensagem,
        classe=classe,
        botao=textos[acao],
        efeito=efeito,
    )


def _aviso(texto: str) -> HtmlSeguro:
    return renderizar(modelo("decisao_aviso.html"), texto=texto)


def _refazer(aberta: VagaAberta, erro: Erro | None) -> list[HtmlSeguro]:
    textos = _textos()
    maximo = configuracao_gerador().laco.refacoes_max
    pedidos = [
        _aviso(textos["pedido_anterior"].format(motivo=pedido.motivo))
        for pedido in aberta.vaga.pedidos
        if pedido.acao == ACAO_REFAZER and pedido.versao_id == aberta.atual.id
    ]
    if not aberta.refacoes_restantes:
        texto = textos["sem_refacoes"].format(maximo=maximo)
        if erro is not None and erro.chave == "refacoes_esgotadas":
            return [*pedidos, renderizar(modelo("decisao_alerta.html"), texto=texto)]
        return [*pedidos, _aviso(texto)]
    efeito = textos["efeito_refazer"].format(restantes=aberta.refacoes_restantes, maximo=maximo)
    formulario = _form_de_motivo(
        aberta,
        "refazer",
        configuracao_gerador().laco.motivo_max_chars,
        "botao--primario" if aberta.impedimento else "",
        efeito,
        erro,
    )
    return [*pedidos, formulario]


def _adiar(aberta: VagaAberta) -> HtmlSeguro:
    textos = _textos()
    return renderizar(
        modelo("decisao_adiar.html"),
        rota=rota_da_acao(aberta.vaga.id, "adiar"),
        versao_id=aberta.atual.id,
        adiar=textos["adiar"],
        efeito=textos["efeito_adiar"],
    )


def _rejeitar(aberta: VagaAberta, erro: Erro | None) -> HtmlSeguro:
    return _form_de_motivo(
        aberta,
        "rejeitar",
        carregar("painel")["motivo_max_chars"],
        "botao--perigo",
        _textos()["efeito_rejeitar"],
        erro,
    )


def bloco_de_decisao(aberta: VagaAberta, erro: Erro | None = None) -> HtmlSeguro:
    textos = _textos()
    if not aberta.pode_aprovar_ou_rejeitar:
        if aberta.vaga.aprovacao_expira_em and aberta.vaga.estado == APROVADA:
            expira = quando(aberta.vaga.aprovacao_expira_em)
            partes = [_vazio(textos["ja_aprovada"].format(expira=expira))]
        else:
            partes = [_vazio(textos["fora_da_fila"])]
    elif aberta.aprovacao_vencida:
        partes = [
            _aviso(textos["aprovacao_vencida"]),
            _form_de_aprovar(aberta, erro),
            _rejeitar(aberta, erro),
        ]
    else:
        partes = [
            _form_de_aprovar(aberta, erro),
            *_refazer(aberta, erro),
            _adiar(aberta),
            _rejeitar(aberta, erro),
        ]
    conteudo = juntar(partes)
    if erro is not None and 'role="alert"' not in conteudo:
        conteudo = juntar(
            [renderizar(modelo("decisao_alerta.html"), texto=_erro(erro.chave)), conteudo]
        )
    return renderizar(modelo("decisao_bloco.html"), conteudo=conteudo)


def bloco_feito(vaga_id: int, texto: str, aviso: str | None) -> HtmlSeguro:
    textos = _textos()
    adiante = _aviso(textos["avisos"][aviso]) if aviso else VAZIO
    return renderizar(
        modelo("decisao_feita.html"),
        foco=FOCO_NO_BLOCO,
        texto=texto,
        aviso=adiante,
        rota=_config()["rota"],
        link=textos["voltar"],
    )


def bloco_recusado(vaga_id: int, chave: str, expira: str = "") -> HtmlSeguro:
    textos = _textos()
    para_a_fila = chave in _config()["erros_que_voltam_para_a_fila"]
    return renderizar(
        modelo("decisao_recusada.html"),
        foco=FOCO_NO_BLOCO,
        texto=_erro(chave, expira),
        rota=_config()["rota"] if para_a_fila else rota_da_vaga(vaga_id),
        link=textos["voltar" if para_a_fila else "recarregar"],
    )


def pagina_vaga(aberta: VagaAberta, contexto: Contexto) -> HtmlSeguro:
    textos = _textos()
    vaga, atual = aberta.vaga, aberta.atual
    adiada = aberta.adiada and aberta.aguarda_decisao
    selos = _selos_de_estado(vaga.estado, vaga.aprovacao_valida, adiada)
    selos.append(
        montar_selo(CLASSE_NEUTRA, _meta_da_versao(atual.numero, atual.familia, atual.idioma))
    )
    selos.append(montar_selo(CLASSE_NEUTRA, _origem(atual.origem, atual.agente)))
    if aberta.impedimento:
        selos.append(montar_selo("erro", textos["selo"][aberta.impedimento]))
    selos += _selos_de_alerta(vaga.alertas)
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
    nota = textos["nota" if vaga.pontuada else "pre_nota"].format(nota=_nota(vaga.nota))
    sem_motivo = carregar("painel")["textos"]["hoje"]["sem_motivo"]
    justificativa = vaga.justificativa or sem_motivo if vaga.pontuada else _sem_nota_final()
    conteudo = renderizar(
        modelo("decisao_vaga.html"),
        rota_lista=_config()["rota"],
        voltar=textos["voltar"],
        titulo=vaga.titulo,
        meta=juntar_meta(_empresa(vaga.empresa), vaga.fonte, nota),
        link=_link_da_vaga(vaga.url),
        selos=juntar(selos),
        justificativa=justificativa,
        ir_para_decisao=textos["ir_para_decisao"],
        secoes=secoes,
    )
    return montar_pagina(contexto, PAGINA, vaga.titulo, conteudo)
