from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone, tzinfo
from functools import lru_cache
from zoneinfo import ZoneInfo

from src.config import carregar
from src.email.modelo import Email
from src.email.regras import normalizar
from src.email.remetente import dominio_de, plataforma_de

VAZIO = "\x00"
ORDINAL = r"(?:o|st|nd|rd|th)?"
LIGACAO_DE_DIAS = r"(?:a|e|ou|ate|to|and|or|-|–)"
ENDERECO_OU_LINK = re.compile(r"\S*(?:://|www\.|@)\S*")
DESLOCAMENTO = re.compile(r"\b(?:utc|gmt)\s?([+-])\s?(\d{1,2})(?::?(\d{2}))?(?!\d)")
DATA_ISO = re.compile(r"(?<![\d/.-])(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?!\d|[/.-]\d)")
DATA_NUMERICA = re.compile(
    r"(?<![\d/.-])(\d{1,2})(?:/(\d{1,2})(?:/(\d{4}|\d{2}))?|([.-])(\d{1,2})\4(\d{4}))(?!\d|[/.-]\d)"
)
SO_O_DIA = re.compile(r"\bdias?\s+(\d{1,2})\b")
DIAS_ANTES = re.compile(rf"(?<![:\d])\d{{1,2}}\s*{LIGACAO_DE_DIAS}\s*(?:o\s+|dia\s+)?$")
DIAS_DEPOIS = re.compile(r"^\s*(?:-|–|to|and|or)\s*\d{1,2}\b(?!\s*(?:[:/h]|[ap]\.?m\b))")
HORA = (
    r"(?P<h{0}>\d{{1,2}})(?:"
    r"(?::(?P<ma{0}>\d{{2}}))?\s?(?P<p{0}>[ap])\.?m\b\.?"
    r"|:(?P<mb{0}>\d{{2}})(?:\s?h(?:rs?|s)?\b)?(?:\s(?:da|de)\s(?P<ta{0}>manha|tarde|noite)\b)?"
    r"|\s?(?P<hh{0}>h)(?:rs?|s)?(?P<mc{0}>\d{{2}})?(?:min)?\b"
    r"(?:\s(?:da|de)\s(?P<tb{0}>manha|tarde|noite)\b)?"
    r"|(?<=\bas\s\d\d)\s(?P<ho{0}>horas)\b"
    r")(?!:?\d)"
)
INICIO_DE_HORA = r"(?<![\w:./-])"
SEPARADOR = r"\s*(?:-|–|ate\sas|ate|as|a|to|until|till)\s*"
INTERVALO = re.compile(INICIO_DE_HORA + HORA.format(1) + SEPARADOR + HORA.format(2))
INTERVALO_CURTO = re.compile(
    INICIO_DE_HORA + r"(?P<h1>\d{1,2})" + SEPARADOR + HORA.format(2)
)
HORA_SOLTA = re.compile(INICIO_DE_HORA + HORA.format(1))
FIM_DE_FRASE = re.compile(r"[.!?;]+(?=\s|$)|\n\s*\n")
QUANTIDADE = (
    r"(?:(?P<min{0}>\d{{2,3}})\s?-?\s?min\w*"
    r"|(?P<hor{0}>\d{{1,2}})\s?-?\s?h(?:oras?|ours?|rs?)?(?:\s?(?:e\s)?(?P<res{0}>\d{{2}})"
    r"(?:\s?min\w*)?)?)\b"
)
GAP_DO_GRUPO = 20
SEMANA_ANTES = 30


@dataclass(frozen=True, slots=True)
class Entrevista:
    inicio: datetime
    fuso: str
    fuso_presumido: bool
    fim: datetime | None = None
    duracao_min: int | None = None

    def dados(self) -> dict[str, object]:
        dados: dict[str, object] = {"inicio": self.inicio.isoformat()}
        if self.fim is not None:
            dados["fim"] = self.fim.isoformat()
        if self.duracao_min is not None:
            dados["duracao_min"] = self.duracao_min
        return dados | {"fuso": self.fuso, "fuso_presumido": self.fuso_presumido}


class SemDataSegura(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Hora:
    hora: int
    minuto: int


@dataclass(frozen=True, slots=True)
class Trecho:
    inicio: int
    fim: int
    achado: re.Match
    tipo: str


@dataclass(frozen=True, slots=True)
class Padroes:
    bruto: dict
    dia_mes: re.Pattern
    mes_dia: re.Pattern
    meses: dict[str, int]
    semana: dict[str, int]
    semana_antes: re.Pattern
    semana_depois: re.Pattern
    prazo_antes: re.Pattern
    prazo_colado: re.Pattern
    prazo_depois: re.Pattern
    relativa_antes: re.Pattern
    relativa_depois: re.Pattern
    cancelada: re.Pattern
    duracoes: tuple[re.Pattern, ...]
    autoria: tuple[re.Pattern, ...]


def _um_de(termos: Iterable[str]) -> str:
    return "|".join(re.escape(termo) for termo in sorted(termos, key=len, reverse=True))


def _por_nome(grupos: dict[int, list[str]]) -> dict[str, int]:
    return {nome: int(numero) for numero, nomes in grupos.items() for nome in nomes}


@lru_cache(maxsize=1)
def padroes() -> Padroes:
    bruto = carregar("entrevista")
    meses = _por_nome(bruto["meses"])
    semana = _por_nome(bruto["dias_da_semana"])
    mes, dia = _um_de(meses), _um_de(semana)
    prazo, duracao = bruto["prazo"], bruto["duracao"]
    relativas = _um_de(bruto["relativas"])
    enfeites = rf"(?:\W|\b(?:{_um_de(duracao['enfeites'])})\b){{0,8}}"
    return Padroes(
        bruto=bruto,
        dia_mes=re.compile(
            rf"(?<![\d/:.-])(\d{{1,2}}){ORDINAL}\s+(?:de\s+|of\s+)?({mes})\b\.?"
            r"(?:(?:\s+de\s+|,?\s+)(\d{4})\b)?"
        ),
        mes_dia=re.compile(
            rf"\b({mes})\b\.?\s+(\d{{1,2}}){ORDINAL}\b(?![:/\d])(?:,?\s+(\d{{4}})\b)?"
        ),
        meses=meses,
        semana=semana,
        semana_antes=re.compile(
            rf"\b({dia})(?:[\s-]feira)?\b[\s,.(]*(?:(?:dia|the|de)\s+)?$"
        ),
        semana_depois=re.compile(rf"^[\s,(–-]*({dia})\b"),
        prazo_antes=re.compile(rf"\b(?:{_um_de(prazo['antes'])})\b"),
        prazo_colado=re.compile(rf"\b(?:{_um_de(prazo['colado'])})\b"),
        prazo_depois=re.compile(
            rf"^[^\w\n]*(?:\w+[^\w\n]+){{0,3}}(?:{_um_de(prazo['depois'])})\b"
        ),
        relativa_antes=re.compile(rf"\b(?:{relativas})\b[^\w{VAZIO}]*(?:(?:as|at|a)\s+)?$"),
        relativa_depois=re.compile(rf"^[^\w{VAZIO}]*(?:(?:de|da|on)\s+)?(?:{relativas})\b"),
        cancelada=re.compile(rf"\b(?:{_um_de(bruto['canceladas'])})s?\b"),
        duracoes=(
            re.compile(rf"\b(?:{_um_de(duracao['antes'])})\b{enfeites}{QUANTIDADE.format(1)}"),
            re.compile(
                rf"(?<![\w:./]){QUANTIDADE.format(1)}\W{{0,3}}(?:{_um_de(duracao['depois'])})\b"
            ),
        ),
        autoria=tuple(re.compile(padrao) for padrao in bruto["citacao"]["autoria"]),
    )


def _apagar(texto: str, inicio: int, fim: int) -> str:
    return texto[:inicio] + VAZIO * (fim - inicio) + texto[fim:]


def _comeca_citacao(linhas: list[str], posicao: int, usados: Padroes) -> bool:
    citacao = usados.bruto["citacao"]
    linha = linhas[posicao]
    if any(marca in linha for marca in citacao["linha"]):
        return True
    seguintes = linhas[posicao : posicao + int(citacao["linhas_juntas"])]
    juntas = " ".join(seguintes)
    if any(padrao.search(linha) or padrao.search(juntas) for padrao in usados.autoria):
        return True
    return linha.startswith(tuple(citacao["cabecalho_de"])) and any(
        seguinte.startswith(tuple(citacao["cabecalho_depois"])) for seguinte in seguintes[1:]
    )


def _texto_novo(email: Email, usados: Padroes) -> str:
    maximo = int(usados.bruto["texto_max_chars"])
    corpo = (email.corpo or "").replace(VAZIO, " ")
    if len(corpo) > maximo:
        corpo = corpo[:maximo].rsplit(maxsplit=1)[0]
    linhas = [normalizar(linha) for linha in corpo.splitlines()]
    novas = []
    for posicao, linha in enumerate(linhas):
        if _comeca_citacao(linhas, posicao, usados):
            break
        if not linha.startswith(">"):
            novas.append(linha)
    assunto = normalizar((email.assunto or "").replace(VAZIO, " ")[:maximo])
    if assunto.startswith(tuple(usados.bruto["prefixos_de_resposta"])):
        assunto = ""
    return assunto + "\n\n" + "\n".join(novas)


def _idioma(texto: str, usados: Padroes) -> str | None:
    palavras = re.findall(r"[a-z]+", texto)
    votos = {
        idioma: sum(palavra in frozenset(termos) for palavra in palavras)
        for idioma, termos in usados.bruto["idioma"].items()
    }
    maior = max(votos.values())
    vencedores = [idioma for idioma, total in votos.items() if total == maior]
    return vencedores[0] if maior and len(vencedores) == 1 else None


def _limpar(texto: str, usados: Padroes) -> str:
    for achado in list(ENDERECO_OU_LINK.finditer(texto)):
        texto = _apagar(texto, *achado.span())
    for termo in usados.bruto["ignorar"]:
        texto = texto.replace(termo, VAZIO * len(termo))
    return texto


def _duracao(texto: str, usados: Padroes) -> tuple[str, int | None]:
    minutos = set()
    for padrao in usados.duracoes:
        for achado in list(padrao.finditer(texto)):
            inicio, fim = achado.span()
            grupos = achado.groupdict()
            if grupos["min1"]:
                minutos.add(int(grupos["min1"]))
            else:
                minutos.add(int(grupos["hor1"]) * 60 + int(grupos["res1"] or 0))
            texto = _apagar(texto, inicio, fim)
    minimo, maximo = (int(usados.bruto[f"duracao_{ponta}_min"]) for ponta in ("min", "max"))
    unica = minutos.pop() if len(minutos) == 1 else None
    return texto, unica if unica is not None and minimo <= unica <= maximo else None


def _achar(texto: str, buscas: tuple[tuple[str, re.Pattern], ...]) -> tuple[str, list[Trecho]]:
    trechos = []
    for tipo, padrao in buscas:
        for achado in list(padrao.finditer(texto)):
            trechos.append(Trecho(*achado.span(), achado, tipo))
            texto = _apagar(texto, *achado.span())
    return texto, trechos


def _tem_prazo(texto: str, usados: Padroes) -> bool:
    colado = texto[-int(usados.bruto["prazo"]["colado_max_chars"]) :]
    return bool(usados.prazo_antes.search(texto) or usados.prazo_colado.search(colado))


def _agrupar(texto: str, trechos: list[Trecho], usados: Padroes) -> list[list[Trecho]]:
    fronteiras = [achado.end() for achado in FIM_DE_FRASE.finditer(texto)]
    grupos: list[list[Trecho]] = []
    mantidos: list[list[Trecho]] = []
    anterior = 0
    for trecho in sorted(trechos, key=lambda item: item.inicio):
        espaco = texto[anterior : trecho.inicio]
        emenda = (
            bool(grupos)
            and len(espaco) <= GAP_DO_GRUPO
            and not FIM_DE_FRASE.search(espaco)
            and not _tem_prazo(espaco, usados)
        )
        if emenda:
            grupos[-1].append(trecho)
        else:
            grupos.append([trecho])
        anterior = trecho.fim
    anterior = 0
    posicao = 0
    frase = 0
    for grupo in grupos:
        comeco, final = grupo[0].inicio, grupo[-1].fim
        while posicao < len(fronteiras) and fronteiras[posicao] <= comeco:
            frase = fronteiras[posicao]
            posicao += 1
        antes = texto[max(anterior, frase) : comeco]
        if not _tem_prazo(antes, usados) and not usados.prazo_depois.search(
            texto[final : final + 80]
        ):
            mantidos.append(grupo)
        anterior = final
    return mantidos


def _dia_e_mes(primeiro: int, segundo: int, idioma: str | None) -> tuple[int, int]:
    if primeiro > 12 or primeiro == segundo:
        return primeiro, segundo
    if segundo > 12:
        return segundo, primeiro
    if idioma != "pt":
        raise SemDataSegura("dia e mes trocaveis")
    return primeiro, segundo


def _partes_da_data(
    trecho: Trecho, idioma: str | None, usados: Padroes
) -> tuple[int, int, int | None]:
    grupos = trecho.achado.groups()
    if trecho.tipo == "iso":
        ano, mes, dia = (int(grupo) for grupo in grupos)
        return dia, mes, ano
    if trecho.tipo == "numerica":
        ano = grupos[2] or grupos[5]
        dia, mes = _dia_e_mes(int(grupos[0]), int(grupos[1] or grupos[4]), idioma)
        return dia, mes, (int(ano) + (2000 if len(ano) == 2 else 0)) if ano else None
    if trecho.tipo == "dia_mes":
        return int(grupos[0]), usados.meses[grupos[1]], int(grupos[2]) if grupos[2] else None
    if trecho.tipo == "mes_dia":
        return int(grupos[1]), usados.meses[grupos[0]], int(grupos[2]) if grupos[2] else None
    raise SemDataSegura("so o dia")


def _exigir_dia_da_semana(texto: str, trecho: Trecho, valor: date, usados: Padroes) -> None:
    antes = usados.semana_antes.search(
        texto[max(0, trecho.inicio - SEMANA_ANTES) : trecho.inicio]
    )
    depois = usados.semana_depois.search(texto[trecho.fim : trecho.fim + SEMANA_ANTES])
    for achado in (antes, depois):
        if achado and usados.semana[achado.group(1)] != valor.weekday():
            raise SemDataSegura("dia da semana nao confere")


def _data(
    texto: str, trecho: Trecho, hoje: date, idioma: str | None, usados: Padroes
) -> date | None:
    antes = texto[max(0, trecho.inicio - SEMANA_ANTES) : trecho.inicio]
    depois = texto[trecho.fim : trecho.fim + SEMANA_ANTES]
    if DIAS_ANTES.search(antes) or (trecho.tipo == "mes_dia" and DIAS_DEPOIS.search(depois)):
        raise SemDataSegura("intervalo de dias")
    dia, mes, ano = _partes_da_data(trecho, idioma, usados)
    try:
        valor = date(ano or hoje.year, mes, dia)
        if ano is None and valor < hoje:
            valor = date(hoje.year + 1, mes, dia)
    except ValueError as erro:
        raise SemDataSegura("data invalida") from erro
    limite = hoje + timedelta(days=int(usados.bruto["antecedencia_max_dias"]))
    if not hoje <= valor <= limite:
        return None
    _exigir_dia_da_semana(texto, trecho, valor, usados)
    return valor


def _hora(grupos: dict[str, str | None], numero: int, idioma: str | None, usados: Padroes) -> Hora:
    escrita = grupos[f"h{numero}"] or ""
    hora = int(escrita)
    minuto = int(next((grupos[f"{m}{numero}"] for m in ("ma", "mb", "mc")
                       if grupos.get(f"{m}{numero}")), 0))
    periodo = grupos.get(f"p{numero}")
    turno = grupos.get(f"ta{numero}") or grupos.get(f"tb{numero}")
    if periodo:
        if not 1 <= hora <= 12:
            raise SemDataSegura("hora de 12h invalida")
        hora = hora % 12 + (12 if periodo == "p" else 0)
    elif turno in ("tarde", "noite") and hora < 12:
        hora += 12
    minima, maxima = int(usados.bruto["hora_minima"]), int(usados.bruto["hora_maxima"])
    marcada = periodo or turno or grupos.get(f"hh{numero}") or escrita.startswith("0")
    if not marcada and idioma != "pt" and hora < 12 and hora + 12 <= maxima:
        raise SemDataSegura("hora sem am nem pm")
    if not minima <= hora <= maxima or minuto > 59:
        raise SemDataSegura("hora fora do esperado")
    return Hora(hora, minuto)


def _herdar_periodo(grupos: dict[str, str | None]) -> dict[str, str | None]:
    if grupos.get("p1") or not grupos.get("p2") or int(grupos["h1"]) > 12:
        return grupos
    do_fim = grupos["p2"]
    inicio, fim = int(grupos["h1"]) % 12, int(grupos["h2"]) % 12
    return grupos | {"p1": do_fim if inicio < fim else ("a" if do_fim == "p" else "p")}


def _horas(
    trecho: Trecho, idioma: str | None, usados: Padroes
) -> tuple[Hora, Hora | None] | None:
    grupos = trecho.achado.groupdict()
    if any(int(valor) > 23 for nome, valor in grupos.items() if nome in ("h1", "h2") and valor):
        return None
    if trecho.tipo == "hora":
        return _hora(grupos, 1, idioma, usados), None
    if grupos.get("hh2") or grupos.get("ho2"):
        grupos = grupos | {"hh1": "h"}
    grupos = _herdar_periodo(grupos)
    return _hora(grupos, 1, idioma, usados), _hora(grupos, 2, idioma, usados)


def _unicos(
    texto: str, grupos: list[list[Trecho]], hoje: date, idioma: str | None, usados: Padroes
) -> tuple[date, Hora, Hora | None, Trecho]:
    datas: dict[date, list[Trecho]] = {}
    horas: dict[Hora, list[Trecho]] = {}
    finais: set[Hora] = set()
    for grupo in grupos:
        das_datas = [t for t in grupo if t.tipo not in ("hora", "intervalo")]
        resolvidas = [(t, _data(texto, t, hoje, idioma, usados)) for t in das_datas]
        if resolvidas and all(valor is None for _, valor in resolvidas):
            continue
        for trecho, valor in resolvidas:
            if valor is not None:
                datas.setdefault(valor, []).append(trecho)
        for trecho in grupo:
            if trecho in das_datas:
                continue
            lidas = _horas(trecho, idioma, usados)
            if lidas is None:
                continue
            _exigir_hora_sem_dia_relativo(texto, trecho, usados)
            horas.setdefault(lidas[0], []).append(trecho)
            if lidas[1] is not None:
                finais.add(lidas[1])
    if len(datas) != 1 or len(horas) != 1 or len(finais) > 1:
        raise SemDataSegura("nenhuma ou mais de uma candidata")
    dia, dos_dias = next(iter(datas.items()))
    hora, das_horas = next(iter(horas.items()))
    distancia = min(
        max(h.inicio - d.fim, d.inicio - h.fim) for d in dos_dias for h in das_horas
    )
    if distancia > int(usados.bruto["distancia_max_chars"]):
        raise SemDataSegura("hora longe da data")
    return dia, hora, next(iter(finais), None), das_horas[0]


def _exigir_hora_sem_dia_relativo(texto: str, trecho: Trecho, usados: Padroes) -> None:
    antes = texto[max(0, trecho.inicio - SEMANA_ANTES) : trecho.inicio]
    if usados.relativa_antes.search(antes) or usados.relativa_depois.search(
        texto[trecho.fim : trecho.fim + SEMANA_ANTES]
    ):
        raise SemDataSegura("dia relativo")


def _escrito(termo: str, texto: str, depois_da_hora: str) -> bool:
    if " " in termo:
        return re.search(rf"\b{re.escape(termo)}\b", texto) is not None
    return re.match(rf"\W{{0,3}}{re.escape(termo)}\b", depois_da_hora) is not None


def _deslocamento(achado: re.Match) -> tuple[str, tzinfo]:
    sinal, horas, minutos = achado.groups()
    total = timedelta(hours=int(horas), minutes=int(minutos or 0))
    if total > timedelta(hours=14):
        raise SemDataSegura("deslocamento invalido")
    nome = f"UTC{sinal}{int(horas):02d}:{int(minutos or 0):02d}"
    return nome, timezone(total if sinal == "+" else -total)


def _do_brasil(remetente: str, bruto: dict) -> bool:
    dominio = dominio_de(remetente)
    return dominio.endswith(tuple(bruto["remetente_do_brasil"]["sufixos"])) or (
        plataforma_de(remetente) in bruto["remetente_do_brasil"]["plataformas"]
    )


def _fuso(
    texto: str, depois_da_hora: str, local: datetime, email: Email, usados: Padroes
) -> tuple[str, tzinfo, bool]:
    bruto = usados.bruto
    if any(_escrito(termo, texto, depois_da_hora) for termo in bruto["fusos_ambiguos"]):
        raise SemDataSegura("fuso ambiguo")
    escritos = [_deslocamento(achado) for achado in DESLOCAMENTO.finditer(texto)]
    sem_deslocamento = DESLOCAMENTO.sub(lambda achado: VAZIO * len(achado.group()), depois_da_hora)
    for termo, fuso in bruto["fusos"].items():
        if not _escrito(termo, texto, sem_deslocamento):
            continue
        zona = ZoneInfo(fuso["zona"])
        esperado = fuso.get("deslocamento_h")
        if esperado is not None and local.replace(tzinfo=zona).utcoffset() != timedelta(
            hours=esperado
        ):
            raise SemDataSegura("sigla nao vale nesta data")
        escritos.append((fuso["zona"], zona))
    if len({local.replace(tzinfo=zona).utcoffset() for _, zona in escritos}) > 1:
        raise SemDataSegura("mais de um fuso")
    if escritos:
        return *escritos[0], False
    if not _do_brasil(email.remetente, bruto):
        raise SemDataSegura("sem fuso escrito")
    return bruto["fuso_padrao"], ZoneInfo(bruto["fuso_padrao"]), True


def _extrair(email: Email, recebido_em: datetime, usados: Padroes) -> Entrevista:
    original = _texto_novo(email, usados)
    if usados.cancelada.search(original):
        raise SemDataSegura("cancelada")
    limpo = _limpar(original, usados)
    idioma = _idioma(limpo, usados)
    texto, duracao = _duracao(limpo, usados)
    sem_fuso = DESLOCAMENTO.sub(lambda achado: VAZIO * len(achado.group()), texto)
    sem_datas, datas = _achar(
        sem_fuso,
        (
            ("iso", DATA_ISO),
            ("numerica", DATA_NUMERICA),
            ("dia_mes", usados.dia_mes),
            ("mes_dia", usados.mes_dia),
            ("so_o_dia", SO_O_DIA),
        ),
    )
    vazio, horas = _achar(
        sem_datas,
        (("intervalo", INTERVALO), ("intervalo", INTERVALO_CURTO), ("hora", HORA_SOLTA)),
    )
    hoje = recebido_em.astimezone(ZoneInfo(usados.bruto["fuso_padrao"])).date()
    grupos = _agrupar(vazio, [*datas, *horas], usados)
    dia, hora, ate, trecho = _unicos(vazio, grupos, hoje, idioma, usados)
    local = datetime(dia.year, dia.month, dia.day, hora.hora, hora.minuto)
    nome, zona, presumido = _fuso(
        texto, texto[trecho.fim : trecho.fim + SEMANA_ANTES], local, email, usados
    )
    inicio = local.replace(tzinfo=zona)
    if inicio <= recebido_em:
        raise SemDataSegura("no passado")
    fim = local.replace(hour=ate.hora, minute=ate.minuto, tzinfo=zona) if ate else None
    if fim is not None and fim <= inicio:
        raise SemDataSegura("fim antes do inicio")
    return Entrevista(inicio, nome, presumido, fim, None if fim else duracao)


def extrair_entrevista(email: Email, recebido_em: datetime) -> Entrevista | None:
    try:
        return _extrair(email, recebido_em, padroes())
    except SemDataSegura:
        return None
