from __future__ import annotations

from datetime import timedelta

import psycopg
import pytest
from apoio_painel_telas import AGORA

from src.config import carregar
from src.painel import decisoes_banco
from src.painel.decisoes import DecisaoDeVagaRecusada
from src.painel.decisoes_banco import RepositorioBancoDecisoes

HASH = bytes(range(32))
VAGA = 7
VERSAO = 72


class Cursor:
    def __init__(self, conexao) -> None:
        self.conexao = conexao

    def __enter__(self):
        return self

    def __exit__(self, *erro):
        return False

    def execute(self, sql, parametros=()):
        self.conexao.comandos.append((" ".join(sql.split()), parametros))
        for trecho, erro in self.conexao.erros.items():
            if trecho in sql:
                raise erro

    def _resposta(self):
        sql = self.conexao.comandos[-1][0]
        if sql.startswith("SELECT v.estado::text, u.id, u.hash_pdf"):
            return self.conexao.situacoes.pop(0)
        if sql.startswith("INSERT INTO pleito.aprovacao"):
            return (99,)
        return None

    def fetchone(self):
        return self._resposta()

    def fetchall(self):
        return []


class Conexao:
    def __init__(self, situacoes=(), erros=None) -> None:
        self.situacoes = list(situacoes)
        self.erros = erros or {}
        self.comandos: list = []
        self.read_only = False
        self.fim = ""

    def __enter__(self):
        return self

    def __exit__(self, tipo, erro, rastro):
        self.fim = "rollback" if tipo else "commit"
        return False

    def cursor(self):
        return Cursor(self)


def ligar(monkeypatch, conexao: Conexao) -> list[str]:
    componentes: list[str] = []

    def conectar(componente):
        componentes.append(componente)
        return conexao

    monkeypatch.setattr(decisoes_banco, "conectar", conectar)
    return componentes


def aprovar(repositorio):
    return repositorio.aprovar(VAGA, VERSAO, HASH, AGORA + timedelta(hours=1), {"por": "F"})


def rejeitar(repositorio):
    return repositorio.rejeitar(VAGA, VERSAO, "motivo", {"por": "F"})


def escritas(conexao: Conexao) -> list[str]:
    return [sql.split(" (")[0] for sql, _ in conexao.comandos if not sql.startswith("SELECT")]


def antes_e_depois(depois: str, antes: str = "aguardando_aprovacao"):
    return [(antes, VERSAO, HASH), (depois, VERSAO, HASH)]


def test_aprovar_so_insere_em_aprovacao_e_auditoria_no_papel_do_painel(monkeypatch):
    conexao = Conexao(antes_e_depois("aprovada"))
    componentes = ligar(monkeypatch, conexao)

    aprovar(RepositorioBancoDecisoes())

    assert componentes == ["painel"]
    assert escritas(conexao) == ["INSERT INTO pleito.aprovacao", "INSERT INTO pleito.auditoria"]
    parametros = next(p for sql, p in conexao.comandos if "INSERT INTO pleito.aprovacao" in sql)
    assert parametros[:3] == (VAGA, VERSAO, HASH)
    assert conexao.fim == "commit"


def test_aprovar_e_recusado_e_desfeito_se_a_vaga_nao_mudar_de_estado(monkeypatch):
    conexao = Conexao(antes_e_depois("aguardando_aprovacao"))
    ligar(monkeypatch, conexao)

    with pytest.raises(DecisaoDeVagaRecusada) as recusa:
        aprovar(RepositorioBancoDecisoes())

    assert recusa.value.chave == "estado_nao_mudou"
    assert conexao.fim == "rollback"


@pytest.mark.parametrize("escrever", [aprovar, rejeitar])
@pytest.mark.parametrize(
    "situacao",
    [
        ("aguardando_aprovacao", VERSAO + 1, HASH),
        ("rejeitada_pelo_filipe", VERSAO, HASH),
        None,
    ],
)
def test_nada_e_inserido_se_a_vaga_ou_a_versao_mudaram(monkeypatch, escrever, situacao):
    conexao = Conexao([situacao])
    ligar(monkeypatch, conexao)

    with pytest.raises(DecisaoDeVagaRecusada):
        escrever(RepositorioBancoDecisoes())

    assert escritas(conexao) == []
    assert conexao.fim == "rollback"


def test_aprovar_recusa_hash_diferente_do_banco_na_hora_de_gravar(monkeypatch):
    conexao = Conexao([("aguardando_aprovacao", VERSAO, bytes(32))])
    ligar(monkeypatch, conexao)

    with pytest.raises(DecisaoDeVagaRecusada):
        aprovar(RepositorioBancoDecisoes())

    assert escritas(conexao) == []


@pytest.mark.parametrize("escrever", [aprovar, rejeitar])
def test_segundo_clique_ve_a_aprovacao_do_primeiro_dentro_da_trava(monkeypatch, escrever):
    conexao = ConexaoComLinhas(
        {
            "SQL_SITUACAO": [("aguardando_aprovacao", VERSAO, HASH)],
            "SQL_APROVACAO_VALIDA": [(AGORA,)],
        }
    )
    ligar(monkeypatch, conexao)

    with pytest.raises(DecisaoDeVagaRecusada) as recusa:
        escrever(RepositorioBancoDecisoes())

    assert recusa.value.chave == "ja_aprovada"
    assert escritas(conexao) == []
    assert conexao.comandos[0][0].startswith("SELECT pg_advisory_xact_lock")


def test_recusa_do_banco_vira_aviso_e_desfaz(monkeypatch):
    conexao = Conexao(
        antes_e_depois("aprovada"),
        erros={"INSERT INTO pleito.aprovacao": psycopg.errors.CheckViolation("x")},
    )
    ligar(monkeypatch, conexao)

    with pytest.raises(DecisaoDeVagaRecusada) as recusa:
        aprovar(RepositorioBancoDecisoes())

    assert recusa.value.chave == "estado_mudou"
    assert conexao.fim == "rollback"


def test_rejeitar_insere_em_rejeicao_vaga_e_confere_o_estado(monkeypatch):
    conexao = Conexao(antes_e_depois("rejeitada_pelo_filipe"))
    ligar(monkeypatch, conexao)

    rejeitar(RepositorioBancoDecisoes())

    assert escritas(conexao) == [
        "INSERT INTO pleito.rejeicao_vaga",
        "INSERT INTO pleito.auditoria",
    ]
    parametros = next(p for sql, p in conexao.comandos if "rejeicao_vaga" in sql)
    assert parametros == (VAGA, VERSAO, "motivo")
    assert conexao.fim == "commit"


def test_rejeitar_e_desfeito_se_a_vaga_nao_mudar_de_estado(monkeypatch):
    conexao = Conexao(antes_e_depois("aguardando_aprovacao"))
    ligar(monkeypatch, conexao)

    with pytest.raises(DecisaoDeVagaRecusada):
        rejeitar(RepositorioBancoDecisoes())

    assert conexao.fim == "rollback"


def test_pedido_de_refazer_so_vai_para_a_auditoria(monkeypatch):
    conexao = ConexaoComLinhas({"SQL_SITUACAO": [("aguardando_aprovacao", VERSAO, HASH)]})
    ligar(monkeypatch, conexao)

    RepositorioBancoDecisoes().registrar(
        VAGA, "pedir_refacao", {"versao_id": VERSAO, "motivo": "m"}
    )

    assert escritas(conexao) == ["INSERT INTO pleito.auditoria"]


def test_pedido_ja_gravado_nao_e_gravado_de_novo_dentro_da_trava(monkeypatch):
    conexao = ConexaoComLinhas(
        {
            "SQL_SITUACAO": [("aguardando_aprovacao", VERSAO, HASH)],
            "SQL_PEDIDO_REPETIDO": [(1,)],
        }
    )
    ligar(monkeypatch, conexao)

    gravou = RepositorioBancoDecisoes().registrar(
        VAGA, "pedir_refacao", {"versao_id": VERSAO, "motivo": "m"}
    )

    assert gravou is False
    assert escritas(conexao) == []
    assert conexao.comandos[0][0].startswith("SELECT pg_advisory_xact_lock")


def test_leitura_usa_conexao_somente_leitura_e_so_select(monkeypatch):
    conexao = Conexao()
    ligar(monkeypatch, conexao)
    repositorio = RepositorioBancoDecisoes()

    assert repositorio.listar() == []
    assert repositorio.vaga(VAGA) is None

    assert conexao.read_only
    assert escritas(conexao) == []


def test_sql_do_painel_nunca_atualiza_nem_apaga_e_sempre_nomeia_o_schema():
    comandos = [
        " ".join(valor.split())
        for nome, valor in vars(decisoes_banco).items()
        if nome.startswith("SQL_")
    ]

    assert comandos
    for sql in comandos:
        assert not sql.startswith(("UPDATE", "DELETE"))
        assert " UPDATE " not in sql
        assert "pleito." in sql or sql.startswith("SELECT pg_advisory_xact_lock")
        for tabela in ("vaga", "versao_curriculo", "aprovacao", "auditoria", "empresa", "fonte"):
            assert f"FROM {tabela} " not in sql
            assert f"JOIN {tabela} " not in sql
            assert f"INTO {tabela} " not in sql


class ConexaoComLinhas(Conexao):
    def __init__(self, linhas: dict[str, list[tuple]]) -> None:
        super().__init__()
        self.linhas = linhas

    def cursor(self):
        conexao = self

        class CursorComLinhas(Cursor):
            def fetchall(self):
                return list(conexao.linhas.get(self._chave(), []))

            def fetchone(self):
                achadas = conexao.linhas.get(self._chave(), [])
                return achadas[0] if achadas else None

            def _chave(self):
                sql = conexao.comandos[-1][0]
                return next(
                    (
                        nome
                        for nome, valor in vars(decisoes_banco).items()
                        if nome.startswith("SQL_") and " ".join(valor.split()) == sql
                    ),
                    "",
                )

        return CursorComLinhas(conexao)


@pytest.mark.parametrize(("resultado", "pontuada"), ((None, False), ({"alertas": []}, True)))
def test_fila_sabe_se_a_nota_e_final_pela_auditoria(monkeypatch, resultado, pontuada):
    linha = (7, "Vaga", None, "Ashby", 70, "aguardando_aprovacao", 1, "backend_arquitetura", "pt",
             None, False, False, {}, resultado)
    ligar(monkeypatch, ConexaoComLinhas({"SQL_FILA": [linha]}))

    assert RepositorioBancoDecisoes().listar()[0].pontuada is pontuada


def test_fila_e_vaga_deixam_de_fora_a_vaga_descartada():
    for sql in (decisoes_banco.SQL_FILA, decisoes_banco.SQL_VAGA):
        assert "v.motivo_descarte IS NULL" in sql


def test_linhas_do_banco_viram_fila_e_vaga_com_nota_agente_e_pedidos(monkeypatch):
    conexao = ConexaoComLinhas(
        {
            "SQL_FILA": [
                (7, "Vaga", "Empresa", "Ashby", 86, "aguardando_aprovacao", 2,
                 "backend_arquitetura", "pt", "agente-ficticio", False, True,
                 {"aprovado": False, "bloqueios": ["V10"]},
                 {"alertas": ["possivel_golpe"]})
            ],
            "SQL_VAGA": [
                (7, "Vaga", None, "Ashby", "https://exemplo.invalid", 86, "aguardando_aprovacao",
                 {"justificativa": "Cobre Python.", "alertas": ["exige_visto"]})
            ],
            "SQL_VERSOES": [
                (VERSAO, 2, "backend_arquitetura", "pt", "agente", "agente-ficticio",
                 memoryview(HASH), {"aprovado": True})
            ],
            "SQL_PEDIDOS": [
                ("adiar_vaga", {"versao_id": VERSAO}),
                ("pedir_refacao", {"versao_id": VERSAO, "motivo": "encurtar"}),
                ("adiar_vaga", None),
            ],
            "SQL_APROVACAO_VALIDA": [(AGORA,)],
        }
    )
    ligar(monkeypatch, conexao)
    repositorio = RepositorioBancoDecisoes()

    [na_fila] = repositorio.listar()
    vaga = repositorio.vaga(VAGA)

    assert (na_fila.nota, na_fila.agente, na_fila.adiada) == (86, "agente-ficticio", True)
    assert (vaga.justificativa, vaga.alertas) == ("Cobre Python.", ("exige_visto",))
    assert vaga.versoes[0].hash_pdf == HASH
    assert [(p.acao, p.motivo) for p in vaga.pedidos] == [
        ("adiar_vaga", ""),
        ("pedir_refacao", "encurtar"),
    ]
    assert vaga.aprovacao_valida
    assert vaga.aprovacao_expira_em == AGORA
    assert na_fila.alertas == ("possivel_golpe",)
    assert na_fila.validacao["bloqueios"] == ["V10"]


PEDIDO = {"versao_id": VERSAO, "motivo": "m"}
ABERTA = [("aguardando_aprovacao", VERSAO, HASH)]


@pytest.mark.parametrize(
    "linhas, chave",
    [
        ({"SQL_SITUACAO": [("aguardando_aprovacao", VERSAO + 1, HASH)]}, "versao_mudou"),
        ({"SQL_SITUACAO": [("rejeitada_pelo_filipe", VERSAO, HASH)]}, "fora_da_fila"),
        ({"SQL_SITUACAO": [("aprovada", VERSAO, HASH)]}, "fora_da_fila"),
        ({"SQL_SITUACAO": ABERTA, "SQL_APROVACAO_VALIDA": [(AGORA,)]}, "ja_aprovada"),
        ({"SQL_SITUACAO": ABERTA, "SQL_CONTAR_PEDIDOS": [(3,)]}, "refacoes_esgotadas"),
    ],
)
def test_pedido_reconfere_tudo_dentro_da_trava(monkeypatch, linhas, chave):
    conexao = ConexaoComLinhas(linhas)
    ligar(monkeypatch, conexao)

    with pytest.raises(DecisaoDeVagaRecusada) as recusa:
        RepositorioBancoDecisoes().registrar(VAGA, "pedir_refacao", PEDIDO, maximo=3)

    assert recusa.value.chave == chave
    assert escritas(conexao) == []
    assert conexao.comandos[0][0].startswith("SELECT pg_advisory_xact_lock")


def test_pedido_abaixo_do_limite_e_gravado(monkeypatch):
    conexao = ConexaoComLinhas({"SQL_SITUACAO": ABERTA, "SQL_CONTAR_PEDIDOS": [(2,)]})
    ligar(monkeypatch, conexao)

    assert RepositorioBancoDecisoes().registrar(VAGA, "pedir_refacao", PEDIDO, maximo=3)
    assert escritas(conexao) == ["INSERT INTO pleito.auditoria"]


@pytest.mark.parametrize(
    "erro", [psycopg.errors.UndefinedTable, psycopg.errors.InsufficientPrivilege]
)
def test_rejeicao_sem_migration_manda_rodar_make_migrar(monkeypatch, erro):
    conexao = Conexao(
        antes_e_depois("rejeitada_pelo_filipe"),
        erros={"INSERT INTO pleito.rejeicao_vaga": erro("x")},
    )
    ligar(monkeypatch, conexao)

    with pytest.raises(DecisaoDeVagaRecusada) as recusa:
        rejeitar(RepositorioBancoDecisoes())

    assert recusa.value.chave == "banco_sem_migracao"
    assert conexao.fim == "rollback"
    mensagem = carregar("painel")["textos"]["aprovacao"]["erros"]["banco_sem_migracao"]
    assert "make migrar" in mensagem and "banco-status" not in mensagem
    assert carregar("painel")["aprovacao"]["status"]["banco_sem_migracao"] == 409


def test_vaga_aprovada_com_aprovacao_vencida_pode_ser_rejeitada_no_banco(monkeypatch):
    conexao = Conexao(antes_e_depois("rejeitada_pelo_filipe", antes="aprovada"))
    ligar(monkeypatch, conexao)

    rejeitar(RepositorioBancoDecisoes())

    assert escritas(conexao)[0] == "INSERT INTO pleito.rejeicao_vaga"
    assert conexao.fim == "commit"
