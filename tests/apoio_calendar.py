from __future__ import annotations

import json
from datetime import UTC, datetime
from urllib.parse import parse_qs

import httpx

from src.calendar.configuracao import configuracao_calendar
from src.calendar.eventos import CompromissoDoEmail
from src.email.keychain import TokenAusente
from src.email.oauth import ClienteOAuth

AGORA = datetime(2026, 11, 5, 21, 0, tzinfo=UTC)
CLIENTE = ClienteOAuth("id-ficticio.apps.exemplo", "segredo-ficticio")
CFG = configuracao_calendar()
DADOS = {
    "inicio": "2026-11-12T14:00:00-03:00",
    "fim": "2026-11-12T15:00:00-03:00",
    "fuso": "America/Sao_Paulo",
    "fuso_presumido": False,
}


class ChaveFalsa:
    def __init__(self, valor: str | None = "refresh-ficticio") -> None:
        self.valor = valor
        self.gravados: list[str] = []

    def ler(self) -> str:
        if self.valor is None:
            raise TokenAusente("pleito-calendar")
        return self.valor

    def gravar(self, valor: str) -> None:
        self.gravados.append(valor)


def compromisso(**campos) -> CompromissoDoEmail:
    base = {
        "id": 1,
        "vaga_id": 10,
        "vaga": "Estagio em Engenharia de Software",
        "empresa": "Empresa Exemplo",
        "dominio": "empresa-exemplo.example",
        "autenticado": True,
        "fila": None,
        "recebido_em": datetime(2026, 11, 5, 12, 0, tzinfo=UTC),
        "entrevista": dict(DADOS),
    }
    return CompromissoDoEmail(**(base | campos))


def rota_do_token(mock, **resposta):
    padrao = {"json": {"access_token": "acesso-ficticio"}}
    return mock.post(CFG.url_token).respond(200, **(padrao | resposta))


def rota_do_evento(mock, efeito):
    return mock.post(CFG.url_eventos).mock(side_effect=efeito)


def devolve_o_mesmo_id(pedido: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"id": json.loads(pedido.content)["id"]})


def consulta(pedido: httpx.Request) -> dict[str, list[str]]:
    return parse_qs(pedido.url.query.decode())
