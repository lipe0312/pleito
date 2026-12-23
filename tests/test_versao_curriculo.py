from __future__ import annotations

import re
from pathlib import Path

import pytest
from psycopg.types.json import Jsonb

from src.config import carregar
from src.db.versao_curriculo import (
    NovaVersao,
    Origem,
    RegistroVersao,
    historico_da_vaga,
    registrar_versao,
)

MIGRACAO = Path("db/migrations/0005_versao_curriculo.sql")
MIGRACAO_ORIGEM_AGENTE = Path("db/migrations/0006_origem_agente.sql")
MIGRACAO_AGENTE = Path("db/migrations/0007_agente_e_familias.sql")
DOC_BANCO = Path("docs/banco.md")
FAMILIAS_ANTIGAS = {
    "backend": "backend_arquitetura",
    "dados": "dados_ml_ia",
    "fullstack": "fullstack_frontend",
    "ia": "dados_ml_ia",
}


def _familias_documentadas() -> dict[str, str]:
    texto = DOC_BANCO.read_text(encoding="utf-8")
    trocas = re.findall(r"((?:`[a-z]+`(?: e )?)+)\s+viram?\s+`([a-z_]+)`", texto)
    return {antiga: nova for antigas, nova in trocas for antiga in re.findall(r"`(\w+)`", antigas)}


class CursorFalso:
    def __init__(self, linhas):
        self.linhas = linhas
        self.executados = []

    def __enter__(self):
        return self

    def __exit__(self, *argumentos):
        return False

    def execute(self, comando, parametros=()):
        self.executados.append((comando, parametros))

    def fetchone(self):
        return self.linhas[0]

    def fetchall(self):
        return self.linhas


class ConexaoFalsa:
    def __init__(self, linhas):
        self.cursor_falso = CursorFalso(linhas)

    def cursor(self):
        return self.cursor_falso


def _nova(**campos) -> NovaVersao:
    base = {
        "vaga_id": 7,
        "familia": "dados_ml_ia",
        "idioma": "pt",
        "caminho_tex": "dados/vagas/7/cv.tex",
        "caminho_pdf": "dados/vagas/7/cv.pdf",
        "hash_pdf": b"\x01" * 32,
        "paginas": 1,
        "linhas_livres": None,
        "validacao": {"aprovado": True},
        "prompt_versao": "gerar_slots-v1",
        "modelo": "modelo-x",
        "origem": Origem.GERADA,
    }
    return NovaVersao(**(base | campos))


def test_origens_do_modulo_sao_as_do_enum_da_migration():
    texto = MIGRACAO.read_text(encoding="utf-8")
    achado = re.search(r"CREATE TYPE origem_versao AS ENUM \(([^)]*)\)", texto)
    assert achado
    valores = set(re.findall(r"'([a-z_]+)'", achado.group(1)))
    acrescentados = re.findall(
        r"ALTER TYPE origem_versao ADD VALUE IF NOT EXISTS '([a-z_]+)'",
        MIGRACAO_ORIGEM_AGENTE.read_text(encoding="utf-8"),
    )
    assert acrescentados == ["agente"]
    assert valores | set(acrescentados) == {origem.value for origem in Origem}


def test_familias_da_migration_sao_as_da_config_e_a_troca_e_a_documentada():
    documentadas = _familias_documentadas()
    assert documentadas == FAMILIAS_ANTIGAS
    texto = MIGRACAO_AGENTE.read_text(encoding="utf-8")
    achado = re.search(r"CREATE TYPE familia AS ENUM \(([^)]*)\)", texto)
    assert achado
    familias = set(re.findall(r"'([a-z_]+)'", achado.group(1)))
    assert familias == set(carregar("padroes_curriculo")["foco_sobre"])
    for tabela in ("versao_curriculo", "resposta_banco"):
        troca = re.search(rf"ALTER TABLE {tabela}\s+ALTER COLUMN familia TYPE [^;]*;", texto)
        assert troca
        destinos = dict(re.findall(r"WHEN '([a-z_]+)' THEN '([a-z_]+)'", troca.group(0)))
        assert destinos == documentadas
        assert set(destinos.values()) <= familias


def test_valor_novo_do_enum_nao_e_usado_no_arquivo_que_o_cria():
    texto = MIGRACAO_ORIGEM_AGENTE.read_text(encoding="utf-8")
    assert texto.count("'agente'") == 1


def test_funcao_security_definer_da_migration_fixa_search_path_e_perde_execute_publico():
    texto = MIGRACAO_AGENTE.read_text(encoding="utf-8")
    funcoes = re.findall(r"CREATE FUNCTION (\w+)\(\).*?AS \$\$", texto, flags=re.DOTALL)
    blocos = re.findall(r"CREATE FUNCTION \w+\(\).*?AS \$\$", texto, flags=re.DOTALL)
    revogadas = re.search(r"REVOKE EXECUTE ON FUNCTION(.*?)FROM PUBLIC", texto, flags=re.DOTALL)
    assert funcoes and revogadas
    for nome, bloco in zip(funcoes, blocos, strict=True):
        assert "SECURITY DEFINER" in bloco
        assert "SET search_path TO pleito, pg_temp" in bloco
        assert f"{nome}()" in revogadas.group(1)


def test_registrar_versao_usa_parametros_e_devolve_id_e_numero():
    conexao = ConexaoFalsa([(11, 4)])
    registro = registrar_versao(conexao, _nova(origem=Origem.CHAT))
    assert registro == RegistroVersao(id=11, numero=4)
    comando, parametros = conexao.cursor_falso.executados[0]
    assert "INSERT INTO versao_curriculo" in comando
    assert "7" not in comando and "dados/vagas" not in comando
    assert "chat" in parametros
    assert any(isinstance(item, Jsonb) for item in parametros)
    assert b"\x01" * 32 in parametros


def test_registrar_versao_recusa_origem_desconhecida_antes_de_tocar_no_banco():
    conexao = ConexaoFalsa([(1, 1)])
    with pytest.raises(ValueError):
        registrar_versao(conexao, _nova(origem="manual"))
    assert conexao.cursor_falso.executados == []


@pytest.mark.parametrize(
    "campos",
    [
        {"origem": Origem.AGENTE},
        {"origem": Origem.AGENTE, "agente": ""},
        {"origem": Origem.GERADA, "agente": "claude-ficticio"},
        {"origem": Origem.CHAT, "agente": "claude-ficticio"},
    ],
)
def test_nome_do_agente_acompanha_so_a_origem_agente(campos):
    conexao = ConexaoFalsa([(1, 1)])
    with pytest.raises(ValueError):
        registrar_versao(conexao, _nova(**campos))
    assert conexao.cursor_falso.executados == []


def test_registrar_versao_do_agente_leva_o_nome_como_parametro():
    conexao = ConexaoFalsa([(12, 1)])
    registrar_versao(conexao, _nova(origem=Origem.AGENTE, agente="claude-ficticio"))
    comando, parametros = conexao.cursor_falso.executados[0]
    assert "claude-ficticio" not in comando
    assert "claude-ficticio" in parametros


def test_registrar_versao_recusa_hash_que_nao_e_sha256():
    conexao = ConexaoFalsa([(1, 1)])
    with pytest.raises(ValueError):
        registrar_versao(conexao, _nova(hash_pdf=b"curto"))
    assert conexao.cursor_falso.executados == []


def test_historico_da_vaga_converte_as_linhas_em_registros():
    linha = (
        3,
        2,
        "base",
        Origem.AGENTE.value,
        b"\x02" * 32,
        "p-v1",
        "m-x",
        "dados/vagas/7/cv.pdf",
        {"aprovado": True},
        1,
        "2026-01-01",
        True,
        False,
        "claude-ficticio",
        "2026-01-02",
    )
    conexao = ConexaoFalsa([linha])
    (versao,) = historico_da_vaga(conexao, 7)
    assert (versao.id, versao.numero, versao.origem, versao.aprovada, versao.enviada) == (
        3,
        2,
        Origem.AGENTE,
        True,
        False,
    )
    assert (versao.agente, versao.entregue_em) == ("claude-ficticio", "2026-01-02")
    comando, parametros = conexao.cursor_falso.executados[0]
    assert "historico_versao_curriculo" in comando
    assert parametros == (7,)


def test_migration_e_aditiva_e_nao_apaga_nem_recria_tabela_aplicada():
    texto = MIGRACAO.read_text(encoding="utf-8").upper()
    for proibido in ("DROP TABLE", "DROP COLUMN", "TRUNCATE", "DELETE FROM"):
        assert proibido not in texto
    assert "CREATE TABLE VERSAO_CURRICULO" not in texto
