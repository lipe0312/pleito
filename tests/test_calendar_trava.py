from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
import respx

from src.calendar.trava import RequisicaoRecusada, cliente_travado
from tests.apoio_calendar import CFG

EVENTO = {
    "id": "a" * 32,
    "summary": "Entrevista",
    "description": "Texto",
    "start": {"dateTime": "2026-11-12T14:00:00-03:00", "timeZone": "America/Sao_Paulo"},
    "end": {"dateTime": "2026-11-12T15:00:00-03:00", "timeZone": "America/Sao_Paulo"},
    "visibility": "private",
    "reminders": {"useDefault": True},
}
SEM_AVISO = {"sendUpdates": "none"}


def _recusa(metodo: str, url: str, **opcoes) -> None:
    with respx.mock(assert_all_called=False) as mock:
        rota = mock.route().respond(200, json={})
        with cliente_travado(CFG) as http, pytest.raises(RequisicaoRecusada):
            http.request(metodo, url, **opcoes)
        assert rota.call_count == 0


def test_evento_simples_sem_aviso_passa():
    with respx.mock() as mock:
        rota = mock.post(CFG.url_eventos).respond(200, json={})
        with cliente_travado(CFG) as http:
            http.post(CFG.url_eventos, params=SEM_AVISO, json=EVENTO)
        assert rota.call_count == 1


@pytest.mark.parametrize(
    "extra",
    [
        {"attendees": [{"email": "rh@empresa-exemplo.example"}]},
        {"attendees": []},
        {"conferenceData": {"createRequest": {"requestId": "x"}}},
        {"attachments": [{"fileUrl": "https://arquivo.example"}]},
        {"recurrence": ["RRULE:FREQ=DAILY"]},
        {"location": "https://sala.example"},
        {"guestsCanInviteOthers": True},
        {"organizer": {"email": "rh@empresa-exemplo.example"}},
    ],
)
def test_corpo_com_convidado_conferencia_anexo_ou_campo_novo_e_recusado(extra):
    _recusa("POST", CFG.url_eventos, params=SEM_AVISO, json=EVENTO | extra)


@pytest.mark.parametrize(
    "extra",
    [
        {"start": EVENTO["start"] | {"attendees": []}},
        {"start": "2026-11-12"},
        {"reminders": {"useDefault": False, "overrides": [{"method": "email", "minutes": 5}]}},
        {"visibility": "public"},
        {"summary": {"attendees": []}},
    ],
)
def test_campo_permitido_com_conteudo_diferente_e_recusado(extra):
    _recusa("POST", CFG.url_eventos, params=SEM_AVISO, json=EVENTO | extra)


@pytest.mark.parametrize("falta", ["id", "start", "end", "visibility"])
def test_evento_sem_campo_obrigatorio_e_recusado(falta):
    corpo = {chave: valor for chave, valor in EVENTO.items() if chave != falta}
    _recusa("POST", CFG.url_eventos, params=SEM_AVISO, json=corpo)


@pytest.mark.parametrize(
    "consulta",
    [
        {},
        {"sendUpdates": "all"},
        {"sendUpdates": "externalOnly"},
        {"sendUpdates": ""},
        [("sendUpdates", "none"), ("sendUpdates", "all")],
        {"sendUpdates": "none", "sendNotifications": "true"},
        {"sendUpdates": "none", "conferenceDataVersion": "1"},
        {"sendUpdates": "none", "supportsAttachments": "true"},
    ],
)
def test_aviso_diferente_de_none_e_recusado(consulta):
    _recusa("POST", CFG.url_eventos, params=consulta, json=EVENTO)


@pytest.mark.parametrize("metodo", ["GET", "PUT", "PATCH", "DELETE"])
def test_metodo_diferente_de_post_e_recusado(metodo):
    _recusa(metodo, CFG.url_eventos, params=SEM_AVISO, json=EVENTO)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.googleapis.com/calendar/v3/calendars/outra%40grupo.example/events",
        "https://www.googleapis.com/calendar/v3/calendars/primary/events/import",
        "https://www.googleapis.com/calendar/v3/calendars/primary/events/quickAdd",
        "https://www.googleapis.com/calendar/v3/calendars/primary/acl",
        "https://www.googleapis.com/calendar/v3/calendars/%70rimary/events",
        "http://www.googleapis.com/calendar/v3/calendars/primary/events",
        "https://www.googleapis.com:8443/calendar/v3/calendars/primary/events",
        "https://pessoa@www.googleapis.com/calendar/v3/calendars/primary/events",
        "https://www.googleapis.com.exemplo.example/calendar/v3/calendars/primary/events",
        "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
    ],
)
def test_host_caminho_ou_agenda_diferente_e_recusado(url):
    _recusa("POST", url, params=SEM_AVISO, json=EVENTO)


def test_corpo_que_nao_e_json_ou_repete_chave_e_recusado():
    _recusa("POST", CFG.url_eventos, params=SEM_AVISO, content=b"nao e json")
    _recusa("POST", CFG.url_eventos, params=SEM_AVISO, content=b"[]")
    repetido = json.dumps(EVENTO)[:-1] + ', "summary": "outro"}'
    _recusa("POST", CFG.url_eventos, params=SEM_AVISO, content=repetido.encode())


def test_token_so_por_post_sem_consulta_e_so_com_os_dois_tipos_de_pedido():
    with respx.mock() as mock:
        rota = mock.post(CFG.url_token).respond(200, json={})
        with cliente_travado(CFG) as http:
            http.post(CFG.url_token, data={"grant_type": "refresh_token"})
            http.post(CFG.url_token, data={"grant_type": "authorization_code"})
        assert rota.call_count == 2
    _recusa("GET", CFG.url_token)
    _recusa("POST", CFG.url_token, params={"a": "b"}, data={"grant_type": "refresh_token"})
    _recusa("POST", CFG.url_token, data={"grant_type": "password"})


def test_redirecionamento_nao_e_seguido():
    with respx.mock(assert_all_called=False) as mock:
        mock.post(CFG.url_eventos).respond(307, headers={"location": "https://outro.example/"})
        outro = mock.route(host="outro.example").respond(200)
        with cliente_travado(CFG) as http:
            assert http.post(CFG.url_eventos, params=SEM_AVISO, json=EVENTO).status_code == 307
        assert outro.call_count == 0


def test_proxy_do_ambiente_nao_contorna_a_trava(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:8080")
    _recusa("POST", "https://outro.example/", json={})


def test_so_a_trava_cria_cliente_http_em_src_calendar():
    encontrados = set()
    for caminho in Path("src/calendar").glob("*.py"):
        for no in ast.walk(ast.parse(caminho.read_text(encoding="utf-8"))):
            if (
                isinstance(no, ast.Call)
                and isinstance(no.func, ast.Attribute)
                and isinstance(no.func.value, ast.Name)
                and no.func.value.id == "httpx"
            ):
                encontrados.add((caminho.name, no.func.attr))
    assert encontrados == {("trava.py", "Client"), ("trava.py", "HTTPTransport")}
