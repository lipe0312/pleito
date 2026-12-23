from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from src.calendar.configuracao import ConfiguracaoCalendar
from src.config import carregar

DESLOCAMENTO = re.compile(r"UTC[+-]\d{2}:\d{2}")
PONTO_ENTRE_LETRAS = re.compile(r"(?<=\w)[.。](?=\w)")
MARCA = re.compile(r"<[^<>]*>")


class Impedimento(StrEnum):
    NAO_AUTENTICADO = "nao_autenticado"
    EM_FILA = "em_fila"
    SEM_DATA = "sem_data"
    PASSADA = "passada"


@dataclass(frozen=True, slots=True)
class CompromissoDoEmail:
    id: int
    vaga_id: int | None
    vaga: str | None
    empresa: str | None
    dominio: str | None
    autenticado: bool
    fila: str | None
    recebido_em: datetime
    entrevista: object
    email_mais_novo: datetime | None = None


@dataclass(frozen=True, slots=True)
class Proposta:
    inicio: datetime
    fim: datetime
    fuso: str
    fuso_presumido: bool
    duracao_presumida: bool


def _momento(valor: object) -> datetime:
    if not isinstance(valor, str):
        raise ValueError("momento fora do formato")
    momento = datetime.fromisoformat(valor)
    if momento.utcoffset() is None:
        raise ValueError("momento sem fuso")
    return momento


def _exigir_fuso(fuso: object) -> str:
    if not isinstance(fuso, str):
        raise ValueError("fuso fora do formato")
    if not DESLOCAMENTO.fullmatch(fuso):
        ZoneInfo(fuso)
    return fuso


def _proposta(dados: object, cfg: ConfiguracaoCalendar) -> Proposta:
    if not isinstance(dados, dict):
        raise ValueError("sem data extraida")
    inicio = _momento(dados.get("inicio"))
    presumida = "fim" not in dados and "duracao_min" not in dados
    if "fim" in dados:
        fim = _momento(dados["fim"])
    else:
        fim = inicio + timedelta(minutes=int(dados.get("duracao_min", cfg.duracao_padrao_min)))
    if not timedelta(0) < fim - inicio <= timedelta(minutes=cfg.duracao_max_min):
        raise ValueError("duracao fora do esperado")
    return Proposta(
        inicio=inicio,
        fim=fim,
        fuso=_exigir_fuso(dados.get("fuso")),
        fuso_presumido=dados.get("fuso_presumido") is not False,
        duracao_presumida=presumida,
    )


def avaliar(
    compromisso: CompromissoDoEmail, agora: datetime, cfg: ConfiguracaoCalendar
) -> Proposta | Impedimento:
    if not compromisso.autenticado:
        return Impedimento.NAO_AUTENTICADO
    if compromisso.fila is not None or compromisso.vaga_id is None:
        return Impedimento.EM_FILA
    try:
        proposta = _proposta(compromisso.entrevista, cfg)
    except (ValueError, TypeError, OverflowError, LookupError, OSError):
        return Impedimento.SEM_DATA
    return proposta if proposta.inicio > agora else Impedimento.PASSADA


def limpar_texto(texto: str, maximo: int) -> str:
    normal = MARCA.sub(" ", unicodedata.normalize("NFKC", texto))
    visivel = "".join(
        " " if caractere in "<>" or unicodedata.category(caractere).startswith("C") else caractere
        for caractere in normal
    )
    sem_link = PONTO_ENTRE_LETRAS.sub("[.]", visivel.replace("://", "[:]//"))
    return " ".join(sem_link.split())[:maximo].rstrip()


def id_do_evento(vaga_id: int, inicio: datetime, cfg: ConfiguracaoCalendar) -> str:
    chave = f"{cfg.prefixo_id}:{vaga_id}:{inicio.astimezone(UTC).isoformat()}"
    return hashlib.sha256(chave.encode("utf-8")).hexdigest()


def titulo_do_evento(compromisso: CompromissoDoEmail, cfg: ConfiguracaoCalendar) -> str:
    vaga = limpar_texto(compromisso.vaga or "", cfg.texto_max_chars)
    empresa = limpar_texto(compromisso.empresa or "", cfg.texto_max_chars)
    modelo = cfg.titulo if empresa else cfg.titulo_sem_empresa
    return modelo.format(vaga=vaga or cfg.sem_titulo, empresa=empresa)


def nome_do_fuso(fuso: str, cfg: ConfiguracaoCalendar) -> str:
    return cfg.nomes_de_fuso.get(fuso, fuso)


def _presumidos(proposta: Proposta, cfg: ConfiguracaoCalendar) -> list[str]:
    frases = []
    if proposta.fuso_presumido:
        frases.append(cfg.descricao_fuso.format(fuso=nome_do_fuso(proposta.fuso, cfg)))
    if proposta.duracao_presumida:
        frases.append(cfg.descricao_duracao.format(minutos=cfg.duracao_padrao_min))
    return frases


def descricao_do_evento(
    compromisso: CompromissoDoEmail, proposta: Proposta, cfg: ConfiguracaoCalendar
) -> str:
    recebido = compromisso.recebido_em.astimezone(ZoneInfo(carregar("painel")["fuso"]))
    base = cfg.descricao.format(
        dominio=limpar_texto(compromisso.dominio or "", cfg.texto_max_chars),
        recebido=recebido.strftime(cfg.formato_data),
    )
    return " ".join([base, *_presumidos(proposta, cfg)])


def _horario(momento: datetime, fuso: str) -> dict[str, str]:
    horario = {"dateTime": momento.isoformat()}
    return horario if DESLOCAMENTO.fullmatch(fuso) else horario | {"timeZone": fuso}


def corpo_do_evento(
    compromisso: CompromissoDoEmail, proposta: Proposta, cfg: ConfiguracaoCalendar
) -> dict[str, object]:
    return {
        "id": id_do_evento(compromisso.vaga_id, proposta.inicio, cfg),
        "summary": titulo_do_evento(compromisso, cfg),
        "description": descricao_do_evento(compromisso, proposta, cfg),
        "start": _horario(proposta.inicio, proposta.fuso),
        "end": _horario(proposta.fim, proposta.fuso),
        "visibility": "private",
        "reminders": {"useDefault": True},
    }
