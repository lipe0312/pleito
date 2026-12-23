from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from src.config import carregar
from src.painel import repositorio as modulo_repositorio
from src.painel.repositorio import RepositorioBanco, corte_de_vaga_boa, intervalo_do_dia

FUSO = ZoneInfo(carregar("painel")["fuso"])
SEM_LIMITE = 1000
RESULTADO = {"justificativa": "Motivo ficticio", "alertas": ["possivel_golpe"]}


@pytest.fixture
def dia_do_lote(banco):
    sufixo = uuid.uuid4().hex[:12]
    meio_dia = datetime(1990, 1, 1, 12, tzinfo=FUSO) + timedelta(days=int(sufixo[:4], 16) % 3000)
    yield sufixo, meio_dia
    banco.rollback()
    with banco.cursor() as cursor:
        cursor.execute(
            "DELETE FROM pleito.auditoria WHERE entidade = 'vaga' AND entidade_id IN "
            "(SELECT id::text FROM pleito.vaga WHERE id_externo LIKE %s)",
            (f"teste-{sufixo}%",),
        )
        cursor.execute("DELETE FROM pleito.vaga WHERE id_externo LIKE %s", (f"teste-{sufixo}%",))
    banco.commit()


def _vaga(banco, sufixo: str, nome: str, coleta: datetime, estado: str, nota: int, motivo=None):
    identificador = f"teste-{sufixo}-{nome}"
    with banco.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO pleito.vaga (
                fonte_id, id_externo, url, titulo, hash_conteudo, estado, nota,
                motivo_descarte, coletada_em
            )
            VALUES (
                (SELECT id FROM pleito.fonte WHERE slug = 'greenhouse'),
                %s, 'https://boards.exemplo.invalid/vaga', 'Vaga ficticia', %s,
                %s::pleito.estado_vaga, %s, %s, %s
            )
            RETURNING id
            """,
            (
                identificador,
                hashlib.sha256(identificador.encode()).digest(),
                estado,
                nota,
                motivo,
                coleta,
            ),
        )
        return cursor.fetchone()[0]


def _pontuacao(banco, vaga_id: int) -> None:
    with banco.cursor() as cursor:
        cursor.execute(
            "INSERT INTO pleito.auditoria (ator, acao, entidade, entidade_id, depois) "
            "VALUES ('triagem', 'pontuacao_final', 'vaga', %s, %s::jsonb)",
            (str(vaga_id), json.dumps({"resultado": RESULTADO})),
        )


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


def _repositorio(papel: str, monkeypatch) -> RepositorioBanco:
    if papel == "app":
        return RepositorioBanco("app")
    monkeypatch.setattr(modulo_repositorio, "conectar", _conectar_como_painel)
    return RepositorioBanco()


@pytest.mark.parametrize("papel", ["painel", "app"])
def test_vagas_e_descartes_do_dia_no_banco(banco, dia_do_lote, monkeypatch, papel):
    sufixo, meio_dia = dia_do_lote
    corte = corte_de_vaga_boa()
    codigo = f"teste_{sufixo}"

    def criar(nome, estado, nota, motivo=None, coleta=meio_dia):
        return _vaga(banco, sufixo, nome, coleta, estado, nota, motivo)

    triada = criar("triada", "triada", corte)
    pontuada = criar("pontuada", "pontuada", corte + 5)
    aguardando = criar("aguardando", "aguardando_aprovacao", corte + 10)
    criar("descartada", "triada", corte + 20, f"{codigo}: detalhe")
    criar("descartada-nova", "descoberta", corte + 20, codigo)
    criar("descoberta", "descoberta", corte + 20)
    criar("recusada", "rejeitada_pelo_filipe", corte + 20)
    criar("recusada-empresa", "rejeitada_pela_empresa", corte + 20)
    criar("encerrada", "encerrada", corte + 20)
    criar("fraca", "triada", corte - 1)
    criar("outro-dia", "triada", corte + 20, coleta=meio_dia - timedelta(days=1))
    _pontuacao(banco, pontuada)
    _pontuacao(banco, aguardando)
    banco.commit()

    fonte = _repositorio(papel, monkeypatch)
    do_dia = fonte.vagas_do_dia(*intervalo_do_dia(meio_dia), SEM_LIMITE)
    descartes = fonte.descartes_do_dia(*intervalo_do_dia(meio_dia))

    assert [vaga.id for vaga in do_dia.vagas] == [aguardando, pontuada, triada]
    assert do_dia.total == 3
    assert [vaga.pontuada for vaga in do_dia.vagas] == [True, True, False]
    assert do_dia.vagas[0].justificativa == RESULTADO["justificativa"]
    assert do_dia.vagas[0].alertas == ("possivel_golpe",)
    assert do_dia.vagas[2].justificativa is None
    assert descartes == {codigo: 2}
