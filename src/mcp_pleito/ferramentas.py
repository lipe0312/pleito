from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, SkipValidation, create_model

from src.config import carregar
from src.conteudo.decompor import ESCAPE
from src.conteudo.modelo import Bloco, Estrito
from src.gerador.configuracao import SlotListaTexto
from src.gerador.esquema import esquema_dos_slots
from src.gerador.resposta import itens_do_inventario
from src.gerador.slots import redacao_para_slot
from src.mcp_pleito.contexto import Contexto, vaga_visivel
from src.mcp_pleito.erros import ErroDaFerramenta, Falha, FerramentaNaoPermitida
from src.mcp_pleito.fonte import FiltroDeVagas, VagaLida
from src.mcp_pleito.privacidade import Mascara, trecho_dos_slots
from src.mcp_pleito.proposta import propor_curriculo

FERRAMENTAS_PERMITIDAS = (
    "listar_vagas",
    "ler_vaga",
    "ler_blocos",
    "ler_padroes",
    "ler_curriculo",
    "propor_curriculo",
)
MAIOR_ID = 2**63 - 1
NOTA_MAXIMA = 100
PRE_NOTA = "pre_nota"
NOTA_FINAL = "nota_final"


class Assunto(StrEnum):
    VAGA = "vaga"
    REGRAS = "regras"
    CURRICULO = "curriculo"


@dataclass(frozen=True, slots=True)
class Ferramenta:
    nome: str
    entrada: type[Estrito]
    executar: Callable[[Contexto, Mascara, Estrito], dict]
    assunto: Assunto = Assunto.CURRICULO
    escreve: bool = False


def _entrada(contexto: Contexto, ferramenta: str, **campos: tuple) -> type[Estrito]:
    descricoes = contexto.config.ferramentas[ferramenta].parametros
    if set(descricoes) != set(campos):
        raise ValueError(f"parametros de {ferramenta} diferentes dos descritos em config")
    return create_model(
        f"Entrada_{ferramenta}",
        __base__=Estrito,
        **{
            nome: (Annotated[tipo, Field(description=descricoes[nome])], padrao)
            for nome, (tipo, padrao) in campos.items()
        },
    )


def _alertas_conhecidos(alertas: Iterable[str]) -> list[str]:
    conhecidos = carregar("triagem")["pontuacao_final"]["alertas"]
    recebidos = set(alertas)
    return [alerta for alerta in conhecidos if alerta in recebidos]


def _motivo(contexto: Contexto, mascara: Mascara, vaga: VagaLida, pre_nota: bool) -> str:
    textos = contexto.config.textos
    if pre_nota:
        return textos.motivo_pre_nota
    maximo = contexto.config.limites.motivo_max_chars
    return mascara.nao_confiavel(vaga.justificativa, maximo) or textos.motivo_ausente


def _resumo_da_vaga(contexto: Contexto, mascara: Mascara, vaga: VagaLida) -> dict:
    regras = contexto.config.vagas
    limites = contexto.config.limites
    pre_nota = vaga.estado in regras.estados_com_pre_nota or not vaga.pontuada
    pais = vaga.pais if vaga.pais and regras.padrao_pais.search(vaga.pais) else None
    return {
        "vaga_id": vaga.id,
        "titulo": mascara.nao_confiavel(vaga.titulo, limites.titulo_max_chars),
        "empresa": mascara.nao_confiavel(vaga.empresa, limites.campo_max_chars),
        "local": mascara.nao_confiavel(vaga.local, limites.campo_max_chars),
        "pais": pais,
        "senioridade": vaga.senioridade,
        "modelo": vaga.modelo,
        "nota": vaga.nota,
        "tipo_de_nota": PRE_NOTA if pre_nota else NOTA_FINAL,
        "motivo": _motivo(contexto, mascara, vaga, pre_nota),
        "alertas": _alertas_conhecidos(vaga.alertas),
        "fonte": vaga.fonte,
        "link": mascara.link(vaga.url),
        "coletada_em": vaga.coletada_em.isoformat(),
    }


def _listar_vagas(contexto: Contexto, mascara: Mascara, entrada: Estrito) -> dict:
    limites = contexto.config.limites
    textos = contexto.config.textos
    filtro = FiltroDeVagas(
        dias=min(entrada.dias, limites.dias_max),
        limite=min(entrada.limite, limites.vagas_max),
        nota_minima=entrada.nota_minima,
    )
    lidas = contexto.fonte.vagas(filtro)
    vagas = lidas.vagas[: filtro.limite]
    resposta = {
        "dias": filtro.dias,
        "limite": filtro.limite,
        "nota_minima": filtro.nota_minima,
        "total": lidas.total,
        "aviso": mascara.fixo(textos.aviso),
        "vagas": [_resumo_da_vaga(contexto, mascara, vaga) for vaga in vagas],
    }
    if not vagas:
        resposta["mensagem"] = textos.sem_vagas.format(nota=filtro.nota_minima, dias=filtro.dias)
    return resposta


def _ler_vaga(contexto: Contexto, mascara: Mascara, entrada: Estrito) -> dict:
    limites = contexto.config.limites
    textos = contexto.config.textos
    vaga = vaga_visivel(contexto, entrada.vaga_id)
    descricao = mascara.nao_confiavel(vaga.descricao, limites.descricao_max_chars)
    resposta = {
        "aviso": mascara.fixo(textos.aviso),
        **_resumo_da_vaga(contexto, mascara, vaga),
        "descricao": descricao,
    }
    if descricao is None:
        resposta["mensagem"] = textos.sem_descricao
    return resposta


def _bloco_visivel(bloco: Bloco, idioma: str, campos: list[str]) -> dict:
    return {
        "id": bloco.id,
        "tipo": bloco.tipo,
        "fatos": {
            campo: ESCAPE.sub(r"\1", bloco.imutavel[campo][idioma])
            for campo in campos
            if campo in bloco.imutavel
        },
        "redacao": redacao_para_slot(bloco.redacao[idioma]) if bloco.redacao else None,
        "techs": bloco.techs,
        "bullets": [
            {
                "id": bullet.id,
                "redacao": redacao_para_slot(bullet.redacao[idioma]),
                "familias": bullet.familias,
            }
            for bullet in bloco.bullets
        ],
    }


def _ler_blocos(contexto: Contexto, mascara: Mascara, entrada: Estrito) -> dict:
    conteudo = contexto.fonte.conteudo()
    if conteudo is None:
        raise ErroDaFerramenta(Falha.CONTEUDO_AUSENTE)
    blocos, inventario = conteudo
    if entrada.idioma not in blocos.idiomas:
        raise ErroDaFerramenta(Falha.CONTEUDO_AUSENTE)
    campos = contexto.config.blocos.campos_dos_fatos
    return {
        "idioma": entrada.idioma,
        "blocos": [_bloco_visivel(bloco, entrada.idioma, campos) for bloco in blocos.blocos],
        "inventario": [item.tech for item in inventario.techs],
        **{
            nome: itens_do_inventario(inventario, declaracao.tipo_ancora)
            for nome, declaracao in contexto.gerador.slots.items()
            if isinstance(declaracao, SlotListaTexto)
        },
        "equivalencias": [equivalencia.model_dump() for equivalencia in inventario.equivalencias],
    }


def _ler_padroes(contexto: Contexto, mascara: Mascara, entrada: Estrito) -> dict:
    secoes = set(contexto.config.padroes.secoes)
    return {
        "familias": list(contexto.padroes.foco_sobre),
        "regras": contexto.padroes.model_dump(mode="json", include=secoes),
        "formato_dos_slots": esquema_dos_slots(contexto.gerador).model_json_schema(),
    }


def _so_campos(valor: object, campos: frozenset[str]) -> object:
    if isinstance(valor, dict):
        return {nome: _so_campos(filho, campos) for nome, filho in valor.items() if nome in campos}
    if isinstance(valor, list):
        return [_so_campos(item, campos) for item in valor]
    return valor


def _violacao_visivel(violacao: dict, contexto: Contexto, slots: dict) -> dict:
    codigo = str(violacao.get("codigo") or violacao.get("regra") or "")
    visivel = {
        "codigo": codigo,
        "regra": str(violacao.get("regra", "")),
        "nivel": str(violacao.get("nivel", "")),
        "explicacao": contexto.gerador.laco.retorno.regras.get(codigo),
    }
    if visivel["regra"] in contexto.config.curriculo.regras_com_trecho:
        visivel |= {nome: violacao.get(nome, "") for nome in ("detalhe", "sugestao")}
        visivel["trecho"] = trecho_dos_slots(str(violacao.get("trecho", "")), slots)
    return visivel


def _ler_curriculo(contexto: Contexto, mascara: Mascara, entrada: Estrito) -> dict:
    vaga = vaga_visivel(contexto, entrada.vaga_id)
    gravado = contexto.fonte.curriculo(vaga.id)
    if gravado is None:
        raise ErroDaFerramenta(Falha.CURRICULO_INEXISTENTE)
    campos = frozenset(contexto.config.curriculo.campos_dos_slots)
    nomes = list(contexto.gerador.slots)
    return {
        "vaga_id": vaga.id,
        "versao": gravado.versao,
        "total_de_versoes": gravado.total_de_versoes,
        "familia": gravado.familia,
        "idioma": gravado.idioma,
        "criada_em": gravado.criada_em,
        "slots": {
            nome: _so_campos(gravado.slots[nome], campos) for nome in nomes if nome in gravado.slots
        },
        "mudou": [
            {
                "slot": nome,
                "antes": _so_campos(gravado.diferencas[nome].get("antes"), campos),
                "depois": _so_campos(gravado.diferencas[nome].get("depois"), campos),
            }
            for nome in nomes
            if nome in gravado.diferencas
        ],
        "violacoes": [
            _violacao_visivel(violacao, contexto, gravado.slots) for violacao in gravado.violacoes
        ],
    }


def registrar(ferramentas: Iterable[Ferramenta]) -> dict[str, Ferramenta]:
    registradas: dict[str, Ferramenta] = {}
    for ferramenta in ferramentas:
        if ferramenta.nome not in FERRAMENTAS_PERMITIDAS or ferramenta.nome in registradas:
            raise FerramentaNaoPermitida(ferramenta.nome)
        registradas[ferramenta.nome] = ferramenta
    return registradas


def ferramentas_do_pleito(contexto: Contexto) -> dict[str, Ferramenta]:
    limites = contexto.config.limites
    corte = carregar("limites")["llm"]["pre_nota_minima_para_forte"]
    idiomas = contexto.padroes.idiomas
    inteiro = Annotated[int, Field(strict=True, ge=1)]
    identificador = Annotated[int, Field(strict=True, ge=1, le=MAIOR_ID)]
    nota = Annotated[int, Field(strict=True, ge=0, le=NOTA_MAXIMA)]
    return registrar(
        (
            Ferramenta(
                "listar_vagas",
                _entrada(
                    contexto,
                    "listar_vagas",
                    dias=(inteiro, limites.dias_padrao),
                    limite=(inteiro, limites.vagas_padrao),
                    nota_minima=(nota, corte),
                ),
                _listar_vagas,
                Assunto.VAGA,
            ),
            Ferramenta(
                "ler_vaga",
                _entrada(contexto, "ler_vaga", vaga_id=(identificador, ...)),
                _ler_vaga,
                Assunto.VAGA,
            ),
            Ferramenta(
                "ler_blocos",
                _entrada(contexto, "ler_blocos", idioma=(Literal[tuple(idiomas)], idiomas[0])),
                _ler_blocos,
            ),
            Ferramenta(
                "ler_padroes", _entrada(contexto, "ler_padroes"), _ler_padroes, Assunto.REGRAS
            ),
            Ferramenta(
                "ler_curriculo",
                _entrada(contexto, "ler_curriculo", vaga_id=(identificador, ...)),
                _ler_curriculo,
            ),
            Ferramenta(
                "propor_curriculo",
                _entrada(
                    contexto,
                    "propor_curriculo",
                    vaga_id=(identificador, ...),
                    familia=(Literal[tuple(contexto.padroes.foco_sobre)], ...),
                    idioma=(Literal[tuple(idiomas)], ...),
                    slots=(SkipValidation[esquema_dos_slots(contexto.gerador)], ...),
                ),
                propor_curriculo,
                escreve=True,
            ),
        )
    )
