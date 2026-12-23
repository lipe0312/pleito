from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid

import pytest
from apoio_laco import compilador_falso, configuracao, pedido, validos
from apoio_servico import AGENTE, outra_proposta, pasta_ficticia

from src.db.versao_curriculo import Origem, travar_versoes_da_vaga
from src.gerador.servico import Autor, BancoDaVaga, VersaoCriada, propor_versao

GERADOR = Autor(origem=Origem.GERADA, modelo="modelo-ficticio", prompt_versao="teste_v1")
ESPERA_S = 20


def _conexao(papel: str):
    psycopg = pytest.importorskip("psycopg")
    conexao = psycopg.connect(
        host=os.getenv("POSTGRES_HOST"),
        port=int(os.getenv("POSTGRES_PORT")),
        dbname=os.getenv("POSTGRES_DB"),
        user=os.getenv("POSTGRES_USER"),
        password=os.getenv("POSTGRES_PASSWORD"),
    )
    with conexao.cursor() as cursor:
        cursor.execute("SET search_path TO pleito, public")
        cursor.execute(psycopg.sql.SQL("SET ROLE {}").format(psycopg.sql.Identifier(papel)))
        cursor.execute("SET lock_timeout = '15s'")
    conexao.commit()
    return conexao


@pytest.fixture
def criar_vaga(banco):
    criadas = []

    def criar(estado: str = "triada") -> int:
        marca = uuid.uuid4().hex
        with banco.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO pleito.vaga (fonte_id, id_externo, url, titulo, hash_conteudo, estado)
                VALUES (
                    (SELECT id FROM pleito.fonte WHERE slug = 'greenhouse'),
                    %s, 'https://example.invalid/vaga', 'Vaga ficticia', %s,
                    %s::pleito.estado_vaga
                )
                RETURNING id
                """,
                (f"teste-servico-{marca}", hashlib.sha256(marca.encode()).digest(), estado),
            )
            criadas.append(cursor.fetchone()[0])
        banco.commit()
        return criadas[-1]

    yield criar
    banco.rollback()
    with banco.cursor() as cursor:
        cursor.execute(
            """
            DELETE FROM pleito.auditoria
            WHERE entidade = 'versao_curriculo' AND entidade_id IN (
                SELECT id::text FROM pleito.versao_curriculo WHERE vaga_id = ANY(%s)
            )
            """,
            (criadas,),
        )
        cursor.execute("DELETE FROM pleito.vaga WHERE id = ANY(%s)", (criadas,))
    banco.commit()


def _versoes(banco, vaga_id: int) -> list[tuple]:
    with banco.cursor() as cursor:
        cursor.execute(
            """
            SELECT numero, origem::text, agente, hash_pdf, caminho_pdf
            FROM pleito.versao_curriculo WHERE vaga_id = %s ORDER BY numero
            """,
            (vaga_id,),
        )
        linhas = cursor.fetchall()
    banco.commit()
    return linhas


def _propor(raiz, vaga_id, slots, autor=GERADOR, papel="pleito_app", compilador=None):
    return propor_versao(
        pedido(),
        pasta_ficticia(raiz, vaga_id),
        BancoDaVaga(vaga_id, lambda: _conexao(papel)),
        slots,
        autor,
        config=configuracao(),
        compilador=compilador or compilador_falso(),
    )


def _em_paralelo(*chamadas) -> list:
    saidas = []

    def rodar(chamada):
        try:
            saidas.append(chamada())
        except Exception as erro:
            saidas.append(erro)

    fios = [threading.Thread(target=rodar, args=(c,), daemon=True) for c in chamadas]
    for fio in fios:
        fio.start()
    for fio in fios:
        fio.join(ESPERA_S)
    return saidas


def _compilador_com_largada(total: int):
    largada = threading.Barrier(total)
    falso = compilador_falso()

    def compilar(tex, pasta, config):
        largada.wait(ESPERA_S)
        return falso(tex, pasta, config)

    return compilar


def test_gerador_e_agente_ao_mesmo_tempo_geram_numeros_em_sequencia(banco, criar_vaga, tmp_path):
    vaga_id = criar_vaga()
    compilador = _compilador_com_largada(2)

    saidas = _em_paralelo(
        lambda: _propor(tmp_path, vaga_id, validos(), compilador=compilador),
        lambda: _propor(tmp_path, vaga_id, outra_proposta(), AGENTE, "pleito_agente", compilador),
    )

    assert all(isinstance(saida, VersaoCriada) for saida in saidas), saidas
    linhas = _versoes(banco, vaga_id)
    assert [linha[0] for linha in linhas] == [1, 2]
    assert {(linha[1], linha[2]) for linha in linhas} == {
        ("gerada", None),
        ("agente", "claude-ficticio"),
    }
    for linha in linhas:
        assert hashlib.sha256((tmp_path / linha[4]).read_bytes()).digest() == bytes(linha[3])
    historico = json.loads((pasta_ficticia(tmp_path, vaga_id) / "historico.json").read_text())
    assert [versao["versao"] for versao in historico["versoes"]] == [1, 2]


def test_a_mesma_proposta_ao_mesmo_tempo_e_depois_cria_uma_versao_so(banco, criar_vaga, tmp_path):
    vaga_id = criar_vaga()
    compilador = _compilador_com_largada(2)

    saidas = _em_paralelo(
        *[lambda: _propor(tmp_path, vaga_id, validos(), compilador=compilador)] * 2
    )

    assert sorted(saida.repetida for saida in saidas) == [False, True]
    assert _propor(tmp_path, vaga_id, validos()).repetida
    assert len(_versoes(banco, vaga_id)) == 1


def test_a_publicacao_espera_a_trava_da_mesma_vaga(banco, criar_vaga, tmp_path):
    vaga_id = criar_vaga()
    segurando = _conexao("pleito_app")
    saidas = []
    fio = threading.Thread(
        target=lambda: saidas.append(_propor(tmp_path, vaga_id, validos())), daemon=True
    )
    try:
        travar_versoes_da_vaga(segurando, vaga_id)
        segurando.commit()
        fio.start()
        fio.join(1.5)
        assert fio.is_alive()
        assert _versoes(banco, vaga_id) == []
        assert not pasta_ficticia(tmp_path, vaga_id).exists()
    finally:
        segurando.close()
    fio.join(ESPERA_S)
    assert saidas[0].numero == 1


def test_recusa_do_banco_nao_deixa_versao_nem_arquivo(banco, criar_vaga, tmp_path):
    psycopg = pytest.importorskip("psycopg")
    vaga_id = criar_vaga("descoberta")

    with pytest.raises(psycopg.errors.CheckViolation):
        _propor(tmp_path, vaga_id, validos(), AGENTE, "pleito_agente")

    assert _versoes(banco, vaga_id) == []
    assert not pasta_ficticia(tmp_path, vaga_id).exists()
    assert list((tmp_path / "vagas").iterdir()) == []
