from __future__ import annotations

import html
import re
from datetime import timedelta
from pathlib import Path

import httpx
import psycopg
import pytest
import respx
from fastapi.testclient import TestClient

from src.calendar.agenda import Agenda, estado_das_acoes
from src.calendar.cliente import Estado, criar_evento
from src.calendar.repositorio import (
    CRIAR,
    INCERTO,
    PEDIR,
    RECUSAR,
    SIMULAR,
    CompromissosEmMemoria,
)
from src.config import carregar
from src.painel.app import criar_app
from src.painel.repositorio import RepositorioBanco, RepositorioFicticio
from tests.apoio_calendar import (
    AGORA,
    CFG,
    CLIENTE,
    DADOS,
    ChaveFalsa,
    compromisso,
    devolve_o_mesmo_id,
    rota_do_evento,
    rota_do_token,
)
from tests.apoio_painel_telas import CABECALHO, FIXTURE, ORIGEM

TEXTOS = carregar("calendar")["tela"]


def _criar(corpo):
    return criar_evento(corpo, CFG, ChaveFalsa(), CLIENTE)


def _montar(*compromissos, ligada=False, repositorio=None):
    memoria = repositorio or CompromissosEmMemoria(list(compromissos))
    agenda = Agenda(memoria, CFG, ligada=lambda: ligada, criar=_criar)
    aplicacao = criar_app(
        repositorio=RepositorioFicticio.de_dados({}, AGORA),
        relogio=lambda: AGORA,
        agenda=agenda,
    )
    return TestClient(aplicacao, base_url=ORIGEM), memoria


def _token(cliente) -> dict[str, str]:
    pagina = cliente.get("/entrevistas").text
    return {CABECALHO: re.search(rf'"{CABECALHO}": "([^"]+)"', pagina).group(1)}


def _clicar(cliente, ident=1, **opcoes):
    return cliente.post(f"/entrevistas/{ident}/calendar", headers=_token(cliente), **opcoes)


def _acoes(memoria) -> list[str]:
    return [registro.acao for registro in memoria.registros]


def test_tela_mostra_o_que_sera_criado_e_diz_que_e_simulacao():
    cliente, _ = _montar(compromisso())
    texto = html.unescape(cliente.get("/entrevistas").text)
    assert "Estagio em Engenharia de Software (Empresa Exemplo)" in texto
    assert "12/11/2026" in texto
    assert "14:00" in texto and "15:00" in texto
    assert TEXTOS["efeito_simulacao"] in texto
    assert TEXTOS["botao_simular"] in texto
    assert TEXTOS["botao_criar"] not in texto
    assert 'aria-current="page">Entrevistas' in texto


def test_tela_avisa_fuso_e_duracao_presumidos_antes_do_clique():
    presumida = {"inicio": DADOS["inicio"], "fuso": DADOS["fuso"], "fuso_presumido": True}
    texto = html.unescape(_montar(compromisso(entrevista=presumida))[0].get("/entrevistas").text)
    assert TEXTOS["fuso_presumido"].format(fuso="horário de Brasília") in texto
    assert TEXTOS["duracao_presumida"].format(minutos=CFG.duracao_padrao_min) in texto


def test_tela_mostra_tambem_o_horario_local_quando_o_fuso_e_outro():
    fora = {"inicio": "2026-11-12T14:00:00-05:00", "fuso": "America/New_York",
            "fuso_presumido": False}
    texto = html.unescape(_montar(compromisso(entrevista=fora))[0].get("/entrevistas").text)
    assert TEXTOS["horario_local"].format(quando="12/11 16:00") in texto


def _impedimento(motivo: str) -> str:
    rotulo = carregar("painel")["tipos_evento"]["classificar"]["rotulo"]
    return TEXTOS["impedimentos"][motivo].format(fila=rotulo)


IMPEDIDOS = [
    ({"autenticado": False}, "nao_autenticado"),
    ({"fila": "classificar"}, "em_fila"),
    ({"entrevista": None}, "sem_data"),
    ({"entrevista": {"inicio": "2026-11-01T14:00:00-03:00", "fuso": "America/Sao_Paulo"}},
     "passada"),
]


@pytest.mark.parametrize("campos,motivo", IMPEDIDOS)
def test_sem_condicao_a_tela_explica_e_nao_mostra_botao(campos, motivo):
    texto = html.unescape(_montar(compromisso(**campos), ligada=True)[0].get("/entrevistas").text)
    assert _impedimento(motivo) in texto
    assert "hx-post" not in texto


@pytest.mark.parametrize("campos,motivo", IMPEDIDOS)
def test_servidor_confere_de_novo_no_post(campos, motivo):
    with respx.mock(assert_all_called=False) as mock:
        rota = mock.route().respond(200, json={})
        cliente, memoria = _montar(compromisso(**campos), ligada=True)
        resposta = _clicar(cliente)
        assert resposta.status_code == 409
        assert _impedimento(motivo) in html.unescape(resposta.text)
        assert (rota.call_count, _acoes(memoria)) == (0, [])


def test_simulacao_nao_chama_o_google_e_fica_na_auditoria():
    with respx.mock(assert_all_called=False) as mock:
        rota = mock.route().respond(200, json={})
        cliente, memoria = _montar(compromisso())
        resposta = _clicar(cliente)
        assert resposta.status_code == 200
        assert TEXTOS["resultados"]["simulado"] in html.unescape(resposta.text)
        assert (rota.call_count, _acoes(memoria)) == (0, [SIMULAR])


def test_ligado_cria_uma_vez_e_o_segundo_clique_nao_sai():
    with respx.mock() as mock:
        rota_do_token(mock)
        rota = rota_do_evento(mock, devolve_o_mesmo_id)
        cliente, memoria = _montar(compromisso(), ligada=True)
        assert TEXTOS["efeito_criar"] in html.unescape(cliente.get("/entrevistas").text)
        primeira, segunda = _clicar(cliente), _clicar(cliente)
        assert (primeira.status_code, segunda.status_code) == (200, 409)
        assert rota.call_count == 1
        assert _acoes(memoria) == [PEDIR, CRIAR]
        assert "hx-post" not in cliente.get("/entrevistas").text


def test_dois_emails_da_mesma_entrevista_criam_um_evento_so():
    with respx.mock() as mock:
        rota_do_token(mock)
        rota = rota_do_evento(mock, devolve_o_mesmo_id)
        cliente, _ = _montar(compromisso(id=1), compromisso(id=2), ligada=True)
        assert (_clicar(cliente, 1).status_code, _clicar(cliente, 2).status_code) == (200, 409)
        assert rota.call_count == 1


def test_timeout_avisa_que_pode_ter_criado_e_a_nova_tentativa_usa_o_mesmo_id():
    with respx.mock() as mock:
        rota_do_token(mock)
        rota = rota_do_evento(mock, [httpx.ReadTimeout("t"), httpx.Response(409)])
        cliente, memoria = _montar(compromisso(), ligada=True)
        resposta = html.unescape(_clicar(cliente).text)
        assert TEXTOS["resultados"]["incerto"] in resposta
        assert TEXTOS["botao_repetir"] in html.unescape(cliente.get("/entrevistas").text)
        assert TEXTOS["resultados"]["ja_existia"] in html.unescape(_clicar(cliente).text)
        corpos = [chamada.request.content for chamada in rota.calls]
        assert len(corpos) == 2 and corpos[0] == corpos[1]
        assert _acoes(memoria) == [PEDIR, INCERTO, PEDIR, CRIAR]


def test_recusa_do_google_explica_e_deixa_tentar_de_novo():
    with respx.mock() as mock:
        rota_do_token(mock)
        rota_do_evento(mock, [httpx.Response(403)])
        cliente, memoria = _montar(compromisso(), ligada=True)
        resposta = html.unescape(_clicar(cliente).text)
        assert TEXTOS["resultados"]["sem_acesso"] in resposta
        assert "hx-post" in resposta
        assert _acoes(memoria) == [PEDIR, RECUSAR]


SELO_INCERTO = TEXTOS["selos"]["incerto"]["rotulo"]
SELO_CRIADO = TEXTOS["selos"]["criado"]["rotulo"]


@pytest.mark.parametrize(
    "acoes,estado",
    [
        ([], None),
        ([PEDIR], Estado.INCERTO),
        ([PEDIR, RECUSAR], None),
        ([PEDIR, INCERTO], Estado.INCERTO),
        ([PEDIR, INCERTO, PEDIR, RECUSAR], Estado.INCERTO),
        ([PEDIR, PEDIR, RECUSAR], Estado.INCERTO),
        ([PEDIR, PEDIR, RECUSAR, RECUSAR], None),
        ([PEDIR, PEDIR, CRIAR, RECUSAR], Estado.CRIADO),
        ([PEDIR, CRIAR, PEDIR, INCERTO], Estado.CRIADO),
        ([PEDIR, INCERTO, PEDIR, CRIAR, PEDIR, RECUSAR], Estado.CRIADO),
    ],
)
def test_criar_prevalece_e_recusar_so_encerra_o_proprio_pedido(acoes, estado):
    assert estado_das_acoes({acao: acoes.count(acao) for acao in acoes}) is estado


def test_timeout_e_depois_falha_de_token_mantem_confira_a_agenda():
    with respx.mock() as mock:
        mock.post(CFG.url_token).mock(
            side_effect=[
                httpx.Response(200, json={"access_token": "a"}),
                httpx.Response(400, json={"error": "invalid_grant"}),
            ]
        )
        rota_do_evento(mock, [httpx.ReadTimeout("t")])
        cliente, memoria = _montar(compromisso(), ligada=True)
        _clicar(cliente)
        resposta = html.unescape(_clicar(cliente).text)
        assert _acoes(memoria) == [PEDIR, INCERTO, PEDIR, RECUSAR]
        assert TEXTOS["resultados"]["sem_autorizacao"] in resposta
        assert TEXTOS["estados"]["incerto"] in resposta
        for texto in (resposta, html.unescape(cliente.get("/entrevistas").text)):
            assert SELO_INCERTO in texto


def test_duas_abas_a_recusa_de_uma_nao_apaga_o_evento_que_a_outra_criou():
    memoria = CompromissosEmMemoria([compromisso()])

    def criar_enquanto_a_outra_aba_cria(corpo):
        memoria.registrar(PEDIR, corpo["id"], {})
        memoria.registrar(CRIAR, corpo["id"], {})
        return criar_evento(corpo, CFG, ChaveFalsa(None), CLIENTE)

    agenda = Agenda(memoria, CFG, lambda: True, criar_enquanto_a_outra_aba_cria)
    resposta = agenda.clicar(1, AGORA)
    assert _acoes(memoria)[-1] == RECUSAR
    assert resposta.item.estado is Estado.CRIADO
    assert agenda.itens(AGORA)[0].estado is Estado.CRIADO


def _novo(**campos):
    return compromisso(email_mais_novo=compromisso().recebido_em + timedelta(hours=2), **campos)


def test_email_mais_novo_da_mesma_vaga_avisa_com_a_data_e_nao_bloqueia():
    cliente, memoria = _montar(_novo())
    texto = html.unescape(cliente.get("/entrevistas").text)
    assert TEXTOS["email_mais_novo"].format(quando="05/11 11:00") in texto
    assert _clicar(cliente).status_code == 200
    assert _acoes(memoria) == [SIMULAR]


def test_sem_email_mais_novo_nao_ha_aviso():
    texto = html.unescape(_montar(compromisso())[0].get("/entrevistas").text)
    assert TEXTOS["email_mais_novo"].split("{")[0] not in texto


def test_evento_ja_criado_com_email_mais_novo_manda_ajustar_a_agenda():
    cliente, memoria = _montar(_novo(), ligada=True)
    with respx.mock() as mock:
        rota_do_token(mock)
        rota_do_evento(mock, devolve_o_mesmo_id)
        _clicar(cliente)
    texto = html.unescape(cliente.get("/entrevistas").text)
    assert SELO_CRIADO in texto
    assert TEXTOS["email_mais_novo_criado"].format(quando="05/11 11:00") in texto


def test_resultado_do_clique_recebe_o_foco_e_a_pagina_nao_rouba_o_foco():
    cliente, memoria = _montar(compromisso())
    assert re.search(r'role="status" tabindex="-1" autofocus', _clicar(cliente).text)
    assert re.search(r'role="status" tabindex="-1" autofocus', _clicar(cliente, 99).text)
    cliente, _ = _montar(ligada=True, repositorio=memoria)
    with respx.mock() as mock:
        rota_do_token(mock)
        rota_do_evento(mock, devolve_o_mesmo_id)
        _clicar(cliente)
    pagina = cliente.get("/entrevistas").text
    assert SELO_CRIADO in pagina
    assert "autofocus" not in pagina


def test_cada_botao_e_descrito_pelo_titulo_da_sua_linha():
    pagina = _montar(compromisso(id=1), compromisso(id=2, vaga_id=11))[0].get("/entrevistas").text
    descritos = re.findall(r'<button[^>]*aria-describedby="([^"]+)"', pagina)
    assert descritos == ["entrevista-1-titulo", "entrevista-2-titulo"]
    for alvo in descritos:
        assert pagina.count(f'id="{alvo}"') == 1


def test_avisos_de_presumido_tem_destaque_e_prefixo():
    presumida = {"inicio": DADOS["inicio"], "fuso": DADOS["fuso"], "fuso_presumido": True}
    pagina = _montar(compromisso(entrevista=presumida))[0].get("/entrevistas").text
    assert len(re.findall(r'<p class="presumido">Presumido: ', pagina)) == 2
    assert "(horário de Brasília)" in pagina


@pytest.mark.parametrize("fila", ["classificar", "suspeito"])
def test_fila_aparece_com_o_rotulo_que_o_painel_ja_usa(fila):
    rotulo = carregar("painel")["tipos_evento"][fila]["rotulo"]
    texto = html.unescape(_montar(compromisso(fila=fila))[0].get("/entrevistas").text)
    assert f'"{rotulo}"' in texto


def test_auditoria_nao_guarda_titulo_nem_empresa():
    cliente, memoria = _montar(compromisso())
    _clicar(cliente)
    assert set(memoria.registros[0].depois) == {"evento_email_id", "vaga_id", "inicio", "fim"}


class SemAuditoria(CompromissosEmMemoria):
    def registrar(self, *_args) -> None:
        raise psycopg.OperationalError("banco fora")


@pytest.mark.parametrize("ligada", [True, False])
def test_sem_auditoria_nada_sai(ligada):
    with respx.mock(assert_all_called=False) as mock:
        rota = mock.route().respond(200, json={})
        cliente, _ = _montar(ligada=ligada, repositorio=SemAuditoria([compromisso()]))
        resposta = _clicar(cliente)
        assert resposta.status_code == 422
        assert TEXTOS["resultados"]["sem_banco"] in html.unescape(resposta.text)
        assert rota.call_count == 0


class FalhaNoFim(CompromissosEmMemoria):
    def registrar(self, acao, *args) -> None:
        if acao != PEDIR:
            raise psycopg.OperationalError("banco fora")
        super().registrar(acao, *args)


def test_auditoria_que_falha_depois_do_timeout_ainda_manda_conferir_a_agenda():
    with respx.mock() as mock:
        rota_do_token(mock)
        rota_do_evento(mock, [httpx.ReadTimeout("t")])
        cliente, _ = _montar(ligada=True, repositorio=FalhaNoFim([compromisso()]))
        assert SELO_INCERTO in html.unescape(_clicar(cliente).text)


def test_auditoria_que_falha_depois_de_criar_nao_esconde_o_evento():
    with respx.mock() as mock:
        rota_do_token(mock)
        rota_do_evento(mock, devolve_o_mesmo_id)
        cliente, _ = _montar(ligada=True, repositorio=FalhaNoFim([compromisso()]))
        assert TEXTOS["resultados"]["criado"] in html.unescape(_clicar(cliente).text)


def test_post_sem_csrf_ou_de_outra_origem_e_recusado():
    cliente, memoria = _montar(compromisso())
    assert cliente.post("/entrevistas/1/calendar").status_code == 403
    cabecalhos = _token(cliente) | {"Origin": "https://outro.example"}
    assert cliente.post("/entrevistas/1/calendar", headers=cabecalhos).status_code == 403
    assert _acoes(memoria) == []


def test_get_nao_muda_nada_e_nao_existe_na_rota_de_criar():
    cliente, memoria = _montar(compromisso(), ligada=True)
    cliente.get("/entrevistas")
    assert cliente.get("/entrevistas/1/calendar").status_code == 405
    assert _acoes(memoria) == []


def test_entrevista_que_nao_existe_devolve_404():
    resposta = _clicar(_montar(compromisso())[0], 99)
    assert resposta.status_code == 404
    assert TEXTOS["resultados"]["inexistente"] in html.unescape(resposta.text)


def test_texto_do_email_sai_escapado_e_sem_link():
    ataque = "<script>alert('x')</script> https://golpe.example www.golpe.example"
    cliente, _ = _montar(compromisso(vaga=ataque, empresa=ataque, dominio="golpe.example"))
    for texto in (cliente.get("/entrevistas").text, _clicar(cliente).text):
        assert "<script>alert" not in texto
        assert "golpe" in texto
        assert not re.search(r'href="[^"]*golpe', texto)


def test_sem_entrevista_a_tela_diz_quando_aparece():
    assert TEXTOS["vazio"] in html.unescape(_montar()[0].get("/entrevistas").text)


def test_banco_fora_do_ar_devolve_503_sem_detalhe():
    class Quebrado(CompromissosEmMemoria):
        def listar(self, *_args):
            raise psycopg.OperationalError("senha errada no host tal")

    resposta = _montar(repositorio=Quebrado([]))[0].get("/entrevistas")
    assert resposta.status_code == 503
    assert "senha errada" not in resposta.text


def test_painel_ficticio_nunca_cria_mesmo_com_o_modo_real_no_ambiente(monkeypatch):
    from src.painel import __main__ as painel

    monkeypatch.setenv(CFG.variavel_modo, CFG.valor_que_cria)
    aplicacoes = []
    monkeypatch.setattr(painel.uvicorn, "run", lambda app, **_: aplicacoes.append(app))
    painel.main(["--ficticio", str(FIXTURE)])
    cliente = TestClient(aplicacoes[0], base_url=ORIGEM)
    with respx.mock(assert_all_called=False) as mock:
        rota = mock.route().respond(200, json={})
        resposta = _clicar(cliente, 301)
        assert TEXTOS["resultados"]["simulado"] in html.unescape(resposta.text)
        assert rota.call_count == 0


def test_agenda_real_segue_o_ambiente_e_o_padrao_e_simular(monkeypatch):
    monkeypatch.delenv(CFG.variavel_modo, raising=False)
    agenda = Agenda.do_banco()
    assert agenda.ligada() is False
    monkeypatch.setenv(CFG.variavel_modo, CFG.valor_que_cria)
    assert agenda.ligada() is True
    assert criar_app(repositorio=RepositorioBanco()) is not None


def test_modulo_do_calendar_nao_le_o_corpo_do_email():
    fontes = "".join(c.read_text(encoding="utf-8") for c in Path("src/calendar").glob("*.py"))
    assert "remetente" not in fontes
