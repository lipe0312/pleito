from __future__ import annotations

import hashlib
import uuid
from contextlib import contextmanager

import pytest

from src.pendencias.leitura import MateriaisBanco
from src.pendencias.regra import criar_pendencias_gupy


@pytest.fixture
def transacao(banco):
    with banco.cursor() as cursor:
        cursor.execute("SET search_path TO pleito, public")
    yield banco
    banco.rollback()


def _um(conexao, sql: str, parametros: tuple = ()):
    with conexao.cursor() as cursor:
        cursor.execute(sql, parametros)
        linha = cursor.fetchone()
    return linha[0] if linha else None


def _papel(conexao, papel: str | None) -> None:
    with conexao.cursor() as cursor:
        cursor.execute(f"SET LOCAL ROLE {papel}" if papel else "RESET ROLE")


def _vaga(conexao, fonte: str, estado: str) -> int:
    ident = uuid.uuid4().hex
    return _um(
        conexao,
        """
        INSERT INTO pleito.vaga (fonte_id, id_externo, url, titulo, hash_conteudo, estado)
        VALUES ((SELECT id FROM pleito.fonte WHERE slug = %s), %s,
                'https://boards.exemplo.invalid/vaga', 'Vaga ficticia', %s, %s::pleito.estado_vaga)
        RETURNING id
        """,
        (fonte, f"teste-pend-{ident}", hashlib.sha256(ident.encode()).digest(), estado),
    )


def _versao(conexao, vaga_id: int, numero: int = 1) -> tuple[int, bytes]:
    marca = hashlib.sha256(f"{vaga_id}-{numero}".encode()).digest()
    versao_id = _um(
        conexao,
        """
        INSERT INTO pleito.versao_curriculo
            (vaga_id, familia, idioma, numero, caminho_tex, caminho_pdf, hash_pdf, paginas)
        VALUES (%s, 'backend_arquitetura', 'pt', %s, 'cv.tex', 'cv.pdf', %s, 1)
        RETURNING id
        """,
        (vaga_id, numero, marca),
    )
    return versao_id, marca


def _aprovar(conexao, vaga_id: int, versao: tuple[int, bytes]) -> int:
    return _um(
        conexao,
        """
        INSERT INTO pleito.aprovacao (vaga_id, versao_id, hash_aprovado, expira_em)
        VALUES (%s, %s, %s, now() + interval '1 day') RETURNING id
        """,
        (vaga_id, versao[0], versao[1]),
    )


def _executar(conexao, sql: str, parametros: tuple) -> None:
    with conexao.cursor() as cursor:
        cursor.execute(sql, parametros)


def _mudar_estado(conexao, vaga_id: int, estado: str) -> None:
    _executar(
        conexao,
        "UPDATE pleito.vaga SET estado = %s::pleito.estado_vaga WHERE id = %s",
        (estado, vaga_id),
    )


def _estado(conexao, vaga_id: int) -> str:
    return _um(conexao, "SELECT estado::text FROM pleito.vaga WHERE id = %s", (vaga_id,))


def _aprovada(conexao, fonte: str = "gupy") -> tuple[int, int, int, bytes]:
    vaga_id = _vaga(conexao, fonte, "aguardando_aprovacao")
    versao = _versao(conexao, vaga_id)
    aprovacao_id = _aprovar(conexao, vaga_id, versao)
    _mudar_estado(conexao, vaga_id, "aprovada")
    return vaga_id, aprovacao_id, versao[0], versao[1]


def _criar(conexao, vaga_id: int) -> list[int]:
    _papel(conexao, "pleito_app")
    criadas = criar_pendencias_gupy(conexao, vaga_id)
    _papel(conexao, None)
    return criadas


def _pendencias(conexao, vaga_id: int) -> int:
    return _um(conexao, "SELECT count(*) FROM pleito.pendencia WHERE vaga_id = %s", (vaga_id,))


def _candidaturas(conexao, vaga_id: int) -> int:
    return _um(conexao, "SELECT count(*) FROM pleito.candidatura WHERE vaga_id = %s", (vaga_id,))


def test_vaga_gupy_aprovada_gera_uma_unica_pendencia(transacao):
    vaga_id = _aprovada(transacao)[0]

    primeira = _criar(transacao, vaga_id)
    segunda = _criar(transacao, vaga_id)

    assert len(primeira) == 1
    assert segunda == []
    assert _pendencias(transacao, vaga_id) == 1
    assert _candidaturas(transacao, vaga_id) == 0
    assert _estado(transacao, vaga_id) == "aprovada"
    auditadas = _um(
        transacao,
        "SELECT count(*) FROM pleito.auditoria WHERE entidade = 'pendencia' AND entidade_id = %s",
        (str(primeira[0]),),
    )
    assert auditadas == 1


def test_pendencia_descartada_nao_volta_para_a_mesma_aprovacao(transacao):
    vaga_id = _aprovada(transacao)[0]
    pendencia_id = _criar(transacao, vaga_id)[0]
    _executar(
        transacao,
        "UPDATE pleito.pendencia SET resolvida_em = now() WHERE id = %s",
        (pendencia_id,),
    )

    assert _criar(transacao, vaga_id) == []


def _sem_aprovacao(conexao, vaga_id: int, aprovacao_id: int, versao_id: int, marca: bytes):
    _executar(conexao, "DELETE FROM pleito.aprovacao WHERE id = %s", (aprovacao_id,))


def _vencida(conexao, vaga_id: int, aprovacao_id: int, versao_id: int, marca: bytes):
    _executar(
        conexao,
        "UPDATE pleito.aprovacao SET expira_em = now() - interval '1 hour' WHERE id = %s",
        (aprovacao_id,),
    )


def _consumida(conexao, vaga_id: int, aprovacao_id: int, versao_id: int, marca: bytes):
    _executar(
        conexao,
        "UPDATE pleito.aprovacao SET consumida_em = now() WHERE id = %s",
        (aprovacao_id,),
    )


def _invalidada(conexao, vaga_id: int, aprovacao_id: int, versao_id: int, marca: bytes):
    _executar(
        conexao,
        "UPDATE pleito.aprovacao SET invalidada_em = now() WHERE id = %s",
        (aprovacao_id,),
    )


def _versao_superada(conexao, vaga_id: int, aprovacao_id: int, versao_id: int, marca: bytes):
    nova = _versao(conexao, vaga_id, 2)
    segunda = _aprovar(conexao, vaga_id, nova)
    _mudar_estado(conexao, vaga_id, "aprovada")
    _executar(conexao, "DELETE FROM pleito.aprovacao WHERE id = %s", (segunda,))
    _executar(
        conexao,
        "UPDATE pleito.aprovacao SET invalidada_em = NULL, invalidada_por_versao_id = NULL "
        "WHERE id = %s",
        (aprovacao_id,),
    )


def _com_candidatura(conexao, vaga_id: int, aprovacao_id: int, versao_id: int, marca: bytes):
    _executar(
        conexao,
        "INSERT INTO pleito.candidatura (vaga_id, versao_id, aprovacao_id, plataforma, manual) "
        "VALUES (%s, %s, %s, 'gupy', true)",
        (vaga_id, versao_id, aprovacao_id),
    )


@pytest.mark.parametrize(
    "estragar",
    [_sem_aprovacao, _vencida, _consumida, _invalidada, _versao_superada, _com_candidatura],
)
def test_vaga_aprovada_sem_aprovacao_valida_nao_gera_pendencia(transacao, estragar):
    vaga_id, aprovacao_id, versao_id, marca = _aprovada(transacao)
    estragar(transacao, vaga_id, aprovacao_id, versao_id, marca)

    assert _estado(transacao, vaga_id) == "aprovada"
    assert _criar(transacao, vaga_id) == []


def test_vaga_aprovada_de_outra_fonte_nao_gera_pendencia(transacao):
    vaga_id = _aprovada(transacao, "greenhouse")[0]

    assert _estado(transacao, vaga_id) == "aprovada"
    assert _criar(transacao, vaga_id) == []


def test_vaga_fora_de_aprovada_nao_gera_pendencia(transacao):
    vaga_id = _aprovada(transacao)[0]
    _mudar_estado(transacao, vaga_id, "aguardando_aprovacao")

    assert _criar(transacao, vaga_id) == []


class _Emprestada:
    def __init__(self, conexao) -> None:
        self._conexao = conexao
        self.read_only = False

    def cursor(self):
        return self._conexao.cursor()


def test_painel_le_o_material_com_so_respostas_aprovadas(transacao):
    vaga_id, aprovacao_id, _, marca = _aprovada(transacao)
    pendencia_id = _criar(transacao, vaga_id)[0]
    sufixo = uuid.uuid4().hex
    with transacao.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO pleito.resposta_banco (pergunta, resposta, idioma, familia, aprovada_em)
            VALUES (%s, 'aprovada', 'pt', NULL, now()), (%s, 'rascunho', 'pt', NULL, NULL),
                   (%s, 'outro idioma', 'en', NULL, now()),
                   (%s, 'outra familia', 'pt', 'dados_ml_ia', now())
            """,
            tuple(f"{sufixo} {n}" for n in range(4)),
        )
    _papel(transacao, "pleito_painel")

    @contextmanager
    def conectar(componente):
        assert componente == "painel"
        yield _Emprestada(transacao)

    material = MateriaisBanco(conectar, limite=10_000).material(pendencia_id)

    assert material.vaga_id == vaga_id
    assert material.hash_aprovado == marca
    assert material.aprovacao_id == aprovacao_id
    assert (material.estado_vaga, material.tem_candidatura) == ("aprovada", False)
    assert [r.resposta for r in material.respostas if r.pergunta.startswith(sufixo)] == ["aprovada"]
