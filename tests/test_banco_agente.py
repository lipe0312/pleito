from __future__ import annotations

import hashlib
import uuid

import psycopg
import pytest
from psycopg import sql

from src.config import carregar
from src.db.versao_curriculo import NovaVersao, Origem, historico_da_vaga, registrar_versao

PAPEL = "pleito_agente"
AGENTE = "claude-ficticio"
OUTRO_AGENTE = "muse-ficticio"
OUTROS_PAPEIS = ("pleito_app", "pleito_painel", "pleito_chat", "pleito_leitura")
COLUNAS_DA_VERSAO = {
    "vaga_id",
    "familia",
    "idioma",
    "numero",
    "caminho_tex",
    "caminho_pdf",
    "hash_pdf",
    "paginas",
    "linhas_livres",
    "validacao",
    "prompt_versao",
    "modelo",
    "origem",
    "agente",
}
INSERCAO_ESPERADA = {
    "versao_curriculo": COLUNAS_DA_VERSAO,
    "rodada_agente": {"agente"},
    "entrega_agente": {"rodada_id", "vaga_id", "versao_id", "agente"},
    "pedido_decisao": {"rodada_id", "vaga_id", "versao_id", "agente", "pedido", "motivo"},
}
LEITURA_INTEIRA = {
    "vaga",
    "versao_curriculo",
    "rodada_agente",
    "entrega_agente",
    "motivo_da_nota",
}
LEITURA_POR_COLUNA = {
    "flag_sistema": {"chave", "ligada"},
    "empresa": {"id", "nome"},
    "fonte": {"id", "slug", "nome"},
}
RECUSAS = (psycopg.errors.InsufficientPrivilege,)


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


def _hash(vaga_id: int, numero: int) -> bytes:
    return hashlib.sha256(f"{vaga_id}-{numero}".encode()).digest()


def _vaga(conexao, estado: str = "triada") -> int:
    identificador = uuid.uuid4().hex
    return como(
        conexao,
        None,
        """
        INSERT INTO vaga (fonte_id, id_externo, url, titulo, hash_conteudo, estado)
        VALUES (
            (SELECT id FROM fonte WHERE slug = 'greenhouse'),
            %s, 'https://example.invalid/vaga', 'Vaga ficticia', %s, %s::estado_vaga
        )
        RETURNING id
        """,
        (f"teste-agente-{identificador}", hashlib.sha256(identificador.encode()).digest(), estado),
    )[0][0][0]


def _versao(
    conexao,
    vaga_id: int | None,
    numero: int = 1,
    papel: str | None = PAPEL,
    origem: str = "agente",
    agente: str | None = AGENTE,
    paginas: int = 1,
) -> int:
    return como(
        conexao,
        papel,
        """
        INSERT INTO versao_curriculo (
            vaga_id, familia, idioma, numero, caminho_tex, caminho_pdf, hash_pdf, paginas,
            origem, agente, validacao
        )
        VALUES (
            %s, 'dados_ml_ia', 'pt', %s, 'cv.tex', 'cv.pdf', %s, %s, %s::origem_versao, %s,
            '{"aprovado": true, "bloqueios": []}'::jsonb
        )
        RETURNING id
        """,
        (vaga_id, numero, _hash(vaga_id or 0, numero), paginas, origem, agente),
    )[0][0][0]


def _rodada(conexao, agente: str = AGENTE) -> int:
    return como(
        conexao, PAPEL, "INSERT INTO rodada_agente (agente) VALUES (%s) RETURNING id", (agente,)
    )[0][0][0]


def _entrega(conexao, rodada_id: int, vaga_id: int, versao_id: int, agente: str = AGENTE) -> int:
    return como(
        conexao,
        PAPEL,
        """
        INSERT INTO entrega_agente (rodada_id, vaga_id, versao_id, agente)
        VALUES (%s, %s, %s, %s) RETURNING id
        """,
        (rodada_id, vaga_id, versao_id, agente),
    )[0][0][0]


def _pedido(
    conexao,
    rodada_id: int,
    vaga_id: int,
    versao_id: int,
    pedido: str = "aprovar",
    agente: str = AGENTE,
    papel: str = PAPEL,
) -> int:
    como(
        conexao,
        papel,
        """
        INSERT INTO pedido_decisao (rodada_id, vaga_id, versao_id, agente, pedido, motivo)
        VALUES (%s, %s, %s, %s, %s::tipo_pedido, 'motivo ficticio')
        """,
        (rodada_id, vaga_id, versao_id, agente, pedido),
    )
    return como(
        conexao, None, "SELECT max(id) FROM pedido_decisao WHERE versao_id = %s", (versao_id,)
    )[0][0][0]


def _entregue(conexao, estado: str = "triada") -> tuple[int, int, int]:
    vaga_id = _vaga(conexao, estado)
    versao_id = _versao(conexao, vaga_id)
    rodada_id = _rodada(conexao)
    _entrega(conexao, rodada_id, vaga_id, versao_id)
    return rodada_id, vaga_id, versao_id


def _aprovar(conexao, vaga_id: int, versao_id: int, numero: int = 1) -> int:
    return como(
        conexao,
        "pleito_painel",
        """
        INSERT INTO aprovacao (vaga_id, versao_id, hash_aprovado, expira_em)
        VALUES (%s, %s, %s, now() + interval '1 day') RETURNING id
        """,
        (vaga_id, versao_id, _hash(vaga_id, numero)),
    )[0][0][0]


def _confirmar(conexao, pedido_id: int, papel: str = "pleito_painel") -> int:
    return como(
        conexao,
        papel,
        "UPDATE pedido_decisao SET confirmado_em = now() WHERE id = %s",
        (pedido_id,),
    )[1]


def _auditoria(conexao, entidade: str, entidade_id: int) -> list:
    return como(
        conexao,
        None,
        "SELECT ator, acao FROM auditoria WHERE entidade = %s AND entidade_id = %s ORDER BY id",
        (entidade, str(entidade_id)),
    )[0]


def _estado(conexao, vaga_id: int) -> str:
    return como(conexao, None, "SELECT estado::text FROM vaga WHERE id = %s", (vaga_id,))[0][0][0]


def _colunas_com(conexao, papel: str, privilegio: str) -> dict[str, set[str]]:
    linhas = como(
        conexao,
        None,
        """
        SELECT c.relname, a.attname
        FROM pg_class c
        JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
        WHERE c.relnamespace = 'pleito'::regnamespace
          AND c.relkind IN ('r', 'v', 'p', 'm')
          AND has_column_privilege(%s, c.oid, a.attnum, %s)
        """,
        (papel, privilegio),
    )[0]
    colunas: dict[str, set[str]] = {}
    for tabela, coluna in linhas:
        colunas.setdefault(tabela, set()).add(coluna)
    return colunas


def test_familias_do_banco_sao_as_da_config(transacao):
    do_banco = como(transacao, None, "SELECT unnest(enum_range(NULL::familia))::text")[0]
    da_config = carregar("padroes_curriculo")["foco_sobre"]
    assert {linha[0] for linha in do_banco} == set(da_config)


def test_toda_familia_da_config_entra_em_versao_e_em_resposta(transacao):
    vaga_id = _vaga(transacao)
    for numero, familia in enumerate(carregar("padroes_curriculo")["foco_sobre"], start=1):
        como(
            transacao,
            "pleito_app",
            """
            INSERT INTO versao_curriculo (
                vaga_id, familia, idioma, numero, caminho_tex, caminho_pdf, hash_pdf, paginas
            )
            VALUES (%s, %s::familia, 'pt', %s, 'cv.tex', 'cv.pdf', %s, 1)
            """,
            (vaga_id, familia, numero, _hash(vaga_id, numero)),
        )
        como(
            transacao,
            "pleito_painel",
            """
            INSERT INTO resposta_banco (pergunta, resposta, idioma, familia)
            VALUES (%s, 'Resposta ficticia', 'pt', %s::familia)
            """,
            (f"Pergunta ficticia {uuid.uuid4().hex}", familia),
        )


def test_insercao_do_agente_so_nas_colunas_previstas(transacao):
    assert _colunas_com(transacao, PAPEL, "INSERT") == INSERCAO_ESPERADA


def test_leitura_do_agente_so_no_que_a_rodada_precisa(transacao):
    colunas = _colunas_com(transacao, PAPEL, "SELECT")
    assert set(colunas) == LEITURA_INTEIRA | set(LEITURA_POR_COLUNA)
    assert {tabela: colunas[tabela] for tabela in LEITURA_POR_COLUNA} == LEITURA_POR_COLUNA


def test_agente_le_o_nome_da_fonte_e_da_empresa(transacao):
    assert como(transacao, PAPEL, "SELECT nome FROM fonte WHERE slug = 'greenhouse'")[0] == [
        ("Greenhouse",)
    ]
    como(transacao, PAPEL, "SELECT id, nome FROM empresa LIMIT 1")


def test_agente_nao_atualiza_nem_apaga_nada(transacao):
    assert _colunas_com(transacao, PAPEL, "UPDATE") == {}
    apagaveis = como(
        transacao,
        None,
        """
        SELECT relname FROM pg_class
        WHERE relnamespace = 'pleito'::regnamespace AND relkind IN ('r', 'v', 'p', 'm')
          AND (has_table_privilege(%s, oid, 'DELETE') OR has_table_privilege(%s, oid, 'TRUNCATE'))
        """,
        (PAPEL, PAPEL),
    )[0]
    assert apagaveis == []


@pytest.mark.parametrize(
    "comando",
    (
        "INSERT INTO aprovacao (vaga_id, versao_id, hash_aprovado, expira_em) "
        "VALUES (1, 1, '\\x00', now() + interval '1 day')",
        "SELECT 1 FROM aprovacao",
        "UPDATE aprovacao SET consumida_em = now() WHERE false",
        "DELETE FROM aprovacao WHERE false",
        "INSERT INTO candidatura (vaga_id, versao_id, aprovacao_id, plataforma) "
        "VALUES (1, 1, 1, 'x')",
        "SELECT 1 FROM candidatura",
        "UPDATE candidatura SET prova_em = now() WHERE false",
        "SELECT 1 FROM evento_email",
        "INSERT INTO evento_email (id_mensagem, remetente, tipo, confianca, recebido_em) "
        "VALUES ('x', 'x', 'x', 0, now())",
        "SELECT 1 FROM uso_llm",
        "INSERT INTO uso_llm (etapa, provedor, modelo, tier) VALUES ('x', 'x', 'x', 'x')",
        "SELECT 1 FROM auditoria",
        "INSERT INTO auditoria (ator, acao, entidade) VALUES ('painel', 'x', 'x')",
        "UPDATE auditoria SET ator = 'x' WHERE false",
        "DELETE FROM auditoria WHERE false",
        "SELECT 1 FROM resposta_banco",
        "SELECT 1 FROM pendencia",
        "SELECT 1 FROM historico_versao_curriculo",
        "UPDATE vaga SET estado = 'aprovada' WHERE false",
        "UPDATE versao_curriculo SET nivel = 'campeao' WHERE false",
        "SELECT motivo FROM flag_sistema",
        "SELECT alvo FROM empresa",
        "SELECT observacao FROM fonte",
        "UPDATE empresa SET alvo = true WHERE false",
        "UPDATE fonte SET ativa = true WHERE false",
        "UPDATE flag_sistema SET ligada = true WHERE false",
        "UPDATE rodada_agente SET agente = 'outro' WHERE false",
        "UPDATE entrega_agente SET decisao = 'aprovar' WHERE false",
        "DELETE FROM entrega_agente WHERE false",
        "SELECT 1 FROM pedido_decisao",
        "UPDATE pedido_decisao SET confirmado_em = now() WHERE false",
        "DELETE FROM pedido_decisao WHERE false",
    ),
)
def test_comando_negado_ao_agente(transacao, comando):
    with pytest.raises(RECUSAS):
        como(transacao, PAPEL, comando)


def test_agente_so_enxerga_a_flag_sistema_ativo(transacao):
    linhas = como(transacao, PAPEL, "SELECT chave FROM flag_sistema")[0]
    assert linhas == [("sistema_ativo",)]


def test_papel_do_agente_nao_herda_de_ninguem_e_o_login_so_herda_dele(transacao):
    papeis = como(
        transacao,
        None,
        """
        SELECT rolname, rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls OR rolreplication
        FROM pg_roles WHERE rolname IN ('pleito_agente', 'pleito_agente_login') ORDER BY rolname
        """,
    )[0]
    assert papeis == [("pleito_agente", False), ("pleito_agente_login", False)]
    herdados = como(
        transacao,
        None,
        """
        SELECT membro.rolname, papel.rolname
        FROM pg_auth_members m
        JOIN pg_roles membro ON membro.oid = m.member
        JOIN pg_roles papel ON papel.oid = m.roleid
        WHERE membro.rolname IN ('pleito_agente', 'pleito_agente_login')
        """,
    )[0]
    assert herdados == [("pleito_agente_login", "pleito_agente")]
    assert como(
        transacao, None, "SELECT rolcanlogin FROM pg_roles WHERE rolname = %s", (PAPEL,)
    )[0] == [(False,)]


def test_modulo_registra_versao_com_o_papel_do_agente(transacao):
    vaga_id = _vaga(transacao)
    nova = NovaVersao(
        vaga_id=vaga_id,
        familia="iot_embarcados_visao",
        idioma="pt",
        caminho_tex="cv.tex",
        caminho_pdf="cv.pdf",
        hash_pdf=_hash(vaga_id, 1),
        paginas=1,
        prompt_versao="p-v1",
        modelo="modelo-ficticio",
        origem=Origem.AGENTE,
        agente=AGENTE,
    )
    with transacao.transaction(), transacao.cursor() as cursor:
        cursor.execute("SET LOCAL ROLE pleito_agente")
        registro = registrar_versao(transacao, nova)
        cursor.execute("RESET ROLE")
    assert registro.numero == 1
    (versao,) = historico_da_vaga(transacao, vaga_id)
    assert (versao.origem, versao.agente, versao.entregue_em) == (Origem.AGENTE, AGENTE, None)


@pytest.mark.parametrize("origem", ("gerada", "refeita", "chat"))
def test_agente_nao_grava_versao_de_outra_origem(transacao, origem):
    vaga_id = _vaga(transacao)
    with pytest.raises(RECUSAS):
        _versao(transacao, vaga_id, origem=origem, agente=None)


@pytest.mark.parametrize("paginas", (0, 2))
def test_agente_nao_grava_versao_fora_de_uma_pagina(transacao, paginas):
    vaga_id = _vaga(transacao)
    with pytest.raises(RECUSAS):
        _versao(transacao, vaga_id, paginas=paginas)


@pytest.mark.parametrize("papel", OUTROS_PAPEIS)
def test_outro_papel_nao_grava_versao_como_agente(transacao, papel):
    vaga_id = _vaga(transacao, "aguardando_aprovacao")
    with pytest.raises(RECUSAS):
        _versao(transacao, vaga_id, papel=papel)


def test_nome_do_agente_so_e_obrigatorio_e_permitido_na_origem_agente(transacao):
    vaga_id = _vaga(transacao)
    with pytest.raises(psycopg.errors.CheckViolation):
        _versao(transacao, vaga_id, agente=None)
    with pytest.raises(psycopg.errors.CheckViolation):
        _versao(transacao, vaga_id, papel="pleito_app", origem="gerada")
    assert _versao(transacao, vaga_id, papel="pleito_app", origem="gerada", agente=None)


@pytest.mark.parametrize("nome", ("", "Claude", "claude; DROP", "a" * 80, "claude\nbanco"))
def test_nome_de_agente_fora_do_formato_e_recusado(transacao, nome):
    with pytest.raises(psycopg.errors.CheckViolation):
        _rodada(transacao, nome)


@pytest.mark.parametrize(
    "estado", ("triada", "pontuada", "variante_gerada", "aguardando_aprovacao")
)
def test_agente_propoe_em_vaga_ainda_nao_decidida(transacao, estado):
    vaga_id = _vaga(transacao, estado)
    assert _versao(transacao, vaga_id)
    assert _estado(transacao, vaga_id) == "aguardando_aprovacao"


@pytest.mark.parametrize(
    "estado",
    (
        "descoberta",
        "aprovada",
        "pendente",
        "aplicada_aguardando_confirmacao",
        "aplicada_confirmada",
        "entrevista",
        "rejeitada_pelo_filipe",
        "encerrada",
    ),
)
def test_agente_nao_propoe_em_vaga_decidida_ou_sem_triagem(transacao, estado):
    vaga_id = _vaga(transacao, estado)
    with pytest.raises(psycopg.errors.CheckViolation):
        _versao(transacao, vaga_id)
    assert _estado(transacao, vaga_id) == estado


def test_agente_nao_grava_versao_sem_vaga(transacao):
    with pytest.raises(psycopg.errors.CheckViolation):
        _versao(transacao, None)


def test_versao_do_agente_nao_derruba_aprovacao_valida(transacao):
    vaga_id = _vaga(transacao, "aguardando_aprovacao")
    versao_id = _versao(transacao, vaga_id)
    aprovacao_id = _aprovar(transacao, vaga_id, versao_id)
    with pytest.raises(psycopg.errors.CheckViolation):
        _versao(transacao, vaga_id, 2)
    assert como(
        transacao, None, "SELECT invalidada_em FROM aprovacao WHERE id = %s", (aprovacao_id,)
    )[0] == [(None,)]


def _aprovacao_expirada(conexao, consumida: bool) -> int:
    vaga_id = _vaga(conexao, "aguardando_aprovacao")
    versao_id = _versao(conexao, vaga_id)
    como(
        conexao,
        None,
        """
        INSERT INTO aprovacao (vaga_id, versao_id, hash_aprovado, expira_em, consumida_em)
        VALUES (
            %s, %s, %s, now() - interval '1 day',
            CASE WHEN %s THEN now() - interval '2 days' END
        )
        """,
        (vaga_id, versao_id, _hash(vaga_id, 1), consumida),
    )
    return vaga_id


def test_aprovacao_consumida_e_expirada_ainda_recusa_versao_do_agente(transacao):
    vaga_id = _aprovacao_expirada(transacao, consumida=True)
    with pytest.raises(psycopg.errors.CheckViolation, match="aprovacao valida"):
        _versao(transacao, vaga_id, 2)


def test_aprovacao_expirada_e_nao_consumida_aceita_versao_do_agente(transacao):
    vaga_id = _aprovacao_expirada(transacao, consumida=False)
    assert _versao(transacao, vaga_id, 2)


def test_mesma_vaga_e_versao_nao_e_entregue_duas_vezes(transacao):
    _, vaga_id, versao_id = _entregue(transacao)
    outra_rodada = _rodada(transacao)
    with pytest.raises(psycopg.errors.UniqueViolation):
        _entrega(transacao, outra_rodada, vaga_id, versao_id)
    v2 = _versao(transacao, vaga_id, 2)
    assert _entrega(transacao, outra_rodada, vaga_id, v2)


def test_entrega_exige_versao_da_propria_vaga(transacao):
    _, _, versao_id = _entregue(transacao)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        _entrega(transacao, _rodada(transacao), _vaga(transacao), versao_id)


def test_entrega_exige_rodada_do_proprio_agente(transacao):
    vaga_id = _vaga(transacao)
    versao_id = _versao(transacao, vaga_id)
    rodada_alheia = _rodada(transacao, OUTRO_AGENTE)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        _entrega(transacao, rodada_alheia, vaga_id, versao_id)


def test_agente_nao_grava_a_decisao_da_entrega(transacao):
    vaga_id = _vaga(transacao)
    versao_id = _versao(transacao, vaga_id)
    with pytest.raises(RECUSAS):
        como(
            transacao,
            PAPEL,
            """
            INSERT INTO entrega_agente (rodada_id, vaga_id, versao_id, agente, decisao)
            VALUES (%s, %s, %s, %s, 'aprovar')
            """,
            (_rodada(transacao), vaga_id, versao_id, AGENTE),
        )


@pytest.mark.parametrize("pedido", ("aprovar", "rejeitar", "ajustar", "adiar"))
def test_pedido_do_agente_nao_muda_estado_nem_cria_aprovacao(transacao, pedido):
    rodada_id, vaga_id, versao_id = _entregue(transacao, "aguardando_aprovacao")
    _pedido(transacao, rodada_id, vaga_id, versao_id, pedido)
    assert _estado(transacao, vaga_id) == "aguardando_aprovacao"
    assert como(transacao, None, "SELECT 1 FROM aprovacao WHERE vaga_id = %s", (vaga_id,))[0] == []
    assert como(
        transacao, None, "SELECT decisao FROM entrega_agente WHERE versao_id = %s", (versao_id,)
    )[0] == [(None,)]


def test_pedido_para_vaga_fora_da_rodada_e_recusado(transacao):
    rodada_id, vaga_id, versao_id = _entregue(transacao)
    outra_vaga = _vaga(transacao)
    outra_versao = _versao(transacao, outra_vaga)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        _pedido(transacao, rodada_id, outra_vaga, outra_versao)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        _pedido(transacao, _rodada(transacao), vaga_id, versao_id)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        _pedido(transacao, rodada_id, vaga_id, versao_id, agente=OUTRO_AGENTE)


def test_agente_nao_insere_pedido_ja_confirmado(transacao):
    rodada_id, vaga_id, versao_id = _entregue(transacao)
    with pytest.raises(RECUSAS):
        como(
            transacao,
            PAPEL,
            """
            INSERT INTO pedido_decisao (
                rodada_id, vaga_id, versao_id, agente, pedido, confirmado_em
            )
            VALUES (%s, %s, %s, %s, 'aprovar', now())
            """,
            (rodada_id, vaga_id, versao_id, AGENTE),
        )


def test_so_o_painel_confirma_o_pedido_e_uma_vez_so(transacao):
    rodada_id, vaga_id, versao_id = _entregue(transacao, "aguardando_aprovacao")
    pedido_id = _pedido(transacao, rodada_id, vaga_id, versao_id, "rejeitar")
    for papel in (PAPEL, "pleito_app", "pleito_chat", "pleito_leitura"):
        with pytest.raises(RECUSAS):
            _confirmar(transacao, pedido_id, papel)
    assert _confirmar(transacao, pedido_id) == 1
    assert _confirmar(transacao, pedido_id) == 0
    assert como(
        transacao,
        None,
        "SELECT decisao::text FROM entrega_agente WHERE versao_id = %s",
        (versao_id,),
    )[0] == [("rejeitar",)]
    assert _estado(transacao, vaga_id) == "aguardando_aprovacao"


def test_painel_nao_cria_nem_reescreve_pedido_e_entrega(transacao):
    rodada_id, vaga_id, versao_id = _entregue(transacao)
    with pytest.raises(RECUSAS):
        _pedido(transacao, rodada_id, vaga_id, versao_id, papel="pleito_painel")
    for comando in (
        "UPDATE pedido_decisao SET pedido = 'aprovar' WHERE false",
        "UPDATE pedido_decisao SET versao_id = 1 WHERE false",
        "UPDATE entrega_agente SET decisao = 'aprovar' WHERE false",
    ):
        with pytest.raises(RECUSAS):
            como(transacao, "pleito_painel", comando)


@pytest.mark.parametrize("tabela", ("rodada_agente", "entrega_agente", "pedido_decisao"))
def test_outros_papeis_so_leem_as_tabelas_do_agente(transacao, tabela):
    for papel in OUTROS_PAPEIS:
        assert tabela not in _colunas_com(transacao, papel, "INSERT")
        atualizaveis = _colunas_com(transacao, papel, "UPDATE").get(tabela, set())
        esperado = (papel, tabela) == ("pleito_painel", "pedido_decisao")
        assert atualizaveis == ({"confirmado_em"} if esperado else set())
    assert tabela in _colunas_com(transacao, "pleito_painel", "SELECT")
    assert tabela not in _colunas_com(transacao, "pleito_chat", "SELECT")
    protegida = como(
        transacao, None, "SELECT relrowsecurity FROM pg_class WHERE oid = %s::regclass", (tabela,)
    )[0]
    assert protegida == [(True,)]


def test_toda_escrita_do_agente_gera_auditoria(transacao):
    vaga_id = _vaga(transacao)
    versao_id = _versao(transacao, vaga_id)
    rodada_id = _rodada(transacao)
    entrega_id = _entrega(transacao, rodada_id, vaga_id, versao_id)
    pedido_id = _pedido(transacao, rodada_id, vaga_id, versao_id)
    ator = f"agente:{AGENTE}"
    assert _auditoria(transacao, "versao_curriculo", versao_id) == [(ator, "criar_versao")]
    assert _auditoria(transacao, "rodada_agente", rodada_id) == [(ator, "abrir_rodada")]
    assert _auditoria(transacao, "entrega_agente", entrega_id) == [(ator, "entregar_versao")]
    assert _auditoria(transacao, "pedido_decisao", pedido_id) == [(ator, "pedir_decisao")]
    _confirmar(transacao, pedido_id)
    assert _auditoria(transacao, "pedido_decisao", pedido_id) == [
        (ator, "pedir_decisao"),
        ("painel", "confirmar_pedido"),
    ]


@pytest.mark.parametrize("papel", ("pleito_painel", "pleito_app", "pleito_leitura"))
def test_historico_mostra_quem_fez_a_versao_e_quando_foi_entregue(transacao, papel):
    _, vaga_id, _ = _entregue(transacao)
    _versao(transacao, vaga_id, 2, papel="pleito_app", origem="refeita", agente=None)
    linhas = como(
        transacao,
        papel,
        """
        SELECT numero, origem::text, agente, entregue_em IS NOT NULL
        FROM historico_versao_curriculo WHERE vaga_id = %s ORDER BY numero
        """,
        (vaga_id,),
    )[0]
    assert linhas == [(1, "agente", AGENTE, True), (2, "refeita", None, False)]
