from __future__ import annotations

import shutil

import pytest
from apoio_gerador import PASTA_FIXTURES
from apoio_laco import (
    BLOCOS,
    INVENTARIO,
    com_numero_inventado,
    compilador_falso,
    roteador_em_sequencia,
    vaga,
    validos,
)
from apoio_servico import BancoFalso, outra_proposta

from src.conteudo.arquivo import destino_conteudo, gravar
from src.conteudo.configuracao import configuracao_conteudo
from src.db.flags import SistemaDesativado
from src.db.pedidos_refacao import (
    ACAO_ATENDIDA,
    ACAO_RECUSADA,
    PedidoPendente,
    SituacaoDaVaga,
)
from src.gerador import laco
from src.gerador.__main__ import executar, pasta_da_vaga
from src.gerador.configuracao import configuracao_gerador
from src.gerador.pendencia import VagaInexistente
from src.gerador.refazer_pedidos import gerar_pelo_laco, refazer_pedidos
from src.llm.roteador import Roteador

VAGA = 7
PRIMEIRA_VERSAO = 100
MOTIVO = "Mais foco no projeto de dados"


def pedido(identificador: int = 1, versao_id: int = PRIMEIRA_VERSAO, motivo: str = MOTIVO):
    return PedidoPendente(identificador, VAGA, versao_id, motivo)


def situacao(**mudancas) -> SituacaoDaVaga:
    base = {
        "estado": "aguardando_aprovacao",
        "descartada": False,
        "aprovada": False,
        "ultima_versao_id": PRIMEIRA_VERSAO,
        "familia": "backend_arquitetura",
        "idioma": "pt",
    }
    return SituacaoDaVaga(**(base | mudancas))


class FilaFalsa:
    def __init__(self, *pedidos, da_vaga=None, ocupados=()) -> None:
        self.abertos = list(pedidos)
        self.da_vaga = situacao() if da_vaga is None else da_vaga
        self.ocupados = set(ocupados)
        self.encerrados: list[tuple] = []
        self.liberados: list[int] = []

    def pendentes(self):
        return list(self.abertos)

    def reservar(self, um) -> bool:
        return um.id not in self.ocupados

    def liberar(self, um) -> None:
        self.liberados.append(um.id)

    def situacao(self, um):
        return self.da_vaga or None

    def encerrar(self, um, acao, detalhe) -> None:
        self.abertos.remove(um)
        self.encerrados.append((um.id, acao, detalhe))


@pytest.fixture
def cena(tmp_path, monkeypatch):
    conteudo = configuracao_conteudo()
    gravar(BLOCOS, INVENTARIO, tmp_path, conteudo)
    shutil.copyfile(
        PASTA_FIXTURES / "travado_ficticio.yaml",
        destino_conteudo(tmp_path, conteudo) / configuracao_gerador().travado.arquivo,
    )
    monkeypatch.setitem(laco.executar_laco.__kwdefaults__, "compilador", compilador_falso())
    monkeypatch.setitem(laco.refazer.__kwdefaults__, "compilador", compilador_falso())
    banco = BancoFalso()
    primeiro, _ = roteador_em_sequencia([validos()])
    codigo = executar(
        ["--vaga", str(VAGA), "--familia", "backend_arquitetura", "--idioma", "pt"],
        tmp_path,
        lambda _: vaga(),
        lambda: primeiro,
        lambda *_: None,
        banco.abrir,
    )
    assert codigo == 0
    return tmp_path, banco


class Rodada:
    def __init__(self, cena, fila, respostas=None, roteador=None, carregar=None, ativo=None):
        dados, self.banco = cena
        self.fila = fila
        self.pendencias: list = []
        self.avisos: list[str] = []
        if roteador is None:
            roteador, self.rastro = roteador_em_sequencia(respostas or [outra_proposta()])
        gerar = gerar_pelo_laco(
            dados,
            carregar or (lambda _: vaga()),
            lambda: roteador,
            lambda *d: self.pendencias.append(d),
            self.banco.abrir,
        )
        self.codigo = refazer_pedidos(
            fila, gerar, ativo or (lambda: None), self.avisos.append
        )


def _historico(cena) -> dict:
    config = configuracao_gerador()
    return laco.ler_historico(pasta_da_vaga(cena[0], VAGA, config), config)


def test_pedido_vira_versao_nova_refeita_com_o_motivo_e_fica_atendido(cena):
    fila = FilaFalsa(pedido())

    rodada = Rodada(cena, fila)

    assert rodada.codigo == 0
    assert [versao["origem"] for versao in rodada.banco.versoes] == ["gerada", "refeita"]
    assert MOTIVO in rodada.rastro.pedidos[-1]["input"]
    assert fila.encerrados == [(1, ACAO_ATENDIDA, {"versao_id": 101, "numero": 2})]
    assert fila.liberados == [1]


def test_rodar_duas_vezes_nao_repete_o_pedido(cena):
    fila = FilaFalsa(pedido())
    Rodada(cena, fila)

    segunda = Rodada(cena, fila)

    assert segunda.rastro.pedidos == []
    assert len(segunda.banco.versoes) == 2
    assert len(_historico(cena)["refacoes"]) == 1


def test_pedido_que_outra_execucao_esta_atendendo_e_pulado(cena):
    fila = FilaFalsa(pedido(), ocupados={1})

    rodada = Rodada(cena, fila)

    assert rodada.rastro.pedidos == []
    assert fila.encerrados == [] and fila.liberados == []


@pytest.mark.parametrize(
    ("da_vaga", "trecho"),
    (
        (False, "nao existe"),
        (situacao(descartada=True), "descartada"),
        (situacao(estado="aprovada", aprovada=True), "nao aguarda"),
        (situacao(estado="aprovada"), "nao aguarda"),
        (situacao(estado="rejeitada_pelo_filipe"), "nao aguarda"),
        (situacao(aprovada=True), "nao aguarda"),
        (situacao(ultima_versao_id=999), "versao mais nova"),
    ),
)
def test_pedido_que_perdeu_o_sentido_e_recusado_sem_chamar_o_modelo(cena, da_vaga, trecho):
    fila = FilaFalsa(pedido(), da_vaga=da_vaga)

    rodada = Rodada(cena, fila)

    assert rodada.rastro.pedidos == []
    (_, acao, detalhe), = fila.encerrados
    assert acao == ACAO_RECUSADA
    assert trecho in detalhe["motivo"]
    assert _historico(cena)["refacoes"] == []


def test_limite_de_refacoes_recusa_o_pedido_sem_chamar(cena):
    config = configuracao_gerador()
    pasta = pasta_da_vaga(cena[0], VAGA, config)
    historico = laco.ler_historico(pasta, config)
    historico["refacoes"] = [{"motivo": "x", "pedida_em": "2026-12-01"}] * config.laco.refacoes_max
    laco.gravar_historico(pasta, historico, config)
    fila = FilaFalsa(pedido())

    rodada = Rodada(cena, fila)

    assert rodada.rastro.pedidos == []
    (_, acao, detalhe), = fila.encerrados
    assert acao == ACAO_RECUSADA
    assert str(config.laco.refacoes_max) in detalhe["motivo"]


def test_modelo_desligado_avisa_e_deixa_o_pedido_na_fila(cena):
    chamadas: list = []
    desligado = Roteador(
        configuracao={"tiers": {configuracao_gerador().ia.tier: {"habilitado": False}}},
        transporte=chamadas.append,
        reservar=lambda **_: 1,
        finalizar=lambda *_: None,
        falhar=lambda *_: None,
        verificar_ativo=lambda: None,
    )
    fila = FilaFalsa(pedido())

    rodada = Rodada(cena, fila, roteador=desligado)

    assert rodada.codigo == 0
    assert chamadas == []
    assert fila.encerrados == [] and fila.liberados == [1]
    assert any("continua na fila" in aviso for aviso in rodada.avisos)
    assert _historico(cena)["refacoes"] == []


def test_sistema_desligado_nao_toca_em_pedido_nenhum(cena):
    def desativado():
        raise SistemaDesativado("desligado")

    fila = FilaFalsa(pedido())

    rodada = Rodada(cena, fila, ativo=desativado)

    assert rodada.codigo == 0
    assert rodada.rastro.pedidos == []
    assert fila.encerrados == [] and fila.liberados == []
    assert any("desativado" in aviso for aviso in rodada.avisos)


def test_tentativas_todas_reprovadas_recusam_o_pedido_e_abrem_pendencia(cena):
    fila = FilaFalsa(pedido())

    rodada = Rodada(cena, fila, respostas=[com_numero_inventado()])

    (_, acao, detalhe), = fila.encerrados
    assert acao == ACAO_RECUSADA
    assert "validador" in detalhe["motivo"]
    assert len(rodada.pendencias) == 1
    assert len(rodada.banco.versoes) == 1


def test_proposta_igual_a_atual_nao_conta_como_atendida(cena):
    fila = FilaFalsa(pedido())

    Rodada(cena, fila, respostas=[validos()])

    (_, acao, detalhe), = fila.encerrados
    assert acao == ACAO_RECUSADA
    assert "igual" in detalhe["motivo"]


def test_vaga_sem_cadastro_recusa_o_pedido(cena):
    def sem_vaga(_):
        raise VagaInexistente("vaga 7 nao existe")

    fila = FilaFalsa(pedido())

    Rodada(cena, fila, carregar=sem_vaga)

    (_, acao, detalhe), = fila.encerrados
    assert (acao, detalhe["motivo"]) == (ACAO_RECUSADA, "vaga 7 nao existe")


def test_falha_inesperada_deixa_o_pedido_na_fila_e_segue_para_o_proximo(cena):
    respostas = iter([RuntimeError("disco cheio com dado sensivel"), vaga()])

    def carregar(_):
        resposta = next(respostas)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    fila = FilaFalsa(pedido(1), pedido(2, motivo="outro"))

    rodada = Rodada(cena, fila, carregar=carregar)

    assert rodada.codigo == 1
    assert [um.id for um in fila.abertos] == [1]
    assert fila.liberados == [1, 2]
    assert not any("dado sensivel" in aviso for aviso in rodada.avisos)


def test_fila_vazia_diz_que_nao_ha_pedido(cena):
    rodada = Rodada(cena, FilaFalsa())

    assert rodada.codigo == 0
    assert any("nenhum pedido" in aviso for aviso in rodada.avisos)


def test_o_comando_nao_entra_na_rotina_diaria():
    from pathlib import Path

    makefile = Path("Makefile").read_text(encoding="utf-8")
    assert "\nrefazer-pedidos:\n" in makefile
    caminhos = [*Path("src/agendamento").rglob("*.py"), *Path("config").glob("agend*")]
    caminhos.append(Path("src/triagem/rotina.py"))
    agendados = [caminho.read_text(encoding="utf-8") for caminho in caminhos]
    assert not any("refazer_pedidos" in t or "refazer-pedidos" in t for t in agendados)
