from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from src.calendar import repositorio as modulo
from src.calendar.configuracao import configuracao_calendar
from src.calendar.eventos import Proposta, avaliar
from src.calendar.repositorio import CRIAR, ENTIDADE, PEDIR, SIMULAR, CompromissosNoBanco
from src.db.conexao import conectar
from src.email.classificador import classificar
from src.email.modelo import Email
from src.email.repositorio import EmailRecebido, gravar_evento
from tests.test_banco_eventos_email import APROVADA, _vaga, sufixo  # noqa: F401

CFG = configuracao_calendar()
RECEBIDO_EM = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
CORPO = "Sua entrevista será em 12/11/2026 às 14h. Sala https://sala.example/segredo"


def _conectar_como_painel(componente: str):
    assert componente == "painel"
    psycopg = pytest.importorskip("psycopg")
    conexao = psycopg.connect(
        host=os.getenv("POSTGRES_HOST"),
        port=int(os.getenv("POSTGRES_PORT")),
        dbname=os.getenv("POSTGRES_DB"),
        user=os.getenv("POSTGRES_USER"),
        password=os.getenv("POSTGRES_PASSWORD"),
    )
    conexao.execute("SET ROLE pleito_painel")
    conexao.commit()
    return conexao


@pytest.fixture
def compromissos(monkeypatch) -> CompromissosNoBanco:
    monkeypatch.setattr(modulo, "conectar", _conectar_como_painel)
    return CompromissosNoBanco(CFG)


def _gravar(banco, sufixo: str, autenticacao: str = APROVADA) -> int:  # noqa: F811
    vaga_id = _vaga(banco, sufixo, "aplicada_confirmada")
    email = Email(
        "Gupy <no-reply@gupy.com.br>", "Convite para entrevista", CORPO, autenticacao=autenticacao
    )
    recebido = EmailRecebido(f"teste-{sufixo}-m", email, RECEBIDO_EM)
    with conectar("app") as conexao:
        return gravar_evento(conexao, recebido, classificar(email), vaga_id).evento_id


def test_data_extraida_vai_para_o_payload_e_o_painel_le(banco, sufixo, compromissos):  # noqa: F811
    evento_id = _gravar(banco, sufixo)
    achado = compromissos.um(evento_id)
    assert achado.entrevista == {
        "inicio": "2026-11-12T14:00:00-03:00",
        "fuso": "America/Sao_Paulo",
        "fuso_presumido": True,
    }
    assert isinstance(avaliar(achado, RECEBIDO_EM, CFG), Proposta)
    listados = compromissos.listar(RECEBIDO_EM - timedelta(days=1))
    assert evento_id in {compromisso.id for compromisso in listados}


def test_payload_no_banco_nao_guarda_trecho_do_email(banco, sufixo):  # noqa: F811
    evento_id = _gravar(banco, sufixo)
    with banco.cursor() as cursor:
        cursor.execute(
            "SELECT payload::text FROM pleito.evento_email WHERE id = %s", (evento_id,)
        )
        assert "sala" not in cursor.fetchone()[0].lower()


def test_email_nao_autenticado_fica_sem_data(banco, sufixo, compromissos):  # noqa: F811
    achado = compromissos.um(_gravar(banco, sufixo, ""))
    assert achado is None or achado.entrevista is None


def test_email_mais_novo_da_mesma_vaga_aparece_mesmo_em_fila(banco, sufixo, compromissos):  # noqa: F811
    evento_id = _gravar(banco, sufixo)
    assert compromissos.um(evento_id).email_mais_novo is None
    vaga_id = compromissos.um(evento_id).vaga_id
    email = Email("Gupy <no-reply@gupy.com.br>", "Aviso", "Precisamos cancelar.", "", APROVADA)
    novo = RECEBIDO_EM + timedelta(days=1)
    with conectar("app") as conexao:
        recebido = EmailRecebido(f"teste-{sufixo}-novo", email, novo)
        gravado = gravar_evento(conexao, recebido, classificar(email), vaga_id)
    assert gravado.decisao.fila is not None
    assert compromissos.um(evento_id).email_mais_novo == novo


def test_painel_registra_e_conta_as_acoes_sem_contar_simulacao(banco, compromissos):
    identificador = f"teste-{uuid.uuid4().hex}"
    try:
        assert compromissos.contar_acoes([identificador]) == {}
        for acao in (PEDIR, PEDIR, CRIAR, SIMULAR):
            compromissos.registrar(acao, identificador, {"vaga_id": 1})
        assert compromissos.contar_acoes([identificador]) == {
            identificador: {PEDIR: 2, CRIAR: 1}
        }
    finally:
        with banco.cursor() as cursor:
            cursor.execute(
                "DELETE FROM pleito.auditoria WHERE entidade = %s AND entidade_id = %s",
                (ENTIDADE, identificador),
            )
        banco.commit()
