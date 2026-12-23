from __future__ import annotations

import json
from urllib.parse import parse_qsl

import httpx

from src.calendar.configuracao import ConfiguracaoCalendar

HOST_DA_API = "www.googleapis.com"
CAMINHO_DA_AGENDA_PROPRIA = b"/calendar/v3/calendars/primary/events"
HOST_DO_OAUTH = "oauth2.googleapis.com"
CAMINHO_DO_OAUTH = b"/token"
TIPOS_DE_TOKEN = frozenset({"refresh_token", "authorization_code"})
CONSULTA_OBRIGATORIA = [("sendUpdates", "none")]
CAMPOS_DE_TEXTO = frozenset({"id", "summary", "description"})
CAMPOS_DE_HORARIO = frozenset({"start", "end"})
CAMPOS_DO_EVENTO = CAMPOS_DE_TEXTO | CAMPOS_DE_HORARIO | {"visibility", "reminders"}
CAMPOS_DO_HORARIO = frozenset({"dateTime", "timeZone"})


class RequisicaoRecusada(RuntimeError):
    pass


def _objeto_sem_repeticao(pares: list[tuple[str, object]]) -> dict[str, object]:
    objeto = dict(pares)
    if len(objeto) != len(pares):
        raise RequisicaoRecusada("campo repetido no corpo")
    return objeto


def _exigir_horario(horario: object) -> None:
    if (
        not isinstance(horario, dict)
        or "dateTime" not in horario
        or not set(horario) <= CAMPOS_DO_HORARIO
        or not all(isinstance(valor, str) for valor in horario.values())
    ):
        raise RequisicaoRecusada("horario fora do formato permitido")


def _exigir_evento(conteudo: bytes) -> None:
    try:
        corpo = json.loads(conteudo, object_pairs_hook=_objeto_sem_repeticao)
    except ValueError as erro:
        raise RequisicaoRecusada("corpo ilegivel") from erro
    if not isinstance(corpo, dict) or set(corpo) != CAMPOS_DO_EVENTO:
        raise RequisicaoRecusada("evento com campo fora da allowlist ou faltando")
    if not all(isinstance(corpo[campo], str) for campo in CAMPOS_DE_TEXTO):
        raise RequisicaoRecusada("texto do evento fora do formato permitido")
    for campo in CAMPOS_DE_HORARIO:
        _exigir_horario(corpo[campo])
    if corpo["visibility"] != "private" or corpo["reminders"] != {"useDefault": True}:
        raise RequisicaoRecusada("visibilidade ou lembrete fora do permitido")


def _exigir_token(pedido: httpx.Request) -> None:
    campos = parse_qsl(pedido.content.decode("utf-8", errors="replace"), keep_blank_values=True)
    tipos = [valor for nome, valor in campos if nome == "grant_type"]
    if pedido.url.query or len(tipos) != 1 or tipos[0] not in TIPOS_DE_TOKEN:
        raise RequisicaoRecusada("pedido de token fora do permitido")


def exigir_permitida(pedido: httpx.Request) -> None:
    url = pedido.url
    if pedido.method != "POST" or url.scheme != "https" or url.port or url.userinfo:
        raise RequisicaoRecusada("metodo ou endereco fora do permitido")
    caminho = url.raw_path.split(b"?", 1)[0]
    if (url.host, caminho) == (HOST_DO_OAUTH, CAMINHO_DO_OAUTH):
        _exigir_token(pedido)
        return
    if (url.host, caminho) != (HOST_DA_API, CAMINHO_DA_AGENDA_PROPRIA):
        raise RequisicaoRecusada("host, caminho ou agenda fora do permitido")
    if parse_qsl(url.query.decode("ascii"), keep_blank_values=True) != CONSULTA_OBRIGATORIA:
        raise RequisicaoRecusada("sendUpdates precisa ser none, sem outro parametro")
    _exigir_evento(pedido.content)


class TransporteTravado(httpx.BaseTransport):
    def __init__(self, interno: httpx.BaseTransport) -> None:
        self._interno = interno

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        request.read()
        exigir_permitida(request)
        return self._interno.handle_request(request)

    def close(self) -> None:
        self._interno.close()


def cliente_travado(cfg: ConfiguracaoCalendar) -> httpx.Client:
    return httpx.Client(
        transport=TransporteTravado(httpx.HTTPTransport()),
        timeout=cfg.timeout_s,
        follow_redirects=False,
        trust_env=False,
    )
