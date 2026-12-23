from __future__ import annotations

import re
import unicodedata

from src.padroes.configuracao import ConfiguracaoPadroes
from src.validador.analise import Analise
from src.validador.configuracao import ConfiguracaoValidador
from src.validador.latex import corpo_do_tex
from src.validador.resultado import Nivel, Regra, Violacao
from src.validador.texto import ao_redor, normalizar, ocorrencias, palavras, plano, violacao
from src.validador.vocabulario import FIM_DE_FRASE

QUEBRA_DE_BLOCO = re.compile(
    r"\\item(?![A-Za-z])|\\section\*?|\\(?:begin|end)\s*\{[^{}]*\}|\n[ \t]*\n"
)
FIM_DE_PERIODO = re.compile(r"[.!?]+(?=\s|$)")


def _frases_do_corpo(corpo: str, config: ConfiguracaoValidador) -> list[str]:
    frases = []
    for parte in QUEBRA_DE_BLOCO.split(corpo):
        texto = unicodedata.normalize("NFKC", plano(parte, config))
        frases += [f.strip() for f in FIM_DE_FRASE.split(texto) if f.strip()]
    return frases


def _sequencia(termo: str) -> tuple[str, ...]:
    return tuple(p.forma for p in palavras(termo))


def achar_autoelogio(
    tex: str, config: ConfiguracaoValidador, padroes: ConfiguracaoPadroes
) -> list[Violacao]:
    termos: dict[tuple[str, ...], str] = {}
    for idioma in padroes.idiomas:
        for termo in padroes.autoelogio.termos_do_idioma(idioma):
            termos.setdefault(_sequencia(termo), termo)
    achados: dict[str, Violacao] = {}
    for frase in _frases_do_corpo(corpo_do_tex(tex, config), config):
        formas = palavras(frase)
        for sequencia, termo in termos.items():
            inicios = ocorrencias(formas, list(sequencia))
            if not inicios or termo in achados:
                continue
            fim = formas[inicios[0] + len(sequencia) - 1].fim
            achados[termo] = violacao(
                config,
                Regra.AUTOELOGIO,
                f"autoelogio: {termo}",
                ao_redor(frase, formas[inicios[0]].inicio, fim, config),
                "troque o adjetivo pelo que foi construido ou feito",
                evidencia="faltou: fato no lugar do adjetivo",
            )
    return list(achados.values())


def validar_autoelogio(analise: Analise, config: ConfiguracaoValidador) -> list[Violacao]:
    return achar_autoelogio(analise.documento.corpo, config, analise.contexto.padroes)


def _singular(forma: str) -> str:
    return forma.removesuffix("s")


def _ancoras(analise: Analise, config: ConfiguracaoValidador) -> tuple[set[str], list[list[str]]]:
    idioma = analise.contexto.idioma
    regras = config.conteudo.ancora_do_sobre
    textos, nomes, verbos = [], [], []
    for bloco in analise.contexto.blocos.blocos:
        if bloco.tipo == "sobre":
            continue
        textos += [
            por_idioma.get(idioma, "")
            for campo, por_idioma in bloco.imutavel.items()
            if campo in {"cargo", "empresa", "nome", "descricao"}
        ]
        nomes.append(bloco.imutavel.get("nome", {}).get(idioma, ""))
        textos.append(bloco.redacao.get(idioma, ""))
        for bullet in bloco.bullets:
            redacao = plano(bullet.redacao.get(idioma, ""), config)
            textos.append(redacao)
            verbos += redacao.split()[:1]
    fora = [
        *config.conteudo.idioma.marcadores[idioma],
        *regras.palavras_genericas[idioma],
        *analise.contexto.padroes.verbos_abertura_aceitos[idioma],
        *verbos,
    ]
    ignoradas = {_singular(normalizar(palavra)) for palavra in fora}
    soltas = set()
    for texto in textos:
        limpo = plano(texto, config)
        for achado in palavras(limpo):
            original = limpo[achado.inicio : achado.fim].removesuffix("s")
            sigla = original.isupper() and len(original) >= config.dados.vocabulario.sigla_min_chars
            forma = _singular(achado.forma)
            if (sigla or len(forma) >= regras.palavra_min_chars) and forma not in ignoradas:
                soltas.add(forma)
    inteiras = [item.tech for item in analise.inventario.techs]
    inteiras += [plano(nome, config) for nome in nomes if nome]
    return soltas, [[p.forma for p in palavras(texto)] for texto in inteiras]


def validar_ancora_do_sobre(analise: Analise, config: ConfiguracaoValidador) -> list[Violacao]:
    if analise.sobre is None:
        return []
    soltas, inteiras = _ancoras(analise, config)
    violacoes = []
    for frase in FIM_DE_PERIODO.split(plano(analise.sobre.conteudo, config)):
        formas = palavras(frase)
        if not formas or any(_singular(p.forma) in soltas for p in formas):
            continue
        if any(ocorrencias(formas, sequencia) for sequencia in inteiras):
            continue
        violacoes.append(
            violacao(
                config,
                Regra.SOBRE_SEM_ANCORA,
                "frase do sobre sem tecnologia, projeto ou dominio dos blocos",
                frase.strip(),
                "cite o que foi construido, com o projeto, a tecnologia ou a area dos blocos",
                Nivel.INDICIO,
                "faltou: tecnologia do inventario ou termo das experiencias e projetos",
            )
        )
    return violacoes


def validar_proporcao(analise: Analise, config: ConfiguracaoValidador) -> list[Violacao]:
    def tamanho(secao) -> int:
        return len(plano(secao.conteudo, config)) if secao else 0

    feito = tamanho(analise.experiencias) + tamanho(analise.projetos)
    resto = tamanho(analise.sobre) + tamanho(analise.formacao)
    minimo = analise.contexto.padroes.proporcao_feito_minima
    if not feito + resto or feito / (feito + resto) >= minimo:
        return []
    maior = max((analise.sobre, analise.formacao), key=tamanho)
    return [
        violacao(
            config,
            Regra.PROPORCAO,
            f"experiencias e projetos com {feito / (feito + resto):.0%} do texto, "
            f"minimo {minimo:.0%}",
            plano(maior.conteudo, config) if maior else "",
            "encurte o sobre e use o espaco para experiencias e projetos",
            Nivel.INDICIO,
            f"faltou: {feito} de {feito + resto} caracteres em experiencias e projetos",
        )
    ]
