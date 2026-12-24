from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Sequence
from urllib.parse import unquote, unquote_plus

from src.config import carregar
from src.conteudo.tecnologias import limpar_texto, texto_da_pagina
from src.mcp_pleito.configuracao import ConfiguracaoAgente
from src.mcp_pleito.fonte import Identidade
from src.padroes.configuracao import Marcacao
from src.painel.links import dominio_do_link

QUEBRA_DE_LINHA = "\n"
INICIO_DA_BUSCA = re.compile(r"[?#]")
ENTRE_PARAMETROS = re.compile(r"[?#&]")
SEPARADOR_DE_NOME = r"[\s.,_\-]+"
TAMANHO_DA_PARTICULA = 3
DIGITOS_FINAIS_DO_TELEFONE = 8
SEM_LETRA_NA_PONTA = re.compile(r"^\W+|\W+$")
LETRAS_LATINAS = range(0x00C0, 0x0250)


class TextoMarcado(str):
    __slots__ = ()


class LinkConferido(str):
    __slots__ = ()


def textos_de(valor: object) -> Iterator[str]:
    if isinstance(valor, str):
        yield valor
    elif isinstance(valor, dict):
        for filho in valor.values():
            yield from textos_de(filho)
    elif isinstance(valor, list):
        for filho in valor:
            yield from textos_de(filho)


def texto_visivel(texto: str, invisiveis: re.Pattern[str]) -> str:
    normalizado = invisiveis.sub("", unicodedata.normalize("NFKC", texto))
    saida = []
    for caractere in normalizado:
        categoria = unicodedata.category(caractere)
        if caractere == QUEBRA_DE_LINHA or not categoria.startswith("C"):
            saida.append(caractere)
        elif categoria != "Cf":
            saida.append(" ")
    return "".join(saida)


def _forma(palavra: str) -> str:
    return SEM_LETRA_NA_PONTA.sub("", palavra)


def trecho_dos_slots(trecho: str, slots: object) -> str:
    conhecidas = {_forma(palavra) for texto in textos_de(slots) for palavra in texto.split()} - {""}
    palavras = trecho.split()
    proprias = [i for i, palavra in enumerate(palavras) if _forma(palavra) in conhecidas]
    return " ".join(palavras[proprias[0] : proprias[-1] + 1]) if proprias else ""


def _sem_acento(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")


def _variantes_por_letra() -> dict[str, str]:
    variantes: dict[str, str] = {}
    for codigo in LETRAS_LATINAS:
        base = _sem_acento(chr(codigo)).lower()
        if len(base) == 1:
            variantes[base] = variantes.get(base, base) + chr(codigo)
    return variantes


VARIANTES = _variantes_por_letra()


def _letra(caractere: str) -> str:
    base = _sem_acento(caractere).lower()
    return f"[{VARIANTES[base]}]" if base in VARIANTES else re.escape(caractere)


def _formas(palavras: Iterable[str]) -> str:
    formas = {unicodedata.normalize("NFKC", palavra).lower() for palavra in palavras}
    ordenadas = sorted((forma for forma in formas if forma), key=lambda f: (-len(f), f))
    return "|".join("".join(_letra(c) for c in forma) for forma in ordenadas)


def _palavra_inteira(alternativas: str) -> str:
    return rf"(?<!\w)(?:{alternativas})(?!\w)"


def _padrao_do_nome(nome: str) -> str | None:
    palavras = unicodedata.normalize("NFKC", nome).split()
    if not palavras:
        return None
    fortes = [p for p in palavras if len(p) > TAMANHO_DA_PARTICULA]
    if len(fortes) < 2:
        fortes = palavras
    if len(palavras) == 1:
        return _palavra_inteira(_formas(palavras))
    forte = _formas(fortes)
    meio = rf"(?:{SEPARADOR_DE_NOME}(?:{_formas(palavras)}))*"
    return _palavra_inteira(rf"(?:{forte}){meio}{SEPARADOR_DE_NOME}(?:{forte})")


def _padrao_do_telefone(telefone: str | None) -> str | None:
    digitos = re.sub(r"\D", "", telefone or "")[-DIGITOS_FINAIS_DO_TELEFONE:]
    if len(digitos) < DIGITOS_FINAIS_DO_TELEFONE:
        return None
    return r"[^\w\n]{0,3}".join(digitos)


def _usuarios_publicos() -> list[str]:
    sincronizacao = carregar("conteudo")["sincronizacao"]
    return [sincronizacao["github"]["usuario"], *sincronizacao["portfolio"]["dominios"]]


def _padroes_da_identidade(identidade: Identidade | None) -> list[str]:
    padroes = [_palavra_inteira(_formas([usuario])) for usuario in _usuarios_publicos() if usuario]
    if identidade is None:
        return padroes
    pessoais = (
        _padrao_do_nome(identidade.nome),
        re.escape(identidade.email) if identidade.email else None,
        _padrao_do_telefone(identidade.telefone),
    )
    return padroes + [padrao for padrao in pessoais if padrao]


def _padroes_so_do_curriculo(identidade: Identidade | None) -> list[str]:
    if identidade is None:
        return []
    locais = [local for local in identidade.localizacoes if local.strip()]
    primeiro_nome = unicodedata.normalize("NFKC", identidade.nome).split()[:1]
    termos = [*locais, *primeiro_nome]
    return [_palavra_inteira(_formas(termos))] if termos else []


def _compilar(padroes: Iterable[str]) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(padrao, re.IGNORECASE) for padrao in padroes)


class Mascara:
    def __init__(
        self,
        config: ConfiguracaoAgente,
        marcacao: Marcacao,
        identidade: Identidade | None,
        texto_de_vaga: bool,
    ) -> None:
        regras = config.mascaras
        pessoais = _padroes_da_identidade(identidade)
        proibidos_no_link = [p.pattern for p in (*regras.email, *regras.perfil, *regras.caminho)]
        contato = [p.pattern for p in (*regras.telefone, *regras.endereco)]
        so_do_curriculo = [] if texto_de_vaga else [p.pattern for p in regras.url]
        if not texto_de_vaga:
            so_do_curriculo += _padroes_so_do_curriculo(identidade)
        self._limites = config.limites
        self._link = config.vagas.link
        self._neutro = regras.neutro
        self._marcacao = marcacao
        self._invisiveis = re.compile(regras.invisiveis.pattern)
        self._marca = re.compile(regras.marca.pattern, re.IGNORECASE)
        self._no_link = _compilar([*proibidos_no_link, *pessoais])
        self._contato = _compilar(contato)
        self._url = _compilar(p.pattern for p in (*regras.url, *regras.url_sem_esquema))
        self._id_na_busca = re.compile(self._link.parametro_de_id.pattern, re.IGNORECASE)
        self._identificador = re.compile(self._link.identificador.pattern, re.IGNORECASE)
        self._no_texto = _compilar([*proibidos_no_link, *contato, *pessoais, *so_do_curriculo])
        self.cortou = False

    def _visivel(self, texto: str) -> str:
        return texto_visivel(texto, self._invisiveis)

    def _decodificacoes(
        self, texto: str, decodificar: Callable[[str], str]
    ) -> tuple[str, ...] | None:
        formas = [texto]
        for _ in range(self._link.decodificacoes_max):
            formas.append(decodificar(formas[-1]))
            if formas[-1] == formas[-2]:
                return tuple(formas[1:])
        return None

    def _parametro_com_contato(self, parametro: str) -> bool:
        nome, _, valor = parametro.partition("=")
        if valor.isdecimal() and self._id_na_busca.search(nome):
            return False
        sem_id = self._identificador.sub("", parametro)
        return any(padrao.search(sem_id) for padrao in self._contato)

    def _contato_na_busca(self, url: str) -> bool:
        busca = INICIO_DA_BUSCA.split(url, maxsplit=1)[1:]
        if not busca:
            return False
        formas = self._decodificacoes(busca[0], unquote_plus)
        return formas is None or any(
            self._proibido_no_link(forma)
            or any(map(self._parametro_com_contato, ENTRE_PARAMETROS.split(forma)))
            for forma in map(self._visivel, formas)
        )

    def _proibido_no_link(self, aberto: str) -> bool:
        return any(padrao.search(aberto) for padrao in (self._marca, *self._no_link))

    def _url_com_contato(self, url: str) -> bool:
        formas = self._decodificacoes(url, unquote)
        return (
            formas is None
            or self._proibido_no_link(self._visivel(formas[-1]))
            or self._contato_na_busca(url)
        )

    def _url_sem_contato(self, achado: re.Match[str]) -> str:
        return self._neutro if self._url_com_contato(achado.group()) else achado.group()

    def _sem_contato(self, texto: str) -> str:
        for padrao in self._url:
            texto = padrao.sub(self._url_sem_contato, texto)
        for padrao in self._no_texto:
            texto = padrao.sub(self._neutro, texto)
        return texto

    def _sem_marca(self, texto: str) -> str:
        anterior = None
        while anterior != texto:
            anterior = texto
            texto = self._marca.sub(self._marcacao.neutro, texto)
        return texto

    def _cortar(self, texto: str, maximo: int) -> str:
        if len(texto) <= maximo:
            return texto
        self.cortou = True
        return texto[:maximo].rstrip()

    def nao_confiavel(self, bruto: str | None, maximo: int) -> TextoMarcado | None:
        cru = self._sem_marca(bruto or "")
        pagina, _ = texto_da_pagina(cru, len(cru))
        visivel = self._visivel(pagina)
        texto = self._sem_contato(self._sem_marca(limpar_texto(visivel, len(visivel))))
        texto = self._cortar(texto, maximo)
        if not texto:
            return None
        partes = (self._marcacao.abre, texto, self._marcacao.fecha)
        return TextoMarcado(QUEBRA_DE_LINHA.join(partes))

    def link(self, url: str) -> LinkConferido | None:
        if len(url) > self._limites.link_max_chars or not self._link.padrao.search(url):
            return None
        if dominio_do_link(url, self._link.esquemas) is None:
            return None
        return None if self._url_com_contato(url) else LinkConferido(url)

    def fixo(self, texto: str) -> TextoMarcado:
        return TextoMarcado(texto)

    def _varrer_lista(self, valores: Sequence[object]) -> list:
        if len(valores) > self._limites.lista_max:
            self.cortou = True
        return [self.varrer(valor) for valor in valores[: self._limites.lista_max]]

    def varrer(self, valor: object) -> object:
        if isinstance(valor, LinkConferido):
            return str(valor)
        if isinstance(valor, TextoMarcado):
            return self._sem_contato(self._visivel(valor))
        if isinstance(valor, str):
            limpo = self._sem_contato(self._sem_marca(self._visivel(valor)))
            return self._cortar(limpo, self._limites.texto_max_chars)
        if isinstance(valor, dict):
            return {str(chave): self.varrer(filho) for chave, filho in valor.items()}
        if isinstance(valor, (list, tuple)):
            return self._varrer_lista(valor)
        if valor is None or isinstance(valor, (bool, int, float)):
            return valor
        raise TypeError(type(valor).__name__)
