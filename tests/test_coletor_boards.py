from __future__ import annotations

import httpx
import pytest
import respx
from apoio_rotina import aplicar, configuracao, robots

from src.coletor.ashby import FonteAshby
from src.coletor.contratos import MotivoNoGo
from src.coletor.greenhouse import FonteGreenhouse
from tests.apoio_ats import sem_espera

BOARDS = ["primeiro", "segundo", "terceiro"]
FORA = "https://fora.exemplo.invalid/vagas"
DESTINO_GREENHOUSE = "https://job-boards.greenhouse.io/x/jobs"


def _payload_greenhouse(board: str) -> dict:
    url = f"https://boards.greenhouse.io/{board}/jobs/1"
    return {"jobs": [{"id": f"{board}-1", "title": "Estagio em Backend", "absolute_url": url}]}


def _payload_ashby(board: str) -> dict:
    url = f"https://jobs.ashbyhq.com/{board}/1"
    return {"jobs": [{"id": f"{board}-1", "title": "Estagio em Backend", "jobUrl": url}]}


FONTES = {
    "greenhouse": (
        FonteGreenhouse,
        "boards-api.greenhouse.io",
        "https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true",
        _payload_greenhouse,
    ),
    "ashby": (
        FonteAshby,
        "api.ashbyhq.com",
        "https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=false",
        _payload_ashby,
    ),
}

FALHAS = {
    "timeout": ({"side_effect": httpx.ReadTimeout("estourou")}, "ReadTimeout"),
    "dominio": (
        {"return_value": httpx.Response(302, headers={"location": FORA})},
        "DominioNaoPermitido",
    ),
    "json": ({"return_value": httpx.Response(200, text="<html>nao e json")}, "JSONDecodeError"),
}


@pytest.fixture(autouse=True)
def ambiente_de_teste(monkeypatch):
    aplicar(monkeypatch, configuracao([], boards=BOARDS))
    sem_espera(monkeypatch)


def _boards(mock, fonte: str, falha: dict):
    _, host, url, payload = FONTES[fonte]
    robots(mock, host)
    for board in BOARDS:
        rota = mock.get(url.format(board=board))
        if board == "segundo":
            rota.mock(**falha)
        else:
            rota.respond(200, json=payload(board))


@pytest.mark.parametrize("fonte", FONTES)
@pytest.mark.parametrize("nome", FALHAS)
def test_falha_no_segundo_board_nao_derruba_os_outros(fonte, nome):
    falha, erro = FALHAS[nome]
    with respx.mock(assert_all_called=False) as mock:
        _boards(mock, fonte, falha)
        fora = mock.get(FORA).respond(200, json={})
        resultado = FONTES[fonte][0](client=httpx.Client()).coletar(100)
        assert not fora.called
    assert [v.empresa for v in resultado.vagas] == ["primeiro", "terceiro"]
    assert resultado.evidencia["falhas"]["segundo"].startswith(erro)
    assert resultado.erro is None


@pytest.mark.parametrize("fonte", FONTES)
def test_todos_os_boards_fora_do_ar_continua_sendo_bloqueio_http(fonte):
    _, host, url, _ = FONTES[fonte]
    with respx.mock() as mock:
        robots(mock, host)
        for board in BOARDS:
            mock.get(url.format(board=board)).mock(side_effect=httpx.ConnectError("sem rede"))
        resultado = FONTES[fonte][0](client=httpx.Client()).coletar(100)
    assert resultado.motivos == [MotivoNoGo.BLOQUEIO_HTTP]
    assert sorted(resultado.evidencia["falhas"]) == sorted(BOARDS)


def test_robots_que_proibe_o_destino_do_redirect_nao_e_engolido(monkeypatch):
    config = configuracao([], boards=BOARDS)
    config["fontes"]["greenhouse"]["dominios"].append("job-boards.greenhouse.io")
    aplicar(monkeypatch, config)
    _, host, url, payload = FONTES["greenhouse"]
    with respx.mock(assert_all_called=False) as mock:
        robots(mock, host)
        mock.get("https://job-boards.greenhouse.io/robots.txt").respond(
            200, text="User-agent: *\nDisallow: /\n"
        )
        mock.get(url.format(board="primeiro")).respond(200, json=payload("primeiro"))
        mock.get(url.format(board="segundo")).respond(
            302, headers={"location": DESTINO_GREENHOUSE}
        )
        terceiro = mock.get(url.format(board="terceiro")).respond(200, json=payload("terceiro"))
        resultado = FonteGreenhouse(client=httpx.Client()).coletar(100)
        assert not terceiro.called
    assert "robots" in resultado.erro
    assert [v.empresa for v in resultado.vagas] == ["primeiro"]
