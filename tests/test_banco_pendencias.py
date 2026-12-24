from __future__ import annotations

import hashlib
import html
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from src.config import carregar
from src.painel import decisoes_banco
from src.painel.app import _fontes_de_decisao, criar_app
from src.painel.decisoes import AprovacaoFeita
from src.painel.decisoes_banco import RepositorioBancoDecisoes
from src.painel.ficticio import ConteudoFicticio
from src.painel.repositorio import RepositorioFicticio
from src.pendencias import aprovacao
from src.pendencias.leitura import MateriaisBanco, RegistroRecusado
from src.pendencias.regra import criar_pendencias_gupy

TEXTOS = carregar("pendencias")["textos"]
AGORA = datetime.now(ZoneInfo(carregar("painel")["fuso"]))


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
            (vaga_id, familia, idioma, numero, caminho_tex, caminho_pdf, hash_pdf, paginas,
             validacao)
        VALUES (%s, 'backend_arquitetura', 'pt', %s, 'cv.tex', 'cv.pdf', %s, 1,
                '{"aprovado": true, "bloqueios": []}'::jsonb)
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


class _PdfDaVaga:
    def __init__(self) -> None:
        self.conteudo = b""

    def curriculos(self) -> list:
        return []

    def pdf(self, tipo: str, ident: str) -> bytes:
        return self.conteudo


@pytest.fixture
def caminho(transacao, monkeypatch):
    componentes: list[str] = []

    @contextmanager
    def conectar(componente):
        with transacao.transaction():
            _papel(transacao, f"pleito_{componente}")
            componentes.append(componente)
            yield _Emprestada(transacao)
            _papel(transacao, None)

    monkeypatch.setattr(decisoes_banco, "conectar", conectar)
    monkeypatch.setattr(aprovacao, "conectar", conectar)
    pdf = _PdfDaVaga()
    materiais = MateriaisBanco(conectar)
    cliente = TestClient(
        criar_app(
            repositorio=RepositorioFicticio.de_dados({}, AGORA),
            curriculos=pdf,
            conteudo=ConteudoFicticio.de_dados({}),
            pendencias=materiais,
        ),
        base_url=f"http://127.0.0.1:{carregar('painel')['porta']}",
    )
    return cliente, materiais, pdf, componentes


def _aprovada_pelo_painel(conexao, pdf: _PdfDaVaga) -> tuple[int, int, int]:
    vaga_id = _vaga(conexao, "gupy", "triada")
    pdf.conteudo = f"%PDF-1.4 ficticio {vaga_id}".encode()
    marca = hashlib.sha256(pdf.conteudo).digest()
    _papel(conexao, "pleito_app")
    versao_id = _um(
        conexao,
        """
        INSERT INTO pleito.versao_curriculo
            (vaga_id, familia, idioma, numero, caminho_tex, caminho_pdf, hash_pdf, paginas,
             validacao)
        VALUES (%s, 'backend_arquitetura', 'pt', 1, 'cv.tex', 'cv.pdf', %s, 1,
                '{"aprovado": true, "bloqueios": []}'::jsonb)
        RETURNING id
        """,
        (vaga_id, marca),
    )
    _papel(conexao, None)
    assert _estado(conexao, vaga_id) == "aguardando_aprovacao"
    expira_em = AGORA + timedelta(days=1)
    aprovacao_id = RepositorioBancoDecisoes().aprovar(
        vaga_id, versao_id, marca, expira_em, {"por": "teste"}
    )
    feita = AprovacaoFeita(vaga_id, versao_id, aprovacao_id, marca.hex(), expira_em)
    _fontes_de_decisao(False, lambda: AGORA).depois_de_aprovar(feita)
    pendencia_id = _um(
        conexao, "SELECT id FROM pleito.pendencia WHERE vaga_id = %s", (vaga_id,)
    )
    return vaga_id, aprovacao_id, pendencia_id


def _enviar_aplicada(cliente: TestClient, pendencia_id: int, aprovacao_id: int):
    cabecalho = carregar("painel")["csrf_cabecalho"]
    pagina = cliente.get(f"/pendencias/{pendencia_id}").text
    token = re.search(rf'"{cabecalho}": "([^"]+)"', pagina).group(1)
    return cliente.post(
        f"/pendencias/{pendencia_id}/aplicada",
        headers={cabecalho: token},
        data={"aprovacao_id": str(aprovacao_id)},
    )


def test_da_aprovacao_ao_registro_de_aplicada_com_os_papeis_certos(transacao, caminho):
    cliente, materiais, pdf, componentes = caminho
    vaga_id, aprovacao_id, pendencia_id = _aprovada_pelo_painel(transacao, pdf)

    material = materiais.material(pendencia_id)
    primeira = _enviar_aplicada(cliente, pendencia_id, aprovacao_id)

    assert (material.aprovacao_id, material.estado_vaga) == (aprovacao_id, "aprovada")
    assert primeira.status_code == 200
    assert TEXTOS["acoes"]["aplicada"] in html.unescape(primeira.text)
    assert _estado(transacao, vaga_id) == "aplicada_aguardando_confirmacao"
    assert _candidaturas(transacao, vaga_id) == 1
    assert set(componentes) == {"painel"}
    with pytest.raises(RegistroRecusado) as recusa:
        materiais.marcar_aplicada(pendencia_id, aprovacao_id)
    assert recusa.value.chave == "ja_resolvida"
    segunda = cliente.post(
        f"/pendencias/{pendencia_id}/aplicada",
        headers={carregar("painel")["csrf_cabecalho"]: _token(cliente)},
        data={"aprovacao_id": str(aprovacao_id)},
    )
    assert segunda.status_code == 409
    assert TEXTOS["acoes"]["ja_resolvida"] in html.unescape(segunda.text)
    assert _candidaturas(transacao, vaga_id) == 1


def _token(cliente: TestClient) -> str:
    cabecalho = carregar("painel")["csrf_cabecalho"]
    return re.search(rf'"{cabecalho}": "([^"]+)"', cliente.get("/projetos").text).group(1)


def test_aprovacao_vencida_entre_abrir_e_clicar_e_recusada_com_explicacao(transacao, caminho):
    cliente, materiais, pdf, _ = caminho
    vaga_id, aprovacao_id, pendencia_id = _aprovada_pelo_painel(transacao, pdf)
    pagina = cliente.get(f"/pendencias/{pendencia_id}").text
    assert f"/pendencias/{pendencia_id}/aplicada" in pagina
    token = _token(cliente)
    _vencida(transacao, vaga_id, aprovacao_id, 0, b"")

    resposta = cliente.post(
        f"/pendencias/{pendencia_id}/aplicada",
        headers={carregar("painel")["csrf_cabecalho"]: token},
        data={"aprovacao_id": str(aprovacao_id)},
    )

    assert resposta.status_code == 409
    assert TEXTOS["sem_aprovacao"] in html.unescape(resposta.text)
    with pytest.raises(RegistroRecusado) as recusa:
        materiais.marcar_aplicada(pendencia_id, aprovacao_id)
    assert recusa.value.chave == "recusada"
    assert _candidaturas(transacao, vaga_id) == 0
    assert _estado(transacao, vaga_id) == "aprovada"


def test_descartar_no_banco_resolve_e_audita_sem_mexer_na_aprovacao(transacao, caminho):
    _, materiais, pdf, componentes = caminho
    vaga_id, aprovacao_id, pendencia_id = _aprovada_pelo_painel(transacao, pdf)

    materiais.descartar(pendencia_id, "ja apliquei por fora")

    assert componentes[-1] == "painel"
    assert _um(
        transacao,
        "SELECT resolvida_em IS NOT NULL FROM pleito.pendencia WHERE id = %s",
        (pendencia_id,),
    )
    assert _um(
        transacao,
        "SELECT depois ->> 'motivo' FROM pleito.auditoria "
        "WHERE acao = 'descartar_pendencia' AND entidade_id = %s",
        (str(pendencia_id),),
    ) == "ja apliquei por fora"
    assert _um(
        transacao,
        "SELECT consumida_em IS NULL AND invalidada_em IS NULL "
        "FROM pleito.aprovacao WHERE id = %s",
        (aprovacao_id,),
    )
    assert _estado(transacao, vaga_id) == "aprovada"
    assert _candidaturas(transacao, vaga_id) == 0
    with pytest.raises(RegistroRecusado) as recusa:
        materiais.descartar(pendencia_id, "de novo")
    assert recusa.value.chave == "ja_resolvida"
