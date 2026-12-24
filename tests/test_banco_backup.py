from __future__ import annotations

import dataclasses
import os
from datetime import datetime

import pytest

from src.backup.configuracao import configuracao_backup
from src.backup.gravacao import gerar_backup
from src.backup.restauracao import (
    apagar_banco,
    banco_restaurado,
    criar_banco,
    nome_descartavel,
)

CHAVE = "chave-ficticia-de-teste-de-banco"
ESTRUTURA = (
    "CREATE SCHEMA ficticio",
    "CREATE TYPE ficticio.etapa AS ENUM ('nova', 'triada')",
    "CREATE TABLE ficticio.vaga (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,"
    " titulo text NOT NULL, etapa ficticio.etapa NOT NULL, prova bytea, nota numeric)",
    "CREATE TABLE ficticio.evento (id serial PRIMARY KEY,"
    " vaga_id bigint NOT NULL REFERENCES ficticio.vaga, em timestamptz NOT NULL, dados jsonb)",
    "INSERT INTO ficticio.vaga (titulo, etapa, prova, nota) VALUES"
    " ('Vaga fictícia de estágio', 'nova', '\\x00ff10', 71.5),"
    " (E'linha com\\ttab e\\nquebra', 'triada', NULL, NULL)",
    "INSERT INTO ficticio.evento (vaga_id, em, dados) VALUES"
    " (1, '2030-01-02T03:04:05Z', '{\"tipo\": \"ficticio\"}'), (2, '2030-02-03T04:05:06Z', NULL)",
)
CONSULTAS = (
    "SELECT id, titulo, etapa::text, prova, nota FROM ficticio.vaga ORDER BY id",
    "SELECT id, vaga_id, em, dados FROM ficticio.evento ORDER BY id",
)


@pytest.fixture
def conectar():
    if os.getenv("PLEITO_TEST_DATABASE") != "1":
        pytest.skip("testes de banco nao solicitados")
    host = os.getenv("POSTGRES_HOST")
    port = int(os.getenv("POSTGRES_PORT", "0"))
    if host not in {"127.0.0.1", "localhost"} or port != 55432:
        pytest.fail("testes de banco so podem conectar ao Postgres isolado do pleito")
    psycopg = pytest.importorskip("psycopg")

    def abrir(nome: str):
        assert nome.startswith(configuracao_backup().prefixo_descartavel)
        return psycopg.connect(
            host=host,
            port=port,
            dbname=nome,
            user=os.getenv("POSTGRES_USER"),
            password=os.getenv("POSTGRES_PASSWORD"),
        )

    return abrir


def linhas(conexao) -> list[list[tuple]]:
    resultado = []
    with conexao.cursor() as cursor:
        for consulta in CONSULTAS:
            cursor.execute(consulta)
            resultado.append(cursor.fetchall())
    return resultado


def test_restauracao_num_banco_descartavel_devolve_as_mesmas_linhas(conectar, tmp_path):
    cfg = dataclasses.replace(configuracao_backup(), diretorio=tmp_path / "backup")
    origem = nome_descartavel(cfg)
    criar_banco(cfg, origem)
    try:
        with conectar(origem) as conexao:
            for comando in ESTRUTURA:
                conexao.execute(comando)
            conexao.commit()
            esperado = linhas(conexao)
        arquivo = gerar_backup(dataclasses.replace(cfg, banco=origem), CHAVE, datetime.now())
        with banco_restaurado(cfg, arquivo, CHAVE) as destino:
            assert destino not in {origem, cfg.banco}
            with conectar(destino) as conexao:
                assert linhas(conexao) == esperado
        assert all(len(tabela) == 2 for tabela in esperado)
        with conectar(origem) as conexao:
            existe = conexao.execute(
                "SELECT count(*) FROM pg_database WHERE datname = %s", (destino,)
            ).fetchone()
        assert existe == (0,)
    finally:
        apagar_banco(cfg, origem)
