from __future__ import annotations

import re
import unicodedata
from typing import NamedTuple

from src.padroes.configuracao import ConfiguracaoPadroes
from src.validador.analise import Analise
from src.validador.configuracao import ConfiguracaoValidador
from src.validador.latex import corpo_do_tex
from src.validador.resultado import Nivel, Regra, Violacao
from src.validador.texto import (
    Palavra,
    ao_redor,
    normalizar,
    ocorrencias,
    palavras,
    plano,
    violacao,
)
from src.validador.vocabulario import FIM_DE_FRASE

QUEBRA_DE_BLOCO = re.compile(
    r"\\item(?![A-Za-z])|\\section\*?\s*\{[^{}]*\}|\\(?:begin|end)\s*\{[^{}]*\}"
    r"|\\\\|\n[ \t]*\n"
)
FIM_DE_PERIODO = re.compile(r"[.!?]+(?=\s|$)")
SEPARADOR_DE_TRECHO = re.compile(r"[,:()]")

Termos = dict[tuple[str, ...], str]


class _Casado(NamedTuple):
    termo: str
    fim: int


def _frases_do_corpo(corpo: str, config: ConfiguracaoValidador) -> list[str]:
    frases = []
    for parte in QUEBRA_DE_BLOCO.split(corpo):
        texto = unicodedata.normalize("NFKC", plano(parte, config))
        frases += [f.strip() for f in FIM_DE_FRASE.split(texto) if f.strip()]
    return frases


def _sequencia(termo: str) -> tuple[str, ...]:
    return tuple(p.forma for p in palavras(termo))


def _termos(por_idioma: dict[str, list[str]]) -> Termos:
    termos: Termos = {}
    for lista in por_idioma.values():
        for termo in lista:
            termos.setdefault(_sequencia(termo), termo)
    return termos


class _Gramatica:
    def __init__(self, config: ConfiguracaoValidador, padroes: ConfiguracaoPadroes) -> None:
        lista = padroes.autoelogio
        regras = config.conteudo.autoelogio
        self.meio_max = regras.palavras_no_meio_max
        self.expressoes = _termos(lista.expressoes)
        self.pessoais = _termos(lista.pessoais)
        self.adjetivos = _termos(lista.qualidades) | self.pessoais
        self.pessoas = _termos(lista.pessoas)
        self.autorreferencia = _termos(lista.autorreferencia)
        self.intensificadores = _termos(lista.intensificadores)
        self.depois = _termos(lista.depois)
        self.puladas = _termos(regras.aberturas) | self.intensificadores
        self.conjuncoes = _termos(regras.conjuncoes)
        self.continuacoes = _termos(regras.continuacoes)
        self.conectores = _termos(regras.conectores)
        self.complemento = _termos(regras.complemento_do_nome)

    def casar(self, formas: list[Palavra], inicio: int, termos: Termos) -> _Casado | None:
        for sequencia in sorted(termos, key=len, reverse=True):
            fim = inicio + len(sequencia)
            if tuple(p.forma for p in formas[inicio:fim]) == sequencia:
                return _Casado(termos[sequencia], fim)
        return None

    def pular(self, formas: list[Palavra], inicio: int, termos: Termos) -> int:
        while achado := self.casar(formas, inicio, termos):
            inicio = achado.fim
        return inicio

    def ligado(self, formas: list[Palavra], fim: int, termos: Termos) -> _Casado | None:
        ligacao = self.casar(formas, fim, self.conjuncoes)
        if ligacao is None:
            return None
        return self.casar(formas, self.pular(formas, ligacao.fim, self.intensificadores), termos)

    def encerra(self, formas: list[Palavra], fim: int) -> bool:
        if fim == len(formas) or self.casar(formas, fim, self.continuacoes):
            return True
        ligacao = self.casar(formas, fim, self.conjuncoes)
        return bool(ligacao and self.adiante(formas, ligacao.fim, self.adjetivos | self.pessoas))

    def adiante(
        self,
        formas: list[Palavra],
        inicio: int,
        termos: Termos,
        livres: Termos | None = None,
    ) -> _Casado | None:
        meio = 0
        for posicao in range(inicio, len(formas)):
            achado = self.casar(formas, posicao, termos)
            if achado and self.encerra(formas, achado.fim):
                return achado
            if self.casar(formas, posicao, livres or {}):
                continue
            meio += 1
            if meio > self.meio_max or self.casar(
                formas, posicao, self.conectores | self.complemento
            ):
                break
        return None

    def qualidade_de(self, formas: list[Palavra], fim: int) -> _Casado | None:
        return self.adiante(formas, fim, self.adjetivos, self.complemento)

    def em_par(self, formas: list[Palavra], fim: int) -> bool:
        segundo = self.ligado(formas, fim, self.adjetivos)
        if segundo is None:
            return False
        return self.encerra(formas, segundo.fim) or bool(
            self.adiante(formas, segundo.fim, self.pessoas)
        )

    def abre_falando_de_alguem(self, formas: list[Palavra]) -> bool:
        inicio = self.pular(formas, 0, self.puladas)
        return bool(self.casar(formas, inicio, self.adjetivos | self.pessoas))

    def no_comeco(self, formas: list[Palavra], inicio: int, fecha_a_frase: bool) -> str | None:
        pessoa = self.casar(formas, inicio, self.pessoas)
        if pessoa and (depois := self.qualidade_de(formas, pessoa.fim)):
            return depois.termo
        adjetivo = self.casar(formas, inicio, self.adjetivos)
        if adjetivo is None:
            return None
        sozinho = fecha_a_frase and adjetivo.fim == len(formas)
        pessoal = self.casar(formas, inicio, self.pessoais)
        if (
            sozinho
            or (pessoal and self.encerra(formas, pessoal.fim))
            or self.em_par(formas, adjetivo.fim)
            or self.adiante(formas, adjetivo.fim, self.pessoas)
            or self.casar(formas, adjetivo.fim, self.depois)
        ):
            return adjetivo.termo
        return None

    def sobre_si(self, formas: list[Palavra]) -> list[str]:
        achados = []
        for posicao in range(len(formas)):
            if proprio := self.casar(formas, posicao, self.autorreferencia):
                inicio = self.pular(formas, proprio.fim, self.puladas)
                if adjetivo := self.casar(formas, inicio, self.adjetivos):
                    achados.append(adjetivo.termo)
                elif termo := self.no_comeco(formas, inicio, False):
                    achados.append(termo)
        return achados


def achar_autoelogio(
    tex: str, config: ConfiguracaoValidador, padroes: ConfiguracaoPadroes
) -> list[Violacao]:
    gramatica = _Gramatica(config, padroes)
    achados: dict[str, Violacao] = {}

    def anotar(termo: str, trecho: str) -> None:
        achados.setdefault(
            termo,
            violacao(
                config,
                Regra.AUTOELOGIO,
                f"autoelogio: {termo}",
                trecho,
                "troque o adjetivo pelo que foi construido ou feito",
                evidencia="faltou: fato no lugar do adjetivo",
            ),
        )

    for frase in _frases_do_corpo(corpo_do_tex(tex, config), config):
        formas = palavras(frase)
        for sequencia, termo in gramatica.expressoes.items():
            if inicios := ocorrencias(formas, list(sequencia)):
                fim = formas[inicios[0] + len(sequencia) - 1].fim
                anotar(termo, ao_redor(frase, formas[inicios[0]].inicio, fim, config))
        for termo in gramatica.sobre_si(formas):
            anotar(termo, frase)
        trechos = [t.strip() for t in SEPARADOR_DE_TRECHO.split(frase) if palavras(t)]
        for posicao, trecho in enumerate(trechos, 1):
            do_trecho = palavras(trecho)
            comeco = gramatica.pular(do_trecho, 0, gramatica.puladas)
            termos = gramatica.sobre_si(do_trecho)
            fecha_a_frase = posicao == len(trechos) and gramatica.abre_falando_de_alguem(
                palavras(trechos[0])
            )
            if termo := gramatica.no_comeco(do_trecho, comeco, fecha_a_frase):
                termos.append(termo)
            for termo in termos:
                anotar(termo, trecho)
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
