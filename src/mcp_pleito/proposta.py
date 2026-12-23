from __future__ import annotations

from src.conteudo.decompor import ESCAPE
from src.conteudo.modelo import Estrito
from src.gerador.configuracao import SlotEntradas
from src.mcp_pleito.contexto import Contexto, vaga_visivel
from src.mcp_pleito.erros import ErroDaFerramenta, Falha
from src.mcp_pleito.fonte import PropostaNegada, VersaoProposta
from src.mcp_pleito.privacidade import Mascara, trecho_dos_slots
from src.painel.curriculos import diferenca_de_slots

ACEITA = "aceita"
RECUSADA = "recusada"
CASAS_DA_NOTA = 2


def _orientacao(contexto: Contexto, codigo: str, sugestao: str = "") -> str:
    regras = contexto.config.proposta
    return regras.orientacoes.get(codigo) or sugestao or regras.orientacao_padrao


def _motivo_do_codigo(contexto: Contexto, mascara: Mascara, codigo: str, detalhe: str) -> dict:
    retorno = contexto.gerador.laco.retorno
    return {
        "codigo": codigo,
        "explicacao": retorno.regras.get(codigo)
        or contexto.config.proposta.explicacoes.get(codigo),
        "detalhe": mascara.nao_confiavel(detalhe, retorno.trecho_max_chars),
        "trecho": None,
        "o_que_falta": _orientacao(contexto, codigo),
    }


def _motivo_da_violacao(
    contexto: Contexto, mascara: Mascara, violacao: dict, slots: object
) -> dict:
    codigo = str(violacao["codigo"] or violacao["regra"])
    if violacao["regra"] not in contexto.config.proposta.regras_com_trecho:
        return _motivo_do_codigo(contexto, mascara, codigo, "")
    maximo = contexto.gerador.laco.retorno.trecho_max_chars
    return _motivo_do_codigo(contexto, mascara, codigo, violacao["detalhe"]) | {
        "trecho": mascara.nao_confiavel(trecho_dos_slots(violacao["trecho"], slots), maximo),
        "o_que_falta": _orientacao(contexto, codigo, violacao["sugestao"]),
    }


def _recusa(contexto: Contexto, mascara: Mascara, entrada: Estrito, negada: PropostaNegada) -> dict:
    maximo = contexto.gerador.laco.retorno.violacoes_max
    if negada.violacoes:
        motivos = [
            _motivo_da_violacao(contexto, mascara, violacao, entrada.slots)
            for violacao in negada.violacoes[:maximo]
        ]
    else:
        motivos = [
            _motivo_do_codigo(contexto, mascara, codigo, negada.detalhe)
            for codigo in negada.codigos
        ]
    return {
        "situacao": RECUSADA,
        "vaga_id": entrada.vaga_id,
        "aviso": mascara.fixo(contexto.config.textos.aviso_da_recusa),
        "total_de_motivos": len(negada.violacoes) or len(motivos),
        "motivos": motivos,
        "tentativas_restantes": negada.tentativas_restantes,
    }


def _nomes_dos_projetos(contexto: Contexto, idioma: str) -> dict[str, str]:
    conteudo = contexto.fonte.conteudo()
    if conteudo is None:
        return {}
    return {
        bloco.id: ESCAPE.sub(r"\1", bloco.imutavel["nome"][idioma])
        for bloco in conteudo[0].blocos
        if "nome" in bloco.imutavel
    }


def _projetos(contexto: Contexto, slots: dict) -> list[str]:
    return [
        entrada["bloco"]
        for nome, declaracao in contexto.gerador.slots.items()
        if isinstance(declaracao, SlotEntradas)
        and declaracao.tipo_bloco in contexto.gerador.ia.tipos_com_enfase
        for entrada in slots.get(nome, [])
    ]


def _projetos_trocados(contexto: Contexto, idioma: str, versao: VersaoProposta) -> dict:
    antes, depois = _projetos(contexto, versao.base), _projetos(contexto, versao.slots)
    nomes = _nomes_dos_projetos(contexto, idioma)

    def descrever(ids: list[str]) -> list[dict]:
        return [{"id": i, "nome": nomes.get(i, i)} for i in ids]

    return {
        "escolhidos": descrever(depois),
        "entraram": descrever([i for i in depois if i not in antes]),
        "sairam": descrever([i for i in antes if i not in depois]),
    }


def _aceite(contexto: Contexto, entrada: Estrito, versao: VersaoProposta) -> dict:
    textos = contexto.config.textos
    mensagem = textos.versao_repetida if versao.repetida else textos.versao_gravada
    return {
        "situacao": ACEITA,
        "vaga_id": entrada.vaga_id,
        "versao": versao.numero,
        "repetida": versao.repetida,
        "mensagem": mensagem.format(versao=versao.numero),
        "familia": entrada.familia,
        "idioma": entrada.idioma,
        "nota": None if versao.nota is None else round(versao.nota, CASAS_DA_NOTA),
        "projetos": _projetos_trocados(contexto, entrada.idioma, versao),
        "base": textos.base_do_diff,
        "mudou": [
            {"slot": linha.nome, "saiu": list(linha.saiu), "entrou": list(linha.entrou)}
            for linha in diferenca_de_slots(versao.base, versao.slots)
        ],
        "tentativas_restantes": versao.tentativas_restantes,
    }


def propor_curriculo(contexto: Contexto, mascara: Mascara, entrada: Estrito) -> dict:
    if not contexto.fonte.sistema_ativo():
        raise ErroDaFerramenta(Falha.SISTEMA_DESATIVADO)
    vaga = vaga_visivel(contexto, entrada.vaga_id)
    if vaga.estado not in contexto.config.proposta.estados:
        raise ErroDaFerramenta(Falha.VAGA_FECHADA)
    resultado = contexto.fonte.propor(vaga, entrada.familia, entrada.idioma, entrada.slots)
    if isinstance(resultado, PropostaNegada):
        return _recusa(contexto, mascara, entrada, resultado)
    return _aceite(contexto, entrada, resultado)
