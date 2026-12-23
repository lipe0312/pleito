from __future__ import annotations

import copy
import json
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest
import respx

from src.calendar.autorizar import autorizar_calendar
from src.calendar.cliente import Estado, criar_evento
from src.calendar.configuracao import (
    ESCOPO,
    configuracao_calendar,
    criacao_ligada,
    exigir_so_o_escopo_de_eventos,
)
from src.calendar.eventos import avaliar, corpo_do_evento
from src.config import carregar
from src.email.configuracao import ESCOPOS_PERMITIDOS, EscopoProibido, configuracao_gmail
from src.email.keychain import ErroKeychain
from tests.apoio_calendar import (
    AGORA,
    CFG,
    CLIENTE,
    ChaveFalsa,
    compromisso,
    consulta,
    devolve_o_mesmo_id,
    rota_do_evento,
    rota_do_token,
)


def _corpo() -> dict:
    achado = compromisso()
    return corpo_do_evento(achado, avaliar(achado, AGORA, CFG), CFG)


def _criar(chave=None, corpo=None):
    return criar_evento(corpo or _corpo(), CFG, chave or ChaveFalsa(), CLIENTE)


@respx.mock
def test_cria_uma_vez_na_agenda_propria_sem_aviso():
    rota_do_token(respx)
    rota = rota_do_evento(respx, devolve_o_mesmo_id)
    assert _criar().estado is Estado.CRIADO
    pedido = rota.calls.last.request
    assert rota.call_count == 1
    assert pedido.url.path == "/calendar/v3/calendars/primary/events"
    assert consulta(pedido) == {"sendUpdates": ["none"]}
    assert pedido.headers["authorization"] == "Bearer acesso-ficticio"
    assert json.loads(pedido.content) == _corpo()


@pytest.mark.parametrize(
    "efeito",
    [
        httpx.ReadTimeout("t"),
        httpx.ConnectTimeout("t"),
        httpx.RemoteProtocolError("t"),
        httpx.Response(500),
        httpx.Response(503),
        httpx.Response(307, headers={"location": "https://outro.example"}),
        httpx.Response(200, text="nao e json"),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={"id": "outro"}),
    ],
)
@respx.mock
def test_timeout_ou_resposta_estranha_pode_ter_criado_e_nao_repete(efeito):
    rota_do_token(respx)
    rota = rota_do_evento(respx, [efeito])
    assert _criar().estado is Estado.INCERTO
    assert rota.call_count == 1


@respx.mock
def test_conflito_de_id_quer_dizer_que_ja_existe():
    rota_do_token(respx)
    rota_do_evento(respx, [httpx.Response(409)])
    assert _criar().estado is Estado.JA_EXISTIA


@pytest.mark.parametrize("codigo,motivo", [(400, "recusado"), (401, "sem_acesso"),
                                           (403, "sem_acesso"), (429, "limite_de_uso")])
@respx.mock
def test_recusa_do_google_nao_criou(codigo, motivo):
    rota_do_token(respx)
    rota_do_evento(respx, [httpx.Response(codigo)])
    resultado = _criar()
    assert (resultado.estado, resultado.motivo) == (Estado.NAO_CRIADO, motivo)


def _erro_403(motivo: str) -> httpx.Response:
    return httpx.Response(403, json={"error": {"code": 403, "errors": [{"reason": motivo}]}})


@pytest.mark.parametrize(
    "resposta,motivo",
    [
        (_erro_403("rateLimitExceeded"), "limite_de_uso"),
        (_erro_403("userRateLimitExceeded"), "limite_de_uso"),
        (_erro_403("quotaExceeded"), "limite_de_uso"),
        (_erro_403("insufficientPermissions"), "sem_acesso"),
        (_erro_403("accessNotConfigured"), "sem_acesso"),
        (httpx.Response(403, json={"error": "rateLimitExceeded"}), "sem_acesso"),
        (httpx.Response(403, json={"error": {"errors": ["x", {"reason": []}]}}), "sem_acesso"),
        (httpx.Response(403, json=[]), "sem_acesso"),
        (httpx.Response(403, text="nao e json"), "sem_acesso"),
    ],
)
@respx.mock
def test_403_por_limite_de_uso_nao_pede_nova_autorizacao(resposta, motivo):
    rota_do_token(respx)
    rota_do_evento(respx, [resposta])
    resultado = _criar()
    assert (resultado.estado, resultado.motivo) == (Estado.NAO_CRIADO, motivo)


class ChaveQuebrada(ChaveFalsa):
    def ler(self) -> str:
        raise ErroKeychain("leitura falhou")


@pytest.mark.parametrize("chave", [ChaveFalsa(None), ChaveQuebrada()])
def test_sem_token_no_keychain_nada_sai(chave):
    with respx.mock(assert_all_called=False) as mock:
        rota = mock.route().respond(200, json={})
        resultado = _criar(chave)
        assert (resultado.estado, resultado.motivo) == (Estado.NAO_CRIADO, "sem_autorizacao")
        assert rota.call_count == 0


@pytest.mark.parametrize(
    "resposta,motivo",
    [
        (httpx.Response(400, json={"error": "invalid_grant"}), "sem_autorizacao"),
        (httpx.Response(429), "token_indisponivel"),
        (httpx.Response(500), "token_indisponivel"),
        (httpx.ReadTimeout("t"), "token_indisponivel"),
        (httpx.Response(200, json={}), "token_indisponivel"),
        (httpx.Response(200, text="nao e json"), "token_indisponivel"),
    ],
)
def test_falha_no_token_nao_criou_nada(resposta, motivo):
    with respx.mock(assert_all_called=False) as mock:
        mock.post(CFG.url_token).mock(side_effect=[resposta])
        evento = rota_do_evento(mock, devolve_o_mesmo_id)
        resultado = _criar()
        assert (resultado.estado, resultado.motivo) == (Estado.NAO_CRIADO, motivo)
        assert evento.call_count == 0


def test_corpo_com_convidado_e_recusado_antes_de_sair():
    with respx.mock(assert_all_called=False) as mock:
        rota_do_token(mock)
        evento = rota_do_evento(mock, devolve_o_mesmo_id)
        corpo = _corpo() | {"attendees": [{"email": "rh@empresa-exemplo.example"}]}
        resultado = _criar(corpo=corpo)
        assert (resultado.estado, resultado.motivo) == (Estado.NAO_CRIADO, "trava")
        assert evento.call_count == 0


def test_token_novo_do_google_vai_para_a_mesma_entrada_do_keychain():
    with respx.mock() as mock:
        rota_do_token(mock, json={"access_token": "a", "refresh_token": "novo"})
        rota_do_evento(mock, devolve_o_mesmo_id)
        chave = ChaveFalsa()
        _criar(chave)
        assert chave.gravados == ["novo"]


def test_escopo_e_so_o_de_eventos_e_o_gmail_nao_ganha_esse_escopo():
    assert CFG.escopos == (ESCOPO,)
    assert ESCOPO not in ESCOPOS_PERMITIDOS
    gmail = configuracao_gmail()
    assert (CFG.keychain_servico, CFG.keychain_conta) != (
        gmail.keychain_servico,
        gmail.keychain_conta,
    )


@pytest.mark.parametrize(
    "escopos",
    [
        [],
        ["https://www.googleapis.com/auth/calendar"],
        [ESCOPO, "https://www.googleapis.com/auth/gmail.modify"],
    ],
)
def test_escopo_maior_ou_diferente_e_recusado(escopos):
    with pytest.raises(EscopoProibido):
        exigir_so_o_escopo_de_eventos(escopos)
    dados = copy.deepcopy(carregar("calendar"))
    dados["escopos"] = escopos
    with pytest.raises(EscopoProibido):
        configuracao_calendar(dados)


def test_mesma_entrada_do_keychain_do_gmail_e_recusada():
    dados = copy.deepcopy(carregar("calendar"))
    dados["keychain"]["servico"] = configuracao_gmail().keychain_servico
    with pytest.raises(ValueError):
        configuracao_calendar(dados)


@pytest.mark.parametrize("valor", [None, "", "dry_run", "sim", "true", "CRIAR_REAL", " criar_real"])
def test_criar_de_verdade_so_com_o_valor_exato_da_config(valor):
    ambiente = {} if valor is None else {CFG.variavel_modo: valor}
    assert criacao_ligada(ambiente, CFG) is False
    assert criacao_ligada({CFG.variavel_modo: CFG.valor_que_cria}, CFG) is True


class ServidorFalso:
    redirect_uri = "http://127.0.0.1:5555/"
    url = ""

    def __call__(self, *_args):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def abrir(self, url: str) -> None:
        self.url = url

    def esperar(self, _segundos: float, state: str) -> str:
        return urlencode({"code": "c", "state": state})


def _autorizar(chave, escopo):
    servidor = ServidorFalso()
    with respx.mock() as mock:
        mock.post(CFG.url_token).respond(
            200, json={"access_token": "a", "refresh_token": "r", "scope": escopo}
        )
        try:
            autorizar_calendar(CFG, chave, CLIENTE, servidor.abrir, servidor)
        finally:
            pedido = parse_qs(urlsplit(servidor.url).query)
    return pedido


def test_autorizacao_pede_so_eventos_e_grava_no_keychain_proprio():
    chave = ChaveFalsa()
    pedido = _autorizar(chave, ESCOPO)
    assert pedido["scope"] == [ESCOPO]
    assert "include_granted_scopes" not in pedido
    assert chave.gravados == ["r"]


def test_autorizacao_com_escopo_a_mais_nao_grava_token():
    chave = ChaveFalsa()
    with pytest.raises(EscopoProibido):
        _autorizar(chave, f"{ESCOPO} https://www.googleapis.com/auth/gmail.modify")
    assert chave.gravados == []
