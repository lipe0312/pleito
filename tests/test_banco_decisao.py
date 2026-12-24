from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from psycopg import sql

from src.db.pedidos_refacao import ACAO_ATENDIDA, ACAO_PEDIR, FilaNoBanco
from src.painel import decisoes_banco
from src.painel.decisoes import DecisaoDeVagaRecusada
from src.painel.decisoes_banco import RepositorioBancoDecisoes
from tests.test_banco_versao_curriculo import Tentativa, _conexao_nova

PAINEL = "pleito_painel"
APP = "pleito_app"
CHAT = "pleito_chat"
AGENTE = "pleito_agente"
LEITURA = "pleito_leitura"
VALIDA = {"aprovado": True, "bloqueios": [], "indicios": []}
FORA_DA_DECISAO = (
    "descoberta",
    "triada",
    "pontuada",
    "variante_gerada",
    "aplicada_aguardando_confirmacao",
    "aplicada_confirmada",
    "pendente",
    "entrevista",
    "rejeitada_pelo_filipe",
    "rejeitada_pela_empresa",
    "encerrada",
)


@pytest.fixture
def transacao(banco):
    with banco.cursor() as cursor:
        cursor.execute("SET search_path TO pleito, public")
    yield banco
    banco.rollback()


def como(conexao, papel: str | None, comando: str, parametros: tuple | None = None):
    with conexao.transaction(), conexao.cursor() as cursor:
        if papel:
            cursor.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(papel)))
        cursor.execute(comando, parametros)
        linhas = cursor.fetchall() if cursor.description else []
        quantidade = cursor.rowcount
        cursor.execute("RESET ROLE")
    return linhas, quantidade


def _um(conexao, comando: str, parametros: tuple | None = None):
    return como(conexao, None, comando, parametros)[0][0][0]


def _hash(vaga_id: int, numero: int) -> bytes:
    return hashlib.sha256(f"decisao-{vaga_id}-{numero}".encode()).digest()


def _vaga(conexao, estado: str = "aguardando_aprovacao", motivo_descarte: str | None = None) -> int:
    marca = uuid.uuid4().hex
    return _um(
        conexao,
        """
        INSERT INTO pleito.vaga (
            fonte_id, id_externo, url, titulo, hash_conteudo, estado, nota, motivo_descarte
        )
        VALUES (
            (SELECT id FROM pleito.fonte WHERE slug = 'greenhouse'),
            %s, 'https://example.invalid/vaga', 'Vaga ficticia', %s, %s::pleito.estado_vaga, 70, %s
        )
        RETURNING id
        """,
        (
            f"teste-decisao-{marca}",
            hashlib.sha256(marca.encode()).digest(),
            estado,
            motivo_descarte,
        ),
    )


SQL_VERSAO = """
INSERT INTO pleito.versao_curriculo (
    vaga_id, familia, idioma, numero, caminho_tex, caminho_pdf, hash_pdf, paginas,
    validacao, origem
)
VALUES (%s, 'dados_ml_ia', 'pt', %s, 'cv.tex', 'cv.pdf', %s, 1, %s::jsonb,
        %s::pleito.origem_versao)
RETURNING id
"""
SQL_VERSAO_DO_AGENTE = """
INSERT INTO pleito.versao_curriculo (
    vaga_id, familia, idioma, numero, caminho_tex, caminho_pdf, hash_pdf, paginas,
    validacao, origem, agente
)
VALUES (%s, 'dados_ml_ia', 'pt', %s, 'cv.tex', 'cv.pdf', %s, 1, %s::jsonb,
        %s::pleito.origem_versao, %s)
RETURNING id
"""


def _versao(
    conexao,
    vaga_id: int,
    numero: int = 1,
    validacao: dict = VALIDA,
    papel: str = APP,
    origem: str = "gerada",
    agente: str | None = None,
) -> int:
    comando = SQL_VERSAO if agente is None else SQL_VERSAO_DO_AGENTE
    parametros = (vaga_id, numero, _hash(vaga_id, numero), json.dumps(validacao), origem)
    if agente is not None:
        parametros = (*parametros, agente)
    return como(conexao, papel, comando, parametros)[0][0][0]


def _estado(conexao, vaga_id: int) -> str:
    return _um(conexao, "SELECT estado::text FROM pleito.vaga WHERE id = %s", (vaga_id,))


def _por_no_estado(conexao, vaga_id: int, estado: str) -> None:
    with conexao.transaction(), conexao.cursor() as cursor:
        cursor.execute("SET LOCAL session_replication_role = replica")
        cursor.execute(
            "UPDATE pleito.vaga SET estado = %s::pleito.estado_vaga WHERE id = %s",
            (estado, vaga_id),
        )
        cursor.execute("SET LOCAL session_replication_role = origin")


def _com_versao(conexao, estado: str = "aguardando_aprovacao") -> tuple[int, int]:
    vaga_id = _vaga(conexao)
    versao_id = _versao(conexao, vaga_id)
    _por_no_estado(conexao, vaga_id, estado)
    return vaga_id, versao_id


SQL_APROVAR = """
INSERT INTO pleito.aprovacao (vaga_id, versao_id, hash_aprovado, expira_em)
VALUES (%s, %s, %s, now() + interval '1 day')
RETURNING id
"""
SQL_REJEITAR = """
INSERT INTO pleito.rejeicao_vaga (vaga_id, versao_id, motivo) VALUES (%s, %s, %s) RETURNING id
"""


def _aprovar(conexao, vaga_id: int, versao_id: int, numero: int = 1) -> int:
    return como(conexao, PAINEL, SQL_APROVAR, (vaga_id, versao_id, _hash(vaga_id, numero)))[0][0][0]


def _rejeitar(conexao, vaga_id: int, versao_id: int, motivo: str = "salario baixo", papel=PAINEL):
    return como(conexao, papel, SQL_REJEITAR, (vaga_id, versao_id, motivo))


def _vencer(conexao, aprovacao_id: int) -> None:
    como(
        conexao,
        None,
        "UPDATE pleito.aprovacao SET criada_em = now() - interval '3 days', "
        "expira_em = now() - interval '1 day' WHERE id = %s",
        (aprovacao_id,),
    )


def _consumir(conexao, aprovacao_id: int) -> None:
    como(
        conexao,
        APP,
        "UPDATE pleito.aprovacao SET consumida_em = now() WHERE id = %s",
        (aprovacao_id,),
    )


def _aprovacoes(conexao, vaga_id: int) -> int:
    return _um(conexao, "SELECT count(*) FROM pleito.aprovacao WHERE vaga_id = %s", (vaga_id,))


def test_aprovar_leva_de_aguardando_a_aprovada_sem_o_painel_tocar_na_vaga(transacao):
    vaga_id, versao_id = _com_versao(transacao)
    _aprovar(transacao, vaga_id, versao_id)
    assert _estado(transacao, vaga_id) == "aprovada"


def test_aprovada_com_aprovacao_vencida_aceita_outra_sem_mudar_de_estado(transacao):
    vaga_id, versao_id = _com_versao(transacao)
    _vencer(transacao, _aprovar(transacao, vaga_id, versao_id))
    assert _aprovar(transacao, vaga_id, versao_id)
    assert _estado(transacao, vaga_id) == "aprovada"


@pytest.mark.parametrize("estado", FORA_DA_DECISAO)
def test_aprovacao_fora_de_aguardando_e_aprovada_e_recusada(transacao, estado):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, versao_id = _com_versao(transacao, estado)
    with pytest.raises(psycopg.errors.CheckViolation, match="nao aguarda decisao"):
        _aprovar(transacao, vaga_id, versao_id)
    assert _estado(transacao, vaga_id) == estado
    assert _aprovacoes(transacao, vaga_id) == 0


def test_segunda_aprovacao_valida_da_mesma_vaga_e_recusada(transacao):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, versao_id = _com_versao(transacao)
    _aprovar(transacao, vaga_id, versao_id)
    with pytest.raises(psycopg.errors.UniqueViolation):
        _aprovar(transacao, vaga_id, versao_id)
    assert _aprovacoes(transacao, vaga_id) == 1


def test_aprovacao_consumida_da_ultima_versao_continua_valida_mesmo_vencida(transacao):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, versao_id = _com_versao(transacao)
    aprovacao_id = _aprovar(transacao, vaga_id, versao_id)
    _consumir(transacao, aprovacao_id)
    _vencer(transacao, aprovacao_id)
    with pytest.raises(psycopg.errors.UniqueViolation):
        _aprovar(transacao, vaga_id, versao_id)


def test_aprovacao_consumida_de_versao_velha_nao_bloqueia_a_nova(transacao):
    vaga_id, versao_id = _com_versao(transacao)
    _consumir(transacao, _aprovar(transacao, vaga_id, versao_id))
    nova = _versao(transacao, vaga_id, 2, origem="refeita")
    assert _aprovar(transacao, vaga_id, nova, 2)
    assert _estado(transacao, vaga_id) == "aprovada"


@pytest.mark.parametrize(
    "validacao",
    (
        {},
        {"aprovado": False, "bloqueios": []},
        {"aprovado": "sim"},
        {"aprovado": True, "bloqueios": ["V01"]},
        {"aprovado": True, "bloqueios": {"V01": True}},
        {"aprovado": True, "bloqueios": None},
    ),
)
def test_versao_que_nao_passou_no_validador_nao_e_aprovada(transacao, validacao):
    psycopg = pytest.importorskip("psycopg")
    vaga_id = _vaga(transacao)
    versao_id = _versao(transacao, vaga_id, validacao=validacao)
    with pytest.raises(psycopg.errors.CheckViolation, match="validador"):
        _aprovar(transacao, vaga_id, versao_id)
    assert _estado(transacao, vaga_id) == "aguardando_aprovacao"


def test_versao_so_com_indicios_pode_ser_aprovada(transacao):
    vaga_id = _vaga(transacao)
    versao_id = _versao(transacao, vaga_id, validacao={"aprovado": True, "indicios": ["V12"]})
    assert _aprovar(transacao, vaga_id, versao_id)


def test_rejeitar_leva_a_vaga_a_rejeitada_e_guarda_o_motivo(transacao):
    vaga_id, versao_id = _com_versao(transacao)
    _rejeitar(transacao, vaga_id, versao_id, "fora do perfil")
    assert _estado(transacao, vaga_id) == "rejeitada_pelo_filipe"
    assert como(
        transacao,
        PAINEL,
        "SELECT versao_id, motivo, criada_em IS NOT NULL FROM pleito.rejeicao_vaga "
        "WHERE vaga_id = %s",
        (vaga_id,),
    )[0] == [(versao_id, "fora do perfil", True)]


def test_aprovada_com_aprovacao_vencida_pode_ser_rejeitada(transacao):
    vaga_id, versao_id = _com_versao(transacao)
    _vencer(transacao, _aprovar(transacao, vaga_id, versao_id))
    _rejeitar(transacao, vaga_id, versao_id)
    assert _estado(transacao, vaga_id) == "rejeitada_pelo_filipe"


def test_aprovada_com_aprovacao_valida_nao_e_rejeitada(transacao):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, versao_id = _com_versao(transacao)
    _aprovar(transacao, vaga_id, versao_id)
    with pytest.raises(psycopg.errors.CheckViolation, match="aprovacao valida"):
        _rejeitar(transacao, vaga_id, versao_id)
    assert _estado(transacao, vaga_id) == "aprovada"


@pytest.mark.parametrize("estado", FORA_DA_DECISAO)
def test_rejeicao_fora_de_aguardando_e_aprovada_e_recusada(transacao, estado):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, versao_id = _com_versao(transacao, estado)
    with pytest.raises(psycopg.errors.CheckViolation, match="nao aguarda decisao"):
        _rejeitar(transacao, vaga_id, versao_id)
    assert _estado(transacao, vaga_id) == estado


def test_rejeicao_exige_a_ultima_versao_da_propria_vaga(transacao):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, velha = _com_versao(transacao)
    _, alheia = _com_versao(transacao)
    _versao(transacao, vaga_id, 2)
    for versao_id in (velha, alheia):
        with pytest.raises(psycopg.errors.CheckViolation, match="ultima"):
            _rejeitar(transacao, vaga_id, versao_id)
    assert _estado(transacao, vaga_id) == "aguardando_aprovacao"


@pytest.mark.parametrize("motivo", ("", "   ", "\n\t "))
def test_rejeicao_sem_motivo_e_recusada(transacao, motivo):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, versao_id = _com_versao(transacao)
    with pytest.raises(psycopg.errors.CheckViolation):
        _rejeitar(transacao, vaga_id, versao_id, motivo)
    assert _estado(transacao, vaga_id) == "aguardando_aprovacao"


@pytest.mark.parametrize("papel", (APP, CHAT, AGENTE, LEITURA))
def test_so_o_painel_grava_rejeicao(transacao, papel):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, versao_id = _com_versao(transacao)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        _rejeitar(transacao, vaga_id, versao_id, papel=papel)


def test_ninguem_reescreve_nem_apaga_rejeicao_e_o_painel_so_grava_tres_colunas(transacao):
    for papel in (PAINEL, APP, CHAT, AGENTE, LEITURA):
        for privilegio in ("UPDATE", "DELETE", "TRUNCATE"):
            assert not _um(
                transacao,
                "SELECT has_table_privilege(%s, 'pleito.rejeicao_vaga', %s)",
                (papel, privilegio),
            )
    colunas = como(
        transacao,
        None,
        """
        SELECT attname FROM pg_attribute
        WHERE attrelid = 'pleito.rejeicao_vaga'::regclass AND attnum > 0 AND NOT attisdropped
          AND has_column_privilege(%s, attrelid, attnum, 'INSERT')
        """,
        (PAINEL,),
    )[0]
    assert {linha[0] for linha in colunas} == {"vaga_id", "versao_id", "motivo"}
    for papel in (APP, CHAT, AGENTE, LEITURA):
        assert not _um(
            transacao,
            "SELECT has_any_column_privilege(%s, 'pleito.rejeicao_vaga', 'INSERT')",
            (papel,),
        )
    assert _um(
        transacao,
        "SELECT relrowsecurity FROM pg_class WHERE oid = 'pleito.rejeicao_vaga'::regclass",
    )


@pytest.mark.parametrize("papel", (APP, None))
@pytest.mark.parametrize("origem", ("aguardando_aprovacao", "aprovada"))
def test_ninguem_rejeita_sem_o_clique_registrado(transacao, papel, origem):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, _ = _com_versao(transacao, origem)
    with pytest.raises(psycopg.errors.CheckViolation, match="rejeicao registrada"):
        como(
            transacao,
            papel,
            "UPDATE pleito.vaga SET estado = 'rejeitada_pelo_filipe' WHERE id = %s",
            (vaga_id,),
        )
    assert _estado(transacao, vaga_id) == origem


def test_painel_continua_sem_update_na_vaga(transacao):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, _ = _com_versao(transacao)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        como(
            transacao,
            PAINEL,
            "UPDATE pleito.vaga SET estado = 'aprovada' WHERE id = %s",
            (vaga_id,),
        )


@pytest.mark.parametrize("estado", ("triada", "pontuada", "variante_gerada"))
@pytest.mark.parametrize(
    ("papel", "origem", "agente"),
    ((APP, "gerada", None), (AGENTE, "agente", "claude-ficticio")),
)
def test_versao_nova_leva_a_vaga_a_aguardar_decisao(transacao, estado, papel, origem, agente):
    vaga_id = _vaga(transacao, estado)
    _versao(transacao, vaga_id, papel=papel, origem=origem, agente=agente)
    assert _estado(transacao, vaga_id) == "aguardando_aprovacao"


@pytest.mark.parametrize("estado", ("descoberta", "rejeitada_pelo_filipe", "encerrada"))
def test_versao_nova_nao_reabre_outros_estados(transacao, estado):
    vaga_id = _vaga(transacao, estado)
    _versao(transacao, vaga_id)
    assert _estado(transacao, vaga_id) == estado


def test_versao_nova_nao_poe_vaga_descartada_na_fila(transacao):
    vaga_id = _vaga(transacao, "triada", "pre_nota_abaixo_do_minimo: 10")
    _versao(transacao, vaga_id)
    assert _estado(transacao, vaga_id) == "triada"


def test_triagem_ainda_pontua_a_vaga_que_foi_para_aprovacao_sem_nota_final(transacao):
    from src.triagem.repositorio import RepositorioPostgres

    vaga_id = _vaga(transacao, "triada")
    descartada = _vaga(transacao, "triada")
    _versao(transacao, vaga_id)
    _versao(transacao, descartada)
    transacao.execute("SET LOCAL ROLE pleito_app")
    repositorio = RepositorioPostgres(transacao, [vaga_id, descartada])
    achadas = {item.vaga.id: item for item in repositorio.aguardando()}
    assert set(achadas) == {vaga_id, descartada}
    repositorio.pontuar(vaga_id, 88, {"resultado": {"alertas": []}}, "modelo")
    repositorio.descartar(descartada, "pontuacao_invalida: esquema")
    assert repositorio.aguardando() == []
    transacao.execute("RESET ROLE")
    assert _estado(transacao, vaga_id) == "aguardando_aprovacao"
    assert _um(transacao, "SELECT nota FROM pleito.vaga WHERE id = %s", (vaga_id,)) == 88
    assert (
        _um(transacao, "SELECT motivo_descarte FROM pleito.vaga WHERE id = %s", (descartada,))
        == "pontuacao_invalida: esquema"
    )


def test_triagem_nao_descarta_vaga_em_decisao_que_ja_tem_nota_final(transacao):
    from src.triagem.contratos import TransicaoRecusada
    from src.triagem.repositorio import RepositorioPostgres

    vaga_id = _vaga(transacao, "triada")
    _versao(transacao, vaga_id)
    transacao.execute("SET LOCAL ROLE pleito_app")
    repositorio = RepositorioPostgres(transacao, [vaga_id])
    repositorio.pontuar(vaga_id, 88, {"resultado": {"alertas": []}}, "modelo")
    with pytest.raises(TransicaoRecusada):
        repositorio.descartar(vaga_id, "pontuacao_invalida: esquema")
    with pytest.raises(TransicaoRecusada):
        repositorio.pontuar(vaga_id, 10, {"resultado": {}}, "modelo")


def test_vaga_descartada_sai_da_decisao_e_nao_e_aprovada(transacao):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, versao_id = _com_versao(transacao)
    como(
        transacao,
        APP,
        "UPDATE pleito.vaga SET motivo_descarte = 'pontuacao_invalida' WHERE id = %s",
        (vaga_id,),
    )
    with pytest.raises(psycopg.errors.CheckViolation, match="nao aguarda decisao"):
        _aprovar(transacao, vaga_id, versao_id)


SQL_PENDENCIA = """
INSERT INTO pleito.pendencia (vaga_id, categoria, detalhe, link)
VALUES (%s, %s, 'abrir o portal', NULL)
RETURNING id
"""
SQL_MARCAR = """
INSERT INTO pleito.aplicacao_manual (pendencia_id, aprovacao_id) VALUES (%s, %s)
"""


def _pendencia(conexao, vaga_id: int, categoria: str = "gupy_manual", papel: str = PAINEL) -> int:
    with conexao.transaction(), conexao.cursor() as cursor:
        cursor.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(papel)))
        cursor.execute(SQL_PENDENCIA, (vaga_id, categoria))
        criada = cursor.fetchone()[0]
        cursor.execute("RESET ROLE")
    return criada


def _para_marcar(conexao) -> tuple[int, int, int]:
    vaga_id, versao_id = _com_versao(conexao)
    aprovacao_id = _aprovar(conexao, vaga_id, versao_id)
    return vaga_id, _pendencia(conexao, vaga_id), aprovacao_id


def test_marcar_aplicada_manual_consome_a_aprovacao_e_cria_a_candidatura(transacao):
    vaga_id, pendencia_id, aprovacao_id = _para_marcar(transacao)
    como(transacao, PAINEL, SQL_MARCAR, (pendencia_id, aprovacao_id))
    assert _estado(transacao, vaga_id) == "aplicada_aguardando_confirmacao"
    assert como(
        transacao,
        None,
        "SELECT aprovacao_id, plataforma, manual FROM pleito.candidatura WHERE vaga_id = %s",
        (vaga_id,),
    )[0] == [(aprovacao_id, "gupy", True)]
    assert _um(
        transacao,
        "SELECT resolvida_em IS NOT NULL FROM pleito.pendencia WHERE id = %s",
        (pendencia_id,),
    )
    assert _um(
        transacao,
        "SELECT consumida_em IS NOT NULL FROM pleito.aprovacao WHERE id = %s",
        (aprovacao_id,),
    )
    assert _um(
        transacao,
        "SELECT count(*) FROM pleito.auditoria WHERE acao = 'marcar_aplicada_manual' "
        "AND entidade_id = %s",
        (str(pendencia_id),),
    ) == 1


def test_marcar_duas_vezes_e_recusado(transacao):
    psycopg = pytest.importorskip("psycopg")
    _, pendencia_id, aprovacao_id = _para_marcar(transacao)
    como(transacao, PAINEL, SQL_MARCAR, (pendencia_id, aprovacao_id))
    with pytest.raises(psycopg.errors.UniqueViolation):
        como(transacao, PAINEL, SQL_MARCAR, (pendencia_id, aprovacao_id))


def _invalidar(conexao, aprovacao_id: int) -> None:
    como(
        conexao,
        None,
        "UPDATE pleito.aprovacao SET invalidada_em = now() WHERE id = %s",
        (aprovacao_id,),
    )


@pytest.mark.parametrize("estragar", (_vencer, _invalidar))
def test_marcar_com_aprovacao_que_nao_vale_mais_e_recusado(transacao, estragar):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, pendencia_id, aprovacao_id = _para_marcar(transacao)
    estragar(transacao, aprovacao_id)
    with pytest.raises(psycopg.errors.CheckViolation, match="nao e a valida"):
        como(transacao, PAINEL, SQL_MARCAR, (pendencia_id, aprovacao_id))
    assert _candidaturas(transacao, vaga_id) == 0


def test_marcar_depois_de_versao_nova_e_recusado(transacao):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, pendencia_id, aprovacao_id = _para_marcar(transacao)
    _versao(transacao, vaga_id, 2)
    with pytest.raises(psycopg.errors.CheckViolation, match="nao e a valida"):
        como(transacao, PAINEL, SQL_MARCAR, (pendencia_id, aprovacao_id))
    assert _candidaturas(transacao, vaga_id) == 0
    assert _estado(transacao, vaga_id) == "aguardando_aprovacao"


def _candidaturas(conexao, vaga_id: int) -> int:
    return _um(conexao, "SELECT count(*) FROM pleito.candidatura WHERE vaga_id = %s", (vaga_id,))


def test_marcar_com_aprovacao_de_outra_vaga_e_recusado(transacao):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, pendencia_id, _ = _para_marcar(transacao)
    _, _, alheia = _para_marcar(transacao)
    with pytest.raises(psycopg.errors.CheckViolation):
        como(transacao, PAINEL, SQL_MARCAR, (pendencia_id, alheia))
    assert _estado(transacao, vaga_id) == "aprovada"


def test_pendencia_resolvida_nao_reabre_e_a_aberta_nao_duplica(transacao):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, pendencia_id, _ = _para_marcar(transacao)
    with pytest.raises(psycopg.errors.UniqueViolation):
        _pendencia(transacao, vaga_id)
    resolver = "UPDATE pleito.pendencia SET resolvida_em = now() WHERE id = %s"
    assert como(transacao, PAINEL, resolver, (pendencia_id,))[1] == 1
    reabrir = "UPDATE pleito.pendencia SET resolvida_em = NULL WHERE id = %s"
    assert como(transacao, PAINEL, reabrir, (pendencia_id,))[1] == 0
    assert como(transacao, APP, reabrir, (pendencia_id,))[1] == 0


def test_pendencia_de_outra_categoria_nao_e_criada_pelo_painel_nem_vira_candidatura(transacao):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, _, aprovacao_id = _para_marcar(transacao)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        _pendencia(transacao, vaga_id, "curriculo_invalido")
    outra = _pendencia(transacao, vaga_id, "curriculo_invalido", APP)
    with pytest.raises(psycopg.errors.UniqueViolation):
        como(transacao, PAINEL, SQL_MARCAR, (outra, aprovacao_id))
    assert _estado(transacao, vaga_id) == "aprovada"


@pytest.fixture
def criadas(banco):
    vagas: list[int] = []
    yield vagas
    banco.rollback()
    with banco.cursor() as cursor:
        cursor.execute(
            """
            DELETE FROM pleito.auditoria
            WHERE (entidade = 'vaga' AND entidade_id = ANY(%s::text[]))
               OR (entidade = 'aprovacao' AND entidade_id IN (
                   SELECT id::text FROM pleito.aprovacao WHERE vaga_id = ANY(%s)))
            """,
            (vagas, vagas),
        )
        cursor.execute("DELETE FROM pleito.vaga WHERE id = ANY(%s)", (vagas,))
    banco.commit()


def _comitada(banco, criadas: list[int]) -> tuple[int, int]:
    vaga_id, versao_id = _com_versao(banco)
    criadas.append(vaga_id)
    banco.commit()
    return vaga_id, versao_id


def _correr(primeira_papel: str, primeira: tuple, segunda: Tentativa) -> None:
    conexao = _conexao_nova(primeira_papel)
    try:
        with conexao.cursor() as cursor:
            cursor.execute(*primeira)
        segunda.start()
        time.sleep(1.0)
        assert not segunda.concluida
        conexao.commit()
        segunda.join(20)
    finally:
        conexao.close()
    assert segunda.concluida


def test_duas_aprovacoes_ao_mesmo_tempo_deixam_uma_so(banco, criadas):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, versao_id = _comitada(banco, criadas)
    parametros = (vaga_id, versao_id, _hash(vaga_id, 1))
    segunda = Tentativa(SQL_APROVAR, parametros, PAINEL)
    _correr(PAINEL, (SQL_APROVAR, parametros), segunda)
    assert isinstance(segunda.erro, psycopg.errors.UniqueViolation)
    assert _aprovacoes(banco, vaga_id) == 1
    banco.rollback()


def test_versao_nova_durante_a_aprovacao_invalida_o_que_foi_aprovado(banco, criadas):
    vaga_id, versao_id = _comitada(banco, criadas)
    nova = Tentativa(
        """
        INSERT INTO pleito.versao_curriculo (
            vaga_id, familia, idioma, numero, caminho_tex, caminho_pdf, hash_pdf, paginas, origem
        )
        VALUES (%s, 'dados_ml_ia', 'pt', 2, 'a.tex', 'a.pdf', %s, 1, 'refeita')
        """,
        (vaga_id, _hash(vaga_id, 2)),
        APP,
    )
    _correr(PAINEL, (SQL_APROVAR, (vaga_id, versao_id, _hash(vaga_id, 1))), nova)
    assert nova.erro is None
    assert _estado(banco, vaga_id) == "aguardando_aprovacao"
    assert _um(
        banco,
        "SELECT invalidada_em IS NOT NULL FROM pleito.aprovacao WHERE vaga_id = %s",
        (vaga_id,),
    )
    banco.rollback()


def test_rejeicao_durante_a_aprovacao_espera_e_e_recusada(banco, criadas):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, versao_id = _comitada(banco, criadas)
    rejeicao = Tentativa(SQL_REJEITAR, (vaga_id, versao_id, "tarde demais"), PAINEL)
    _correr(PAINEL, (SQL_APROVAR, (vaga_id, versao_id, _hash(vaga_id, 1))), rejeicao)
    assert isinstance(rejeicao.erro, psycopg.errors.CheckViolation)
    assert _estado(banco, vaga_id) == "aprovada"
    banco.rollback()


def _como_painel(componente: str):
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


def test_o_repositorio_do_painel_decide_no_banco_de_verdade(banco, criadas, monkeypatch):
    monkeypatch.setattr(decisoes_banco, "conectar", _como_painel)
    repositorio = RepositorioBancoDecisoes()
    aprovada, versao_a = _comitada(banco, criadas)
    recusada, versao_r = _comitada(banco, criadas)
    validade = datetime.now(UTC) + timedelta(hours=1)

    assert {aprovada, recusada} <= {vaga.id for vaga in repositorio.listar()}
    assert repositorio.registrar(recusada, "pedir_refacao", {"versao_id": versao_r, "motivo": "a"})
    assert not repositorio.registrar(
        recusada, "pedir_refacao", {"versao_id": versao_r, "motivo": "a"}
    )
    assert repositorio.aprovar(aprovada, versao_a, _hash(aprovada, 1), validade, {})
    with pytest.raises(DecisaoDeVagaRecusada) as erro:
        repositorio.aprovar(aprovada, versao_a, _hash(aprovada, 1), validade, {})
    assert erro.value.chave == "ja_aprovada"
    repositorio.rejeitar(recusada, versao_r, "fora do perfil", {"motivo": "fora do perfil"})

    assert repositorio.vaga(aprovada).estado == "aprovada"
    assert not repositorio.vaga(aprovada).pontuada
    assert repositorio.vaga(aprovada).aprovacao_valida
    assert repositorio.vaga(recusada).estado == "rejeitada_pelo_filipe"


SQL_LIMITE = "SELECT pleito.abrir_pendencia_do_agente(%s, 'claude-ficticio')"


def _limites(conexao, vaga_id: int) -> list:
    return como(
        conexao,
        None,
        "SELECT categoria, detalhe FROM pleito.pendencia WHERE vaga_id = %s",
        (vaga_id,),
    )[0]


@pytest.mark.parametrize(
    "estado", ("triada", "pontuada", "variante_gerada", "aguardando_aprovacao")
)
def test_agente_abre_uma_e_so_uma_pendencia_de_limite_por_vaga(transacao, estado):
    vaga_id = _vaga(transacao, estado)
    como(transacao, AGENTE, SQL_LIMITE, (vaga_id,))
    como(transacao, AGENTE, SQL_LIMITE, (vaga_id,))
    assert _limites(transacao, vaga_id) == [
        ("limite_do_agente", "O agente usou todas as tentativas de curriculo desta vaga.")
    ]
    assert como(
        transacao,
        None,
        "SELECT ator, acao, depois ->> 'categoria' FROM pleito.auditoria "
        "WHERE entidade = 'pendencia' AND depois ->> 'vaga_id' = %s",
        (str(vaga_id),),
    )[0] == [("agente:claude-ficticio", "abrir_pendencia", "limite_do_agente")]


@pytest.mark.parametrize(
    "estado", ("aprovada", "aplicada_confirmada", "rejeitada_pelo_filipe", "encerrada")
)
def test_vaga_decidida_nao_abre_pendencia_do_agente(transacao, estado):
    vaga_id = _vaga(transacao, estado)
    como(transacao, AGENTE, SQL_LIMITE, (vaga_id,))
    assert _limites(transacao, vaga_id) == []


def test_vaga_inexistente_nao_abre_pendencia_nem_auditoria(transacao):
    contar = "SELECT count(*) FROM pleito.auditoria WHERE acao = 'abrir_pendencia'"
    antes = _um(transacao, contar)
    como(transacao, AGENTE, SQL_LIMITE, (2**62,))
    assert _um(transacao, contar) == antes


@pytest.mark.parametrize("papel", (APP, PAINEL, CHAT, LEITURA))
def test_outros_papeis_nao_executam_a_pendencia_do_agente(transacao, papel):
    psycopg = pytest.importorskip("psycopg")
    vaga_id = _vaga(transacao, "triada")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        como(transacao, papel, SQL_LIMITE, (vaga_id,))


@pytest.mark.parametrize(
    "comando",
    (
        "SELECT 1 FROM pleito.pendencia",
        "INSERT INTO pleito.pendencia (vaga_id, categoria, detalhe) VALUES (1, 'a', 'b')",
        "UPDATE pleito.pendencia SET resolvida_em = now() WHERE false",
        "DELETE FROM pleito.pendencia WHERE false",
    ),
)
def test_agente_continua_sem_acesso_direto_a_pendencia(transacao, comando):
    psycopg = pytest.importorskip("psycopg")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        como(transacao, AGENTE, comando)


def test_app_continua_abrindo_e_resolvendo_pendencia_com_rls_ligado(transacao):
    vaga_id = _vaga(transacao, "triada")
    pendencia_id = _pendencia(transacao, vaga_id, "curriculo_invalido", APP)
    resolver = "UPDATE pleito.pendencia SET resolvida_em = now() WHERE id = %s"
    assert como(transacao, APP, resolver, (pendencia_id,))[1] == 1


def _como_app():
    psycopg = pytest.importorskip("psycopg")
    conexao = psycopg.connect(
        host=os.getenv("POSTGRES_HOST"),
        port=int(os.getenv("POSTGRES_PORT")),
        dbname=os.getenv("POSTGRES_DB"),
        user=os.getenv("POSTGRES_USER"),
        password=os.getenv("POSTGRES_PASSWORD"),
    )
    conexao.execute("SET ROLE pleito_app")
    conexao.execute("SET search_path TO pleito, public")
    conexao.commit()
    return conexao


def test_o_pedido_do_painel_e_atendido_uma_vez_so_pelo_papel_app(banco, criadas, monkeypatch):
    monkeypatch.setattr(decisoes_banco, "conectar", _como_painel)
    vaga_id, versao_id = _comitada(banco, criadas)
    RepositorioBancoDecisoes().registrar(
        vaga_id, ACAO_PEDIR, {"versao_id": versao_id, "motivo": "mais dados"}
    )
    fila, concorrente = FilaNoBanco(_como_app, "painel"), FilaNoBanco(_como_app, "painel")
    meus = [um for um in fila.pendentes() if um.vaga_id == vaga_id]

    assert [(um.versao_id, um.motivo) for um in meus] == [(versao_id, "mais dados")]
    assert fila.reservar(meus[0])
    assert not concorrente.reservar(meus[0])
    situacao = fila.situacao(meus[0])
    assert (situacao.estado, situacao.descartada, situacao.aprovada) == (
        "aguardando_aprovacao",
        False,
        False,
    )
    assert (situacao.ultima_versao_id, situacao.familia, situacao.idioma) == (
        versao_id,
        "dados_ml_ia",
        "pt",
    )
    fila.encerrar(meus[0], ACAO_ATENDIDA, {"versao_id": versao_id, "numero": 2})
    fila.liberar(meus[0])

    assert [um for um in fila.pendentes() if um.vaga_id == vaga_id] == []
    assert not concorrente.reservar(meus[0])


def test_dois_pedidos_da_mesma_vaga_nao_rodam_ao_mesmo_tempo(banco, criadas, monkeypatch):
    monkeypatch.setattr(decisoes_banco, "conectar", _como_painel)
    vaga_id, versao_id = _comitada(banco, criadas)
    for motivo in ("mais dados", "menos texto"):
        _pedir_refacao(banco, PAINEL, "painel", vaga_id, versao_id, motivo)
    banco.commit()
    fila, concorrente = FilaNoBanco(_como_app, "painel"), FilaNoBanco(_como_app, "painel")
    primeiro, segundo = (um for um in fila.pendentes() if um.vaga_id == vaga_id)

    assert fila.reservar(primeiro)
    assert not concorrente.reservar(segundo)
    fila.liberar(primeiro)
    assert concorrente.reservar(segundo)
    concorrente.liberar(segundo)


SQL_PEDIR = """
INSERT INTO pleito.auditoria (ator, acao, entidade, entidade_id, depois)
VALUES (%s, %s, 'vaga', %s, %s::jsonb)
"""


def _pedir_refacao(
    conexao, papel: str | None, ator: str, vaga_id: int, versao_id: int, motivo: str = "x"
) -> None:
    pedido = json.dumps({"versao_id": versao_id, "motivo": motivo})
    como(conexao, papel, SQL_PEDIR, (ator, ACAO_PEDIR, str(vaga_id), pedido))


@pytest.mark.parametrize("ator", ("painel", "agente:x"))
def test_app_nao_forja_pedido_de_nova_versao(transacao, ator):
    psycopg = pytest.importorskip("psycopg")
    vaga_id, versao_id = _com_versao(transacao)
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="so o painel registra"):
        _pedir_refacao(transacao, APP, ator, vaga_id, versao_id)
    como(transacao, APP, SQL_PEDIR, ("app", ACAO_ATENDIDA, str(vaga_id), "{}"))


def test_pedido_escrito_por_outro_ator_nao_entra_na_fila(banco, criadas):
    vaga_id, versao_id = _comitada(banco, criadas)
    _pedir_refacao(banco, None, "agente:x", vaga_id, versao_id)
    banco.commit()

    pendentes = FilaNoBanco(_como_app, "painel").pendentes()

    assert vaga_id not in {um.vaga_id for um in pendentes}
