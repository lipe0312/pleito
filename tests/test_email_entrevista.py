from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from src.email.classificador import classificar
from src.email.entrevista import extrair_entrevista
from src.email.eventos import decidir, politica
from src.email.modelo import Classificacao, Email, Etapa, Motivo
from src.email.repositorio import EmailRecebido, dados_da_entrevista

RECEBIDO_EM = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
GUPY = "Gupy <no-reply@gupy.com.br>"
EXTERIOR = "Recruiting <jobs@empresa-exemplo.example>"
APROVADA = "mx.google.com; spf=pass; dkim=pass; dmarc=pass"


def _extrair(corpo: str, remetente: str = GUPY, assunto: str = "Convite para entrevista"):
    return extrair_entrevista(Email(remetente, assunto, corpo), RECEBIDO_EM)


@pytest.mark.parametrize(
    "corpo",
    [
        "Olá, sua entrevista será no dia 12/11/2026 às 14:00.",
        "Olá, sua entrevista será no dia 12/11 às 14h.",
        "Sua entrevista: quinta-feira, 12 de novembro de 2026, às 14h00.",
        "Sua entrevista: 12 de nov. às 14 horas.",
        "Sua entrevista foi marcada.\nData: 12/11/2026\nHorário: 14h",
        "Entrevista às 14h do dia 12/11 (quinta-feira).",
        "Entrevista em 2026-11-12 às 14:00.",
        "Entrevista dia 12/11 às 2h da tarde.",
    ],
)
def test_data_em_portugues_vira_inicio_com_fuso_presumido(corpo):
    achada = _extrair(corpo)
    assert achada.inicio.isoformat() == "2026-11-12T14:00:00-03:00"
    assert achada.fuso == "America/Sao_Paulo"
    assert achada.fuso_presumido is True


@pytest.mark.parametrize(
    "corpo",
    [
        "Your interview is on November 12, 2026 at 2:00 PM ET.",
        "Your interview is on Thursday, Nov 12th at 2pm EST.",
        "Your interview is on 12 November 2026 at 14:00 (UTC-5).",
        "Your interview is at 2 p.m. ET on the 12th of November.",
    ],
)
def test_data_em_ingles_com_fuso_escrito(corpo):
    achada = _extrair(corpo, EXTERIOR, "Interview invitation")
    assert achada.inicio.astimezone(UTC).isoformat() == "2026-11-12T19:00:00+00:00"
    assert achada.fuso_presumido is False


@pytest.mark.parametrize("escrito", ["14h (horário de Brasília)", "14:00 BRT", "14h GMT-3"])
def test_fuso_do_brasil_escrito_nao_e_presumido(escrito):
    achada = _extrair(f"Entrevista em 12/11 às {escrito}.")
    assert achada.inicio.astimezone(UTC).hour == 17
    assert achada.fuso_presumido is False


@pytest.mark.parametrize(
    "corpo,fim",
    [
        ("Entrevista em 12/11 das 14h às 15h30.", "15:30"),
        ("Entrevista em 12/11, 14:00 - 14:45.", "14:45"),
        ("Interview on November 12, 2-3pm BRT.", "15:00"),
        ("Interview on November 12, 11:00 - 1:00 PM BRT.", "13:00"),
    ],
)
def test_intervalo_vira_inicio_e_fim(corpo, fim):
    achada = _extrair(corpo)
    assert achada.fim.strftime("%H:%M") == fim
    assert achada.duracao_min is None
    assert achada.inicio < achada.fim


@pytest.mark.parametrize(
    "trecho,minutos",
    [
        ("Duração: 45 minutos.", 45),
        ("Com duração de 1 hora.", 60),
        ("It is a 30-minute interview.", 30),
        ("Duração prevista de 1h30.", 90),
        ("Chegue 15 minutos antes.", None),
    ],
)
def test_duracao_so_quando_o_texto_fala_da_duracao(trecho, minutos):
    achada = _extrair(f"Entrevista em 12/11 às 14h. {trecho}")
    assert achada.duracao_min == minutos
    assert achada.fim is None


@pytest.mark.parametrize(
    "corpo",
    [
        "Entrevista agendada. Responda até dia 10 às 18h.",
        "Escolha seu horário de entrevista até 10/11 às 18h.",
        "Prazo para agendar a entrevista: 10/11/2026 às 18:00.",
        "10/11 às 18h é o prazo para responder.",
        "Please schedule your interview by November 10 at 6 PM BRT.",
        "Please reply by 6pm BRT on November 10.",
        "Reply no later than November 10, 2026, 18:00 BRT.",
        "Você tem até as 18h do dia 10/11 para escolher o horário da entrevista.",
        "Finalize o agendamento da entrevista em 10/11 às 18h, no máximo.",
        "Agende a entrevista em 10/11 às 18h, no máximo.",
        "As inscrições vão de 10/11 às 18h.",
        "Webinar da empresa em 12/11 às 19h. Vamos agendar uma entrevista em breve.",
        "Sua entrevista não será em 12/11 às 14h.",
    ],
)
def test_data_de_prazo_ou_de_outro_compromisso_nao_e_entrevista(corpo):
    assert _extrair(corpo) is None


@pytest.mark.parametrize(
    "corpo",
    [
        "Sua entrevista será em 12/11 às 14h. Confirme até dia 10 às 18h.",
        "Sua entrevista será em 12/11 às 14h. Confirme até 10/11 às 18h.",
        "Confirme até 10/11 às 18h. Sua entrevista será em 12/11 às 14h.",
        "Your interview is on November 12 at 2pm BRT. Reply by November 10, 6pm.",
    ],
)
def test_prazo_ao_lado_nao_atrapalha_a_data_da_entrevista(corpo):
    achada = _extrair(corpo)
    assert achada.inicio.astimezone(UTC).isoformat() == "2026-11-12T17:00:00+00:00"


@pytest.mark.parametrize(
    "corpo",
    [
        "Entrevista em 12/11 às 14h ou 13/11 às 14h.",
        "Entrevista em 12/11 às 14h ou às 16h.",
        "Entrevista entre 12 e 14 de novembro às 14h.",
        "Interview on November 12-14 at 2pm BRT.",
        "A entrevista de 12/11 às 14h passou para 13/11 às 10h.",
        "Entrevista dia 12 às 14h.",
        "Entrevista dia 12 às 14h. A vaga abre em 20/11.",
        "Entrevista amanhã às 14h. A turma começa em 20/11.",
        "Entrevista na sexta-feira, 12/11, às 14h.",
        "A entrevista de 12/11 às 14h foi cancelada.",
        "Entrevista em 12/11.",
        "Entrevista às 14h.",
        "Entrevista em 12/11 às 3h.",
        "Entrevista em 31/02 às 14h.",
        "",
    ],
)
def test_data_ambigua_incompleta_ou_repetida_nao_e_gravada(corpo):
    assert _extrair(corpo) is None


def test_dia_e_mes_trocaveis_sem_contexto_de_idioma_nao_sao_gravados():
    assert _extrair("04/12 14:00 BRT", assunto="") is None
    assert _extrair("Your interview is on 04/12 at 14:00 BRT.", assunto="Interview") is None


def test_dia_e_mes_trocaveis_em_portugues_sao_dia_mes():
    achada = _extrair("Sua entrevista será no dia 04/12 às 14h.")
    assert (achada.inicio.day, achada.inicio.month) == (4, 12)


@pytest.mark.parametrize(
    "corpo",
    [
        "Entrevista em 04/11/2026 às 14h.",
        "Entrevista em 04/11 às 14h.",
        "Entrevista em 05/11/2026 às 8h.",
        "Entrevista em 12/11/2025 às 14h.",
        "Entrevista em 12/11/2027 às 14h.",
    ],
)
def test_data_no_passado_ou_longe_demais_nao_e_gravada(corpo):
    assert _extrair(corpo) is None


def test_data_sem_ano_na_virada_do_ano_vai_para_o_ano_seguinte():
    email = Email(GUPY, "Convite para entrevista", "Sua entrevista será em 13/01 às 14h.")
    achada = extrair_entrevista(email, datetime(2026, 12, 20, 12, 0, tzinfo=UTC))
    assert achada.inicio.year == 2027


@pytest.mark.parametrize(
    "corpo",
    [
        "Obrigado pelo retorno!\n> Sua entrevista será em 12/11 às 14h.",
        "Combinado.\nEm qui., 5 de nov. de 2026 às 10:00, Pessoa Exemplo <\n"
        "rh@empresa-exemplo.example> escreveu:\nSua entrevista será em 12/11 às 14h.",
        "Thanks!\nOn Thu, Nov 5, 2026 at 10:00 AM Pessoa wrote:\nInterview Nov 12 at 2pm BRT.",
        "Certo.\n-----Mensagem original-----\nEntrevista em 12/11 às 14h.",
        "Certo.\nDe: RH\nEnviada em: 5 de novembro\nPara: Pessoa\nEntrevista em 12/11 às 14h.",
    ],
)
def test_data_de_resposta_anterior_nao_conta(corpo):
    assert _extrair(corpo) is None


def test_assunto_de_resposta_nao_conta_mas_assunto_novo_conta():
    corpo = "Olá, até breve."
    assert _extrair(corpo, assunto="Re: Entrevista marcada 12/11 às 14h") is None
    assert _extrair(corpo, assunto="Entrevista marcada 12/11 às 14h").inicio.day == 12


def test_sem_fuso_escrito_fora_do_brasil_nao_e_gravada():
    corpo = "Your interview is on November 12, 2026 at 14:00."
    assert _extrair(corpo, EXTERIOR, "Interview invitation") is None


@pytest.mark.parametrize("escrito", ["14:00 IST", "14:00 CST", "14h no horário local"])
def test_fuso_ambiguo_nao_vira_fuso_presumido(escrito):
    assert _extrair(f"Entrevista em 12/11 às {escrito}.") is None


def test_sigla_que_nao_vale_naquela_data_nao_e_gravada():
    assert _extrair("Your interview is on November 12 at 2pm EDT.", EXTERIOR) is None


def test_hora_de_12h_sem_am_nem_pm_em_ingles_nao_e_gravada():
    assert _extrair("Your interview is on November 12 at 2:00 BRT.", EXTERIOR, "Interview") is None


def test_numero_dentro_de_link_nao_e_data():
    corpo = "Sua entrevista: https://agenda.example/2026-11-12/14:00 confirme no link."
    assert _extrair(corpo) is None


def test_corpo_enorme_termina_rapido_e_sem_erro():
    assert _extrair("12/11 " * 50_000) is None


def _dados(corpo: str, autenticacao: str = APROVADA, estado: str | None = "aplicada_confirmada"):
    email = Email(GUPY, "Convite para entrevista", corpo, autenticacao=autenticacao)
    classificacao = classificar(email)
    autenticado = bool(autenticacao)
    decisao = decidir(classificacao, autenticado, estado, politica())
    recebido = EmailRecebido("m1", email, RECEBIDO_EM)
    return dados_da_entrevista(recebido, classificacao, autenticado, decisao)


def test_payload_da_entrevista_so_tem_horario_e_fuso():
    corpo = "Pessoa Exemplo, entrevista em 12/11 das 14h às 15h: https://sala.example/abc"
    dados = _dados(corpo)
    assert dados == {
        "inicio": "2026-11-12T14:00:00-03:00",
        "fim": "2026-11-12T15:00:00-03:00",
        "fuso": "America/Sao_Paulo",
        "fuso_presumido": True,
    }
    assert "sala" not in json.dumps(dados)


@pytest.mark.parametrize(
    "autenticacao,estado", [("", "aplicada_confirmada"), (APROVADA, None), (APROVADA, "encerrada")]
)
def test_email_nao_autenticado_ou_em_fila_nao_ganha_data(autenticacao, estado):
    assert _dados("Entrevista em 12/11 às 14h.", autenticacao, estado) is None


def test_autenticacao_e_conferida_mesmo_se_a_decisao_deixar_passar():
    email = Email(GUPY, "Convite para entrevista", "Entrevista em 12/11 às 14h.")
    classificacao = Classificacao(Etapa.ENTREVISTA, 1.0, Motivo.RECONHECIDO)
    decisao = decidir(classificacao, True, "aplicada_confirmada", politica())
    recebido = EmailRecebido("m1", email, RECEBIDO_EM)
    assert decisao.fila is None
    assert dados_da_entrevista(recebido, classificacao, True, decisao) is not None
    assert dados_da_entrevista(recebido, classificacao, False, decisao) is None


def test_outra_etapa_nao_ganha_data():
    email = Email(GUPY, "Teste técnico", "Teste em 12/11 às 14h.", autenticacao=APROVADA)
    classificacao = Classificacao(Etapa.TESTE, 1.0, Motivo.RECONHECIDO)
    decisao = decidir(classificacao, True, "aplicada_confirmada", politica())
    recebido = EmailRecebido("m1", email, RECEBIDO_EM)
    assert dados_da_entrevista(recebido, classificacao, True, decisao) is None
