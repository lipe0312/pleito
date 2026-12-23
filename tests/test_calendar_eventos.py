from __future__ import annotations

import re
from datetime import timedelta

import pytest

from src.calendar.eventos import Impedimento, avaliar, corpo_do_evento, limpar_texto
from tests.apoio_calendar import AGORA, CFG, DADOS, compromisso


def _corpo(**campos) -> dict:
    achado = compromisso(**campos)
    return corpo_do_evento(achado, avaliar(achado, AGORA, CFG), CFG)


def test_entrevista_marcada_autenticada_e_fora_de_fila_pode_criar():
    proposta = avaliar(compromisso(), AGORA, CFG)
    assert proposta.inicio.isoformat() == DADOS["inicio"]
    assert proposta.fim.isoformat() == DADOS["fim"]
    assert proposta.duracao_presumida is False


@pytest.mark.parametrize(
    "campos,esperado",
    [
        ({"autenticado": False}, Impedimento.NAO_AUTENTICADO),
        ({"fila": "classificar"}, Impedimento.EM_FILA),
        ({"fila": "suspeito"}, Impedimento.EM_FILA),
        ({"vaga_id": None}, Impedimento.EM_FILA),
        ({"entrevista": None}, Impedimento.SEM_DATA),
        ({"entrevista": {}}, Impedimento.SEM_DATA),
        ({"entrevista": "2026-11-12"}, Impedimento.SEM_DATA),
        ({"entrevista": DADOS | {"inicio": "2026-11-12T14:00:00"}}, Impedimento.SEM_DATA),
        ({"entrevista": DADOS | {"inicio": 5}}, Impedimento.SEM_DATA),
        ({"entrevista": DADOS | {"fuso": "Lugar/Nenhum"}}, Impedimento.SEM_DATA),
        ({"entrevista": DADOS | {"fuso": "../../etc/passwd"}}, Impedimento.SEM_DATA),
        ({"entrevista": DADOS | {"fim": DADOS["inicio"]}}, Impedimento.SEM_DATA),
        ({"entrevista": DADOS | {"fim": "2026-11-20T15:00:00-03:00"}}, Impedimento.SEM_DATA),
        (
            {
                "entrevista": DADOS
                | {"inicio": "2026-11-05T17:00:00-03:00", "fim": "2026-11-05T18:30:00-03:00"}
            },
            Impedimento.PASSADA,
        ),
    ],
)
def test_sem_as_condicoes_nao_pode_criar(campos, esperado):
    assert avaliar(compromisso(**campos), AGORA, CFG) is esperado


def test_sem_fim_usa_a_duracao_do_email_ou_a_da_config():
    so_inicio = {chave: valor for chave, valor in DADOS.items() if chave != "fim"}
    escrita = avaliar(compromisso(entrevista=so_inicio | {"duracao_min": 45}), AGORA, CFG)
    assert escrita.fim - escrita.inicio == timedelta(minutes=45)
    assert escrita.duracao_presumida is False
    presumida = avaliar(compromisso(entrevista=so_inicio), AGORA, CFG)
    assert presumida.fim - presumida.inicio == timedelta(minutes=CFG.duracao_padrao_min)
    assert presumida.duracao_presumida is True


def test_corpo_so_tem_os_campos_da_agenda_propria():
    corpo = _corpo()
    assert set(corpo) == {
        "id", "summary", "description", "start", "end", "visibility", "reminders",
    }
    assert corpo["start"] == {"dateTime": DADOS["inicio"], "timeZone": "America/Sao_Paulo"}
    assert corpo["visibility"] == "private"


def test_fuso_por_deslocamento_sai_sem_nome_de_zona():
    corpo = _corpo(entrevista=DADOS | {"fuso": "UTC-03:00"})
    assert corpo["start"] == {"dateTime": DADOS["inicio"]}


def test_id_e_o_mesmo_para_a_mesma_vaga_e_horario_e_vale_no_calendar():
    primeiro = _corpo()["id"]
    assert primeiro == _corpo(id=2, vaga="Titulo editado")["id"]
    em_utc = DADOS | {"inicio": "2026-11-12T17:00:00+00:00"}
    assert primeiro == _corpo(entrevista=em_utc)["id"]
    assert primeiro != _corpo(vaga_id=11)["id"]
    remarcada = DADOS | {"inicio": "2026-11-12T13:00:00-03:00"}
    assert primeiro != _corpo(entrevista=remarcada)["id"]
    assert re.fullmatch(r"[0-9a-v]{5,1024}", primeiro)


ATAQUE = (
    '<a href="https://golpe.example">Clique</a> www.golpe.example golpe.example/x '
    "golpe。example ｇｏｌｐｅ．ｅｘａｍｐｌｅ rh@golpe.example \u202e\x00\n<script>"
)


def test_texto_externo_sai_sem_html_sem_link_sem_controle_e_cortado():
    corpo = _corpo(vaga=ATAQUE * 20, empresa=ATAQUE, dominio="golpe.example")
    for campo in ("summary", "description"):
        texto = corpo[campo]
        assert not re.search(r"[<>\x00\u202e]", texto)
        assert "://" not in texto
        assert not re.search(r"\w[.。．]\w", texto)
    assert "\n" not in corpo["summary"]
    assert len(corpo["summary"]) <= 2 * CFG.texto_max_chars + 40


def test_titulo_que_vira_vazio_depois_da_limpeza_usa_o_texto_da_config():
    corpo = _corpo(vaga="<b></b>", empresa="<img src=x>")
    assert corpo["summary"] == "Entrevista: vaga sem título"


@pytest.mark.parametrize("empresa", [None, "", "<img src=x>"])
def test_titulo_sem_empresa_conhecida_nao_tem_parenteses(empresa):
    corpo = _corpo(empresa=empresa)
    assert corpo["summary"] == "Entrevista: Estagio em Engenharia de Software"


def test_descricao_diz_o_que_foi_presumido():
    descricao = _corpo(
        entrevista={"inicio": DADOS["inicio"], "fuso": DADOS["fuso"], "fuso_presumido": True}
    )["description"]
    assert "Fuso presumido: horário de Brasília." in descricao
    assert f"Duração presumida: {CFG.duracao_padrao_min} minutos." in descricao


def test_descricao_diz_so_o_que_foi_presumido():
    so_fuso = _corpo(entrevista=DADOS | {"fuso_presumido": True})["description"]
    assert "Fuso presumido" in so_fuso and "Duração presumida" not in so_fuso
    assert "presumid" not in _corpo()["description"].lower()


def test_limpar_texto_corta_e_mantem_acento():
    assert limpar_texto("Estágio  em\tDados", 100) == "Estágio em Dados"
    assert len(limpar_texto("x" * 500, 50)) == 50
