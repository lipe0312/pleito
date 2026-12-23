from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime

import psycopg
import pytest
from psycopg import sql
from psycopg.types.json import Jsonb

from src.db.versao_curriculo import travar_versoes_da_vaga
from src.mcp_pleito.configuracao import configuracao_agente, fontes_escondidas
from src.mcp_pleito.consultas import (
    consultar_sistema_ativo,
    consultar_vaga,
    consultar_vagas,
    pedir_pendencia,
)
from src.mcp_pleito.erros import Falha
from src.mcp_pleito.fonte import FiltroDeVagas
from src.mcp_pleito.fonte_real import _falha_do_banco
from tests.apoio_mcp import configuracao_sem_alertas

PAPEL = "pleito_agente"
OUTROS_PAPEIS = ("pleito_app", "pleito_painel", "pleito_chat", "pleito_leitura")
RESULTADO = {"justificativa": "Cobre Python.", "alertas": ["exige_visto"], "familia": "secreta"}
ESTADOS = configuracao_agente().vagas.estados_visiveis


@pytest.fixture
def transacao(banco):
    with banco.cursor() as cursor:
        cursor.execute("SET search_path TO pleito, public")
    yield banco
    banco.rollback()


def como(conexao, papel: str | None, comando: str, parametros: tuple | None = None) -> list:
    with conexao.transaction(), conexao.cursor() as cursor:
        if papel:
            cursor.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(papel)))
        cursor.execute(comando, parametros)
        linhas = cursor.fetchall() if cursor.description else []
        cursor.execute("RESET ROLE")
    return linhas


def _vaga(
    conexao,
    estado: str = "pontuada",
    nota: int = 100,
    dias: int = 0,
    motivo_descarte: str | None = None,
    fonte: str = "greenhouse",
) -> int:
    identificador = uuid.uuid4().hex
    return como(
        conexao,
        None,
        """
        INSERT INTO vaga (
            fonte_id, id_externo, url, titulo, descricao, hash_conteudo, estado, nota, coletada_em,
            motivo_descarte
        )
        VALUES (
            (SELECT id FROM fonte WHERE slug = %s), %s, 'https://example.invalid/vaga',
            'Vaga ficticia', 'Descricao ficticia', %s, %s::estado_vaga, %s,
            now() - make_interval(days => %s), %s
        )
        RETURNING id
        """,
        (
            fonte,
            f"teste-mcp-{identificador}",
            hashlib.sha256(identificador.encode()).digest(),
            estado,
            nota,
            dias,
            motivo_descarte,
        ),
    )[0][0]


def _auditar(conexao, vaga_id: int, depois: object, **trocas: str) -> None:
    campos = {
        "ator": "triagem",
        "acao": "pontuacao_final",
        "entidade": "vaga",
        "entidade_id": str(vaga_id),
        **trocas,
    }
    como(
        conexao,
        None,
        """
        INSERT INTO auditoria (ator, acao, entidade, entidade_id, antes, depois)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (*campos.values(), Jsonb({"antes": "secreto"}), Jsonb(depois)),
    )


def _motivo(conexao, vaga_id: int) -> list:
    return como(conexao, PAPEL, "SELECT * FROM motivo_da_nota WHERE vaga_id = %s", (vaga_id,))


def test_view_mostra_so_vaga_motivo_e_alertas(transacao):
    vaga_id = _vaga(transacao)
    _auditar(transacao, vaga_id, {"resultado": RESULTADO, "hash_entrada": "secreto"})
    assert _motivo(transacao, vaga_id) == [(vaga_id, "Cobre Python.", ["exige_visto"])]
    colunas = como(
        transacao,
        None,
        """
        SELECT attname FROM pg_attribute
        WHERE attrelid = 'motivo_da_nota'::regclass AND attnum > 0 ORDER BY attnum
        """,
    )
    assert colunas == [("vaga_id",), ("motivo",), ("alertas",)]


def test_view_mostra_a_pontuacao_mais_recente(transacao):
    vaga_id = _vaga(transacao)
    _auditar(transacao, vaga_id, {"resultado": {**RESULTADO, "justificativa": "Antiga."}})
    _auditar(transacao, vaga_id, {"resultado": {**RESULTADO, "justificativa": "Nova."}})
    assert _motivo(transacao, vaga_id) == [(vaga_id, "Nova.", ["exige_visto"])]


@pytest.mark.parametrize(
    "trocas",
    (
        {"acao": "alterar_flag"},
        {"acao": "completar_descricao_pelo_ats"},
        {"ator": "painel"},
        {"entidade": "versao_curriculo"},
        {"entidade": "evento_email"},
        {"entidade_id": "nao-numerico"},
        {"entidade_id": "0"},
    ),
)
def test_nenhuma_outra_linha_da_auditoria_sai_pela_view(transacao, trocas):
    vaga_id = _vaga(transacao)
    segredo = uuid.uuid4().hex
    _auditar(transacao, vaga_id, {"resultado": {"justificativa": segredo}}, **trocas)
    assert _motivo(transacao, vaga_id) == []
    achadas = como(
        transacao, PAPEL, "SELECT 1 FROM motivo_da_nota m WHERE m::text LIKE %s", (f"%{segredo}%",)
    )
    assert achadas == []


@pytest.mark.parametrize(
    ("depois", "motivo", "alertas"),
    (
        ({}, None, []),
        ({"resultado": "texto secreto"}, None, []),
        ({"resultado": {"justificativa": {"campo": "secreto"}, "alertas": "secreto"}}, None, []),
        ({"resultado": {"alertas": ["a", {"campo": "secreto"}, 7, None]}}, None, ["a"]),
    ),
)
def test_formato_inesperado_na_auditoria_nao_sai_pela_view(transacao, depois, motivo, alertas):
    vaga_id = _vaga(transacao)
    _auditar(transacao, vaga_id, depois)
    assert _motivo(transacao, vaga_id) == [(vaga_id, motivo, alertas)]


def test_agente_continua_sem_ler_a_auditoria(transacao):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        como(transacao, PAPEL, "SELECT 1 FROM auditoria")


@pytest.mark.parametrize("papel", OUTROS_PAPEIS)
def test_view_e_so_do_agente(transacao, papel):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        como(transacao, papel, "SELECT 1 FROM motivo_da_nota")


@pytest.mark.parametrize(
    "comando",
    (
        "INSERT INTO motivo_da_nota (vaga_id) VALUES (1)",
        "UPDATE motivo_da_nota SET motivo = 'x'",
        "DELETE FROM motivo_da_nota",
    ),
)
def test_agente_nao_escreve_pela_view(transacao, comando):
    with pytest.raises(psycopg.Error):
        como(transacao, PAPEL, comando)


def test_consultas_do_servidor_rodam_com_o_papel_do_agente(transacao):
    boa = _vaga(transacao)
    _auditar(transacao, boa, {"resultado": RESULTADO})
    escondidas = [
        _vaga(transacao, estado="entrevista"),
        _vaga(transacao, dias=8),
        _vaga(transacao, nota=99),
        _vaga(transacao, motivo_descarte="fora do perfil"),
    ]
    filtro = FiltroDeVagas(dias=7, limite=1000, nota_minima=100)
    with transacao.transaction(), transacao.cursor() as cursor:
        cursor.execute("SET LOCAL ROLE pleito_agente")
        cursor.execute("SET LOCAL transaction_read_only = on")
        lidas = consultar_vagas(transacao, filtro, ESTADOS, [], datetime.date)
        vaga = consultar_vaga(transacao, boa, 7, ESTADOS, [], datetime.date)
        em_entrevista = consultar_vaga(transacao, escondidas[0], 7, ESTADOS, [], datetime.date)
        antiga = consultar_vaga(transacao, escondidas[1], 7, ESTADOS, [], datetime.date)
        descartada = consultar_vaga(transacao, escondidas[3], 7, ESTADOS, [], datetime.date)
        cursor.execute("RESET ROLE")
    por_id = {lida.id: lida for lida in lidas.vagas}
    assert not set(escondidas) & set(por_id)
    assert por_id[boa].justificativa == "Cobre Python."
    assert por_id[boa].alertas == ("exige_visto",)
    assert lidas.total >= 1
    assert (vaga.descricao, vaga.fonte) == ("Descricao ficticia", "Greenhouse")
    assert abs((vaga.coletada_em - datetime.now(UTC).date()).days) <= 1
    assert em_entrevista is None
    assert antiga is None
    assert descartada is None


@pytest.mark.parametrize("fonte", ["linkedin_alertas", "gupy", "solides"])
def test_vaga_de_alerta_some_das_consultas_so_com_a_chave_desligada(transacao, fonte):
    de_alerta = _vaga(transacao, fonte=fonte)
    de_board = _vaga(transacao)
    filtro = FiltroDeVagas(dias=7, limite=1000, nota_minima=100)
    sem_alertas = fontes_escondidas(configuracao_sem_alertas())
    vistas = {}
    with transacao.transaction(), transacao.cursor() as cursor:
        cursor.execute("SET LOCAL ROLE pleito_agente")
        for escondidas in ([], sem_alertas):
            lidas = consultar_vagas(transacao, filtro, ESTADOS, escondidas, datetime.date)
            uma = consultar_vaga(transacao, de_alerta, 7, ESTADOS, escondidas, datetime.date)
            vistas[len(escondidas) > 0] = ({lida.id for lida in lidas.vagas}, uma)
        cursor.execute("RESET ROLE")
    assert {de_alerta, de_board} <= vistas[False][0]
    assert vistas[False][1].id == de_alerta
    assert de_board in vistas[True][0] and de_alerta not in vistas[True][0]
    assert vistas[True][1] is None


def _inserir_versao(conexao, vaga_id: int, agente: str = "claude") -> None:
    como(
        conexao,
        PAPEL,
        """
        INSERT INTO versao_curriculo (
            vaga_id, familia, idioma, numero, caminho_tex, caminho_pdf, hash_pdf, paginas, origem,
            agente
        )
        VALUES (%s, 'backend_arquitetura', 'pt', 1, 'cv.tex', 'cv.pdf', %s, 1, 'agente', %s)
        """,
        (vaga_id, hashlib.sha256(b"ficticio").digest(), agente),
    )


def test_recusa_do_gatilho_vira_vaga_fechada_e_nome_invalido_nao(transacao):
    with pytest.raises(psycopg.errors.CheckViolation) as fechada:
        _inserir_versao(transacao, _vaga(transacao, estado="descoberta"))
    assert _falha_do_banco(fechada.value) is Falha.VAGA_FECHADA
    with pytest.raises(psycopg.errors.CheckViolation) as nome_invalido:
        _inserir_versao(transacao, _vaga(transacao), agente="Nome Invalido")
    assert _falha_do_banco(nome_invalido.value) is Falha.BANCO_INDISPONIVEL


@pytest.mark.parametrize("ligada", [True, False])
def test_agente_le_se_o_sistema_esta_ativo(transacao, ligada):
    como(
        transacao,
        None,
        "UPDATE flag_sistema SET ligada = %s WHERE chave = 'sistema_ativo'",
        (ligada,),
    )
    with transacao.transaction(), transacao.cursor() as cursor:
        cursor.execute("SET LOCAL ROLE pleito_agente")
        assert consultar_sistema_ativo(transacao) is ligada
        cursor.execute("RESET ROLE")


def test_agente_pega_a_trava_da_vaga_duas_vezes_na_mesma_sessao(transacao):
    vaga_id = _vaga(transacao)
    try:
        with transacao.transaction(), transacao.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE pleito_agente")
            cursor.execute("SET LOCAL lock_timeout = '2s'")
            travar_versoes_da_vaga(transacao, vaga_id)
            travar_versoes_da_vaga(transacao, vaga_id)
            cursor.execute("RESET ROLE")
    finally:
        como(transacao, None, "SELECT pg_advisory_unlock_all()")


def _pedir_como_agente(conexao, vaga_id: int) -> None:
    with conexao.transaction(), conexao.cursor() as cursor:
        cursor.execute("SET LOCAL ROLE pleito_agente")
        pedir_pendencia(conexao, vaga_id, "claude")
        cursor.execute("RESET ROLE")


def test_limite_abre_uma_pendencia_so_e_so_para_vaga_aberta(transacao):
    [(funcao,)] = como(
        transacao, None, "SELECT to_regproc('pleito.abrir_pendencia_do_agente')::text"
    )
    if funcao is None:
        pytest.skip("a migration da pendencia do agente ainda nao existe")
    aberta, fechada = _vaga(transacao), _vaga(transacao, estado="encerrada")
    for vaga_id in (aberta, aberta, fechada):
        _pedir_como_agente(transacao, vaga_id)
    linhas = como(
        transacao,
        None,
        "SELECT vaga_id, categoria, link FROM pendencia WHERE vaga_id = ANY(%s)",
        ([aberta, fechada],),
    )
    assert linhas == [(aberta, "limite_do_agente", None)]


def test_agente_nao_insere_pendencia_direto(transacao):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        como(
            transacao,
            PAPEL,
            "INSERT INTO pendencia (vaga_id, categoria, detalhe) VALUES (%s, 'x', 'x')",
            (_vaga(transacao),),
        )
