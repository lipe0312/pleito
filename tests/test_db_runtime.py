from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.db.auditoria import registrar_auditoria
from src.db.conexao import ConfiguracaoBancoInvalida, conectar, validar_destino
from src.db.flags import ler_flag


def test_leitura_de_flag_parametriza_chave_com_conteudo_hostil():
    chave = "sistema_ativo' OR true; DROP TABLE vaga; --"
    with patch("src.db.flags.conectar") as conectar:
        conexao = conectar.return_value.__enter__.return_value
        cursor = conexao.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (False,)
        assert ler_flag(chave) is False
    consulta, parametros = cursor.execute.call_args.args
    assert "chave = %s" in consulta
    assert parametros == (chave,)


def test_auditoria_parametriza_campos_e_json():
    valores = ("ator'); DELETE FROM auditoria; --", "acao", "vaga", "1")
    conexao = MagicMock()
    registrar_auditoria(
        conexao,
        ator=valores[0],
        acao=valores[1],
        entidade=valores[2],
        entidade_id=valores[3],
        depois={"texto": "'); DROP TABLE vaga; --"},
    )
    cursor = conexao.cursor.return_value.__enter__.return_value
    consulta, parametros = cursor.execute.call_args.args
    assert "VALUES (%s, %s, %s, %s, %s, %s)" in consulta
    assert parametros[:4] == valores
    assert "DROP TABLE" not in consulta


def test_destino_recusa_cluster_na_porta_da_disciplina():
    with pytest.raises(ConfiguracaoBancoInvalida):
        validar_destino("127.0.0.1", 5432, "pleito")


def test_destino_recusa_banco_diferente():
    with pytest.raises(ConfiguracaoBancoInvalida):
        validar_destino("127.0.0.1", 55432, "MATA_60_2026_2")


def test_rotacao_nao_passa_senha_por_argumento_de_processo():
    script = Path("scripts/rotacionar-senha.sh").read_text(encoding="utf-8")
    assert 'python3 - "$role" "$nova"' not in script
    assert 'python3 - "$chave" "$nova"' not in script
    assert "printf '%s\\n' \"$nova\" | python3" in script


@pytest.fixture
def ambiente_do_banco(monkeypatch):
    monkeypatch.setenv("POSTGRES_HOST", "127.0.0.1")
    monkeypatch.setenv("POSTGRES_PORT", "55432")
    monkeypatch.setenv("POSTGRES_DB", "pleito")
    monkeypatch.setenv("POSTGRES_APP_PASSWORD", "senha-ficticia-app")
    monkeypatch.delenv("POSTGRES_AGENT_PASSWORD", raising=False)
    return monkeypatch


def test_agente_conecta_com_login_e_senha_proprios(ambiente_do_banco):
    ambiente_do_banco.setenv("POSTGRES_AGENT_PASSWORD", "senha-ficticia-agente")
    with patch("src.db.conexao.psycopg.connect") as conexao:
        conectar("agente")
    esperado = {"user": "pleito_agente_login", "password": "senha-ficticia-agente"}
    assert esperado.items() <= conexao.call_args.kwargs.items()


def test_agente_sem_senha_propria_nao_cai_na_credencial_da_aplicacao(ambiente_do_banco):
    with patch("src.db.conexao.psycopg.connect") as conexao:
        with pytest.raises(ConfiguracaoBancoInvalida):
            conectar("agente")
    conexao.assert_not_called()
