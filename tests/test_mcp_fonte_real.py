from __future__ import annotations

import json
from datetime import UTC, datetime

import psycopg
import pytest
import yaml

from src.conteudo.configuracao import configuracao_conteudo
from src.db import conexao as modulo_conexao
from src.gerador.configuracao import configuracao_gerador
from src.mcp_pleito import fonte_real
from src.mcp_pleito.atendimento import Atendente
from src.mcp_pleito.configuracao import configuracao_agente
from src.mcp_pleito.fonte_real import FonteReal
from tests.apoio_mcp import configuracao_sem_alertas, dados_ficticios, falhar, responder
from tests.apoio_painel_curriculos import (
    ARQUIVOS,
    gravar_json,
    gravar_versao,
    pasta_da_vaga,
    violacao,
)

SENHA = "senha-ficticia-que-nao-pode-sair"
LINHA = (
    41,
    "Dev Python",
    "Empresa Exemplo",
    "Recife, PE",
    "BR",
    "junior",
    "remoto",
    88,
    "pontuada",
    "Greenhouse",
    "https://empresa.example/41",
    datetime(2026, 12, 23, 1, 30, tzinfo=UTC),
)


class CursorFalso:
    def __init__(self, conexao):
        self._conexao = conexao

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, parametros=None):
        self._conexao.comandos.append((self._conexao.read_only, sql, parametros))
        self._sql = sql

    def fetchall(self):
        if "motivo_da_nota" in self._sql:
            return [(41, "Cobre Python.", ["exige_visto"])]
        return [(*LINHA, 1)]

    def fetchone(self):
        return None if self._conexao.sem_vaga else (*LINHA, "Descrição da vaga")


class ConexaoFalsa:
    def __init__(self):
        self.read_only = None
        self.comandos = []
        self.sem_vaga = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def cursor(self):
        return CursorFalso(self)


def _atendente(pasta, config=None) -> Atendente:
    config = config or configuracao_agente()
    return Atendente(config, FonteReal(config, pasta))


def _gravar_conteudo(pasta, com_cabecalho: bool = True) -> None:
    ficticios = dados_ficticios()
    conteudo = configuracao_conteudo()
    destino = pasta / conteudo.subpasta
    destino.mkdir()
    arquivos = {
        conteudo.arquivo_blocos: ficticios["blocos"],
        conteudo.arquivo_inventario: ficticios["inventario"],
    }
    if com_cabecalho:
        arquivos[configuracao_gerador().travado.arquivo] = ficticios["travado"]
    for nome, dados in arquivos.items():
        (destino / nome).write_text(yaml.safe_dump(dados, allow_unicode=True), encoding="utf-8")


@pytest.fixture
def banco_falso(monkeypatch):
    conexao = ConexaoFalsa()
    componentes = []

    def conectar(componente):
        componentes.append(componente)
        return conexao

    monkeypatch.setattr(fonte_real, "conectar", conectar)
    return conexao, componentes


def test_le_vaga_pelo_componente_agente_em_transacao_so_de_leitura(tmp_path, banco_falso):
    conexao, componentes = banco_falso
    atendente = _atendente(tmp_path)
    lista = responder(atendente, "listar_vagas", {"dias": 999, "limite": 999})
    vaga = responder(atendente, "ler_vaga", {"vaga_id": 41})
    assert componentes == ["agente", "agente"]
    assert conexao.comandos and all(so_leitura is True for so_leitura, _, _ in conexao.comandos)
    limites = configuracao_agente().limites
    parametros = conexao.comandos[0][2]
    assert (parametros["dias"], parametros["limite"]) == (limites.dias_max, limites.vagas_max)
    assert "Cobre Python." in lista["vagas"][0]["motivo"]
    assert lista["vagas"][0]["coletada_em"] == "2026-12-22"
    assert "Descrição da vaga" in vaga["descricao"]


def test_curriculo_gravado_so_sai_se_o_banco_mostra_a_vaga(tmp_path, banco_falso):
    conexao, _ = banco_falso
    conexao.sem_vaga = True
    _gravar_conteudo(tmp_path)
    gravar_versao(pasta_da_vaga(tmp_path, "41"))
    recusa = falhar(_atendente(tmp_path), "ler_curriculo", {"vaga_id": 41})
    assert recusa["erro"] == "vaga_inexistente"


@pytest.mark.parametrize("com_alertas", [True, False])
def test_chave_de_alertas_chega_a_toda_consulta(tmp_path, banco_falso, com_alertas):
    conexao, _ = banco_falso
    config = configuracao_agente() if com_alertas else configuracao_sem_alertas()
    _gravar_conteudo(tmp_path)
    gravar_versao(pasta_da_vaga(tmp_path, "41"))
    atendente = _atendente(tmp_path, config)
    responder(atendente, "listar_vagas")
    responder(atendente, "ler_vaga", {"vaga_id": 41})
    responder(atendente, "ler_curriculo", {"vaga_id": 41})
    filtros = [p for _, sql, p in conexao.comandos if "motivo_da_nota" not in sql]
    assert len(filtros) == 3
    for parametros in filtros:
        assert ("linkedin_alertas" in parametros["fontes_escondidas"]) is not com_alertas


def test_toda_consulta_de_vaga_exclui_descartada_e_fonte_escondida(tmp_path, banco_falso):
    conexao, _ = banco_falso
    atendente = _atendente(tmp_path)
    responder(atendente, "listar_vagas")
    responder(atendente, "ler_vaga", {"vaga_id": 41})
    consultas = [sql for _, sql, _ in conexao.comandos if "motivo_da_nota" not in sql]
    assert len(consultas) == 2
    for sql in consultas:
        assert "v.motivo_descarte IS NULL" in sql
        assert "f.slug <> ALL(%(fontes_escondidas)s::text[])" in sql


def test_sem_senha_o_erro_diz_o_passo_manual(tmp_path, monkeypatch):
    monkeypatch.delenv("POSTGRES_AGENT_PASSWORD", raising=False)
    monkeypatch.setattr(
        modulo_conexao.psycopg, "connect", lambda **_: pytest.fail("conectou sem senha")
    )
    recusa = falhar(_atendente(tmp_path), "listar_vagas")
    assert recusa["erro"] == "banco_sem_acesso"
    assert "POSTGRES_AGENT_PASSWORD" in recusa["mensagem"]


def test_erro_do_banco_nao_leva_detalhe(tmp_path, monkeypatch, caplog):
    def falha(_):
        raise psycopg.OperationalError(f"password={SENHA} host=127.0.0.1 /Users/zuleika/x")

    monkeypatch.setattr(fonte_real, "conectar", falha)
    with caplog.at_level("DEBUG"):
        recusa = falhar(_atendente(tmp_path), "ler_vaga", {"vaga_id": 1})
    assert recusa["erro"] == "banco_indisponivel"
    assert SENHA not in json.dumps(recusa) + caplog.text
    assert "/Users" not in json.dumps(recusa) + caplog.text


def test_sem_blocos_e_sem_cabecalho_o_curriculo_nao_sai(tmp_path):
    atendente = _atendente(tmp_path)
    assert falhar(atendente, "ler_blocos")["erro"] == "cabecalho_ausente"
    _gravar_conteudo(tmp_path, com_cabecalho=False)
    gravar_versao(pasta_da_vaga(tmp_path, "41"))
    assert falhar(atendente, "ler_blocos")["erro"] == "cabecalho_ausente"
    assert falhar(atendente, "ler_curriculo", {"vaga_id": 41})["erro"] == "cabecalho_ausente"


def test_blocos_aprovados_saem_do_arquivo_sem_contato(tmp_path):
    _gravar_conteudo(tmp_path)
    resposta = responder(_atendente(tmp_path), "ler_blocos")
    assert [bloco["id"] for bloco in resposta["blocos"]] == [
        "sobre",
        "exp_empresa_exemplo",
        "proj_api_exemplo",
    ]
    assert "zuleika" not in json.dumps(resposta).lower()


def test_conteudo_ilegivel_vira_erro_curto(tmp_path):
    _gravar_conteudo(tmp_path)
    conteudo = configuracao_conteudo()
    (tmp_path / conteudo.subpasta / conteudo.arquivo_blocos).write_text("a: [", encoding="utf-8")
    assert falhar(_atendente(tmp_path), "ler_blocos")["erro"] == "dados_ilegiveis"


def test_curriculo_da_vaga_sai_dos_arquivos_gravados(tmp_path, banco_falso):
    _gravar_conteudo(tmp_path)
    antes = {"sobre": {"antes": {"texto": "Antigo."}, "depois": {"texto": "Novo."}}}
    gravar_versao(
        pasta_da_vaga(tmp_path, "41"),
        violacoes=[violacao("indicio") | {"trecho": "0000-1234 Texto do sobre da fam"}],
        custos=("0.01", "0.02"),
        anterior=antes,
    )
    resposta = responder(_atendente(tmp_path), "ler_curriculo", {"vaga_id": 41})
    assert resposta["slots"]["sobre"]["texto"] == "Texto do sobre da familia."
    assert resposta["mudou"] == [
        {"slot": "sobre", "antes": {"texto": "Antigo."}, "depois": {"texto": "Novo."}}
    ]
    assert resposta["violacoes"][0]["trecho"] == "Texto do sobre da"


def test_curriculo_ausente_ou_por_atalho_nao_sai(tmp_path, banco_falso):
    _gravar_conteudo(tmp_path)
    fora = tmp_path / "fora"
    gravar_versao(fora)
    atalho = pasta_da_vaga(tmp_path, "42")
    atalho.parent.mkdir(parents=True, exist_ok=True)
    atalho.symlink_to(fora)
    atendente = _atendente(tmp_path)
    for vaga_id in (41, 42):
        recusa = falhar(atendente, "ler_curriculo", {"vaga_id": vaga_id})
        assert recusa["erro"] == "curriculo_inexistente"


def test_curriculo_grande_ou_fora_do_formato_vira_erro_curto(tmp_path, banco_falso):
    _gravar_conteudo(tmp_path)
    pasta = pasta_da_vaga(tmp_path, "41")
    gravar_versao(pasta)
    atendente = _atendente(tmp_path)
    gravar_json(pasta / ARQUIVOS.validacao, {"nao": "lista"})
    assert falhar(atendente, "ler_curriculo", {"vaga_id": 41})["erro"] == "dados_ilegiveis"
    gravar_json(
        pasta / ARQUIVOS.validacao, ["x" * configuracao_agente().limites.json_max_bytes]
    )
    assert falhar(atendente, "ler_curriculo", {"vaga_id": 41})["erro"] == "dados_ilegiveis"


@pytest.mark.parametrize(
    ("estado", "motivos", "tipo"),
    (
        ("aguardando_aprovacao", [], "pre_nota"),
        ("aprovada", [], "pre_nota"),
        ("aguardando_aprovacao", [(41, "Cobre Python.", [])], "nota_final"),
        ("triada", [(41, "Cobre Python.", [])], "pre_nota"),
    ),
)
def test_sem_pontuacao_final_a_nota_e_pre_nota_em_qualquer_estado(
    tmp_path, banco_falso, monkeypatch, estado, motivos, tipo
):
    linha = (*LINHA[:8], estado, *LINHA[9:], 1)
    monkeypatch.setattr(
        CursorFalso,
        "fetchall",
        lambda self: motivos if "motivo_da_nota" in self._sql else [linha],
    )
    vaga = responder(_atendente(tmp_path), "listar_vagas")["vagas"][0]
    assert vaga["tipo_de_nota"] == tipo
