from __future__ import annotations

import plistlib
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx
from apoio_geracao import modelos_com_tier
from apoio_rotina import (
    AGORA,
    ATAQUE,
    JOBICY,
    LINK_GREENHOUSE,
    LINK_REMOTIVE,
    REMOTIVE,
    URL_GREENHOUSE,
    URL_JOBICY,
    URL_REMOTIVE,
    RoteadorIntocavel,
    aplicar,
    configuracao,
    greenhouse_com,
    robots,
)
from apoio_triagem import RepositorioMemoria, inventario, texto_resposta

from src.agendamento.configuracao import agendamento_do_config
from src.agendamento.executor import executar, ler_registro
from src.agendamento.plist import gerar_plist
from src.coletor import base
from src.coletor.alertas_coleta import DestinoNoBanco
from src.coletor.conformidade import exigir_termos_permitidos
from src.coletor.contratos import ResultadoColeta
from src.coletor.repositorio import ResumoGravacao, deduplicar_lote
from src.config import carregar as carregar_real
from src.llm.roteador import RespostaTransporte, Roteador
from src.triagem.contratos import VagaTriagem
from src.triagem.rotina import formatar, na_transacao, rodar, saida_da_rodada
from tests.apoio_ats import sem_espera


@pytest.fixture(autouse=True)
def sem_rede_lenta(monkeypatch):
    sem_espera(monkeypatch)


class Memoria(RepositorioMemoria):
    def __init__(self) -> None:
        super().__init__([])
        self.gravadas: list = []

    def gravar(self, vagas):
        conhecidas = {(v.fonte, v.id_externo) for v in self.gravadas}
        novas = [v for v in deduplicar_lote(vagas) if (v.fonte, v.id_externo) not in conhecidas]
        for bruta in novas:
            self.gravadas.append(bruta)
            vaga = VagaTriagem(
                id=len(self.gravadas),
                fonte=bruta.fonte,
                empresa=bruta.empresa,
                titulo=bruta.titulo,
                url=bruta.url,
                descricao=bruta.descricao,
                local=bruta.local,
                pais=bruta.pais,
                senioridade=bruta.senioridade,
                modelo=bruta.modelo,
                publicada_em=bruta.publicada_em,
            )
            self.pendentes_lista.append(vaga)
            self.vagas[vaga.id] = vaga
        return ResumoGravacao(len(vagas), len(novas), len(vagas) - len(novas))


def rodada_de(memoria, tmp_path: Path, roteador=None, agora=AGORA, ler=inventario, **extras):
    return rodar(
        **extras,
        destino=memoria,
        criar_repositorio=lambda: memoria,
        ler_inventario_atual=ler,
        roteador=roteador or RoteadorIntocavel(habilitado=False),
        dados=tmp_path,
        cliente=httpx.Client(),
        agora=agora,
    )


def por_fonte(rodada_feita) -> dict:
    return {coleta.fonte: coleta for coleta in rodada_feita.coletas}


def duas_fontes(mock, remotive_status: int = 200) -> None:
    robots(mock, "boards-api.greenhouse.io", "remotive.com")
    mock.get(URL_GREENHOUSE.format(board="acme")).respond(200, json=greenhouse_com())
    mock.get(URL_REMOTIVE).respond(remotive_status, json=REMOTIVE)


def test_fonte_com_erro_500_nao_derruba_a_boa_e_aparece_no_relatorio(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["remotive", "greenhouse"]))
    memoria = Memoria()
    with respx.mock() as mock:
        duas_fontes(mock, remotive_status=500)
        feita = rodada_de(memoria, tmp_path)
    assert [v.fonte for v in memoria.gravadas] == ["greenhouse"]
    assert por_fonte(feita)["greenhouse"].novas == 1
    assert any("500" in erro for erro in por_fonte(feita)["remotive"].erros)
    assert list(memoria.aguardando_lista) == [1]
    assert "remotive novas=0" in formatar(feita)


def test_board_com_erro_500_aparece_no_relatorio_e_o_outro_board_grava(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["greenhouse"], boards=["acme", "quebrado"]))
    memoria = Memoria()
    with respx.mock() as mock:
        robots(mock, "boards-api.greenhouse.io")
        mock.get(URL_GREENHOUSE.format(board="acme")).respond(200, json=greenhouse_com())
        mock.get(URL_GREENHOUSE.format(board="quebrado")).respond(500)
        feita = rodada_de(memoria, tmp_path)
    assert por_fonte(feita)["greenhouse"].novas == 1
    assert por_fonte(feita)["greenhouse"].erros == ["quebrado: status 500"]


def test_resposta_fora_do_formato_nao_derruba_as_outras_fontes(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["remotive", "greenhouse"]))
    memoria = Memoria()
    with respx.mock() as mock:
        robots(mock, "boards-api.greenhouse.io", "remotive.com")
        mock.get(URL_REMOTIVE).respond(200, json=["nao", "e", "objeto"])
        mock.get(URL_GREENHOUSE.format(board="acme")).respond(200, json=greenhouse_com())
        feita = rodada_de(memoria, tmp_path)
    assert por_fonte(feita)["remotive"].erros
    assert por_fonte(feita)["greenhouse"].novas == 1


def test_falha_ao_gravar_uma_fonte_nao_derruba_as_outras(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["remotive", "greenhouse"]))

    class FalhaNoRemotive(Memoria):
        def gravar(self, vagas):
            if vagas[0].fonte == "remotive":
                raise RuntimeError("fonte sem linha no banco")
            return super().gravar(vagas)

    memoria = FalhaNoRemotive()
    with respx.mock() as mock:
        duas_fontes(mock)
        feita = rodada_de(memoria, tmp_path)
    assert any("sem linha" in erro for erro in por_fonte(feita)["remotive"].erros)
    assert por_fonte(feita)["greenhouse"].novas == 1


def test_fonte_sem_veredito_coletavel_nao_recebe_nenhuma_requisicao(monkeypatch, tmp_path):
    chamadas: list[str] = []

    class ColetorSemGuarda:
        def __init__(self, client=None):
            self.client = client

        def coletar(self, limite):
            chamadas.append("coletar")
            self.client.get("https://falsa.exemplo.invalid/vagas")
            return ResultadoColeta(fonte="falsa")

        def fechar(self):
            return None

    monkeypatch.setitem(base._REGISTRO, "falsa", ColetorSemGuarda)
    aplicar(monkeypatch, configuracao(["falsa", "lever"]))
    with respx.mock(assert_all_called=False) as mock:
        mock.route().respond(200, json={})
        feita = rodada_de(Memoria(), tmp_path)
        assert len(mock.calls) == 0
    assert chamadas == []
    assert all(coleta.erros for coleta in feita.coletas)


def test_tier_desligado_termina_com_triada_e_pre_nota_sem_tocar_no_roteador(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["greenhouse", "remotive"]))
    memoria = Memoria()
    with respx.mock() as mock:
        duas_fontes(mock)
        feita = rodada_de(memoria, tmp_path, RoteadorIntocavel(habilitado=False))
    assert sorted(memoria.aguardando_lista) == [1, 2]
    assert all(nota >= 70 for nota in memoria.aguardando_lista.values())
    assert memoria.pontuadas == {}
    assert feita.funil.aguardando == 2
    assert feita.modelo_disponivel is False


def test_sistema_desligado_termina_bem_sem_chamar_o_modelo(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["greenhouse", "remotive"]))
    memoria = Memoria()
    with respx.mock() as mock:
        duas_fontes(mock)
        feita = rodada_de(memoria, tmp_path, RoteadorIntocavel(habilitado=True))
    assert sorted(memoria.aguardando_lista) == [1, 2]
    assert feita.funil.chamadas_ao_modelo == 0
    assert saida_da_rodada(feita) == 0


def test_tier_e_sistema_ligados_pontuam_como_antes(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["greenhouse"]))
    memoria = Memoria()
    pedidos: list = []

    def transporte(pedido):
        pedidos.append(pedido)
        return RespostaTransporte(texto=texto_resposta(), tokens_entrada=1, tokens_saida=1)

    roteador = Roteador(
        configuracao=modelos_com_tier(True),
        transporte=transporte,
        reservar=lambda **campos: 1,
        finalizar=lambda *campos: None,
        falhar=lambda *campos: None,
        verificar_ativo=lambda: None,
    )
    with respx.mock() as mock:
        robots(mock, "boards-api.greenhouse.io")
        mock.get(URL_GREENHOUSE.format(board="acme")).respond(200, json=greenhouse_com())
        feita = rodada_de(memoria, tmp_path, roteador)
    assert len(pedidos) == 1
    assert list(memoria.pontuadas) == [1]
    assert feita.modelo_disponivel is True


def test_segunda_rodada_nao_duplica_nem_reavalia(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["greenhouse", "remotive"]))
    memoria = Memoria()
    with respx.mock() as mock:
        duas_fontes(mock)
        rodada_de(memoria, tmp_path)
        segunda = rodada_de(memoria, tmp_path)
    assert len(memoria.gravadas) == 2
    assert por_fonte(segunda)["greenhouse"].novas == 0
    assert por_fonte(segunda)["greenhouse"].repetidas == 1
    assert segunda.funil.recebidas == 0


def test_descartadas_saem_por_fonte_no_relatorio(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["greenhouse", "remotive"]))
    with respx.mock() as mock:
        robots(mock, "boards-api.greenhouse.io", "remotive.com")
        mock.get(URL_GREENHOUSE.format(board="acme")).respond(
            200, json=greenhouse_com("Gerente de Vendas")
        )
        mock.get(URL_REMOTIVE).respond(200, json=REMOTIVE)
        feita = rodada_de(Memoria(), tmp_path)
    assert por_fonte(feita)["greenhouse"].descartadas == 1
    assert por_fonte(feita)["remotive"].descartadas == 0
    assert "greenhouse novas=1 repetidas=0 descartadas=1 erros=-" in formatar(feita)


def test_fonte_e_link_original_sao_preservados(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["greenhouse", "remotive"]))
    memoria = Memoria()
    with respx.mock() as mock:
        duas_fontes(mock)
        rodada_de(memoria, tmp_path)
    assert {(v.fonte, v.url) for v in memoria.gravadas} == {
        ("greenhouse", LINK_GREENHOUSE),
        ("remotive", LINK_REMOTIVE),
    }


def test_frequencia_da_fonte_impede_nova_consulta_antes_do_intervalo(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["jobicy"]))
    memoria = Memoria()
    with respx.mock() as mock:
        robots(mock, "jobicy.com")
        rota = mock.get(URL_JOBICY).respond(200, json=JOBICY)
        rodada_de(memoria, tmp_path)
        cedo = rodada_de(memoria, tmp_path, agora=AGORA + timedelta(minutes=59))
        assert rota.call_count == 1
        rodada_de(memoria, tmp_path, agora=AGORA + timedelta(minutes=61))
        assert rota.call_count == 2
    assert por_fonte(cedo)["jobicy"].adiada is True
    assert "adiada" in formatar(cedo)


def test_consulta_que_falhou_tambem_conta_para_a_frequencia(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["jobicy"]))
    with respx.mock() as mock:
        robots(mock, "jobicy.com")
        rota = mock.get(URL_JOBICY).respond(500)
        rodada_de(Memoria(), tmp_path)
        rodada_de(Memoria(), tmp_path, agora=AGORA + timedelta(minutes=5))
    assert rota.call_count == 1


def test_sem_inventario_grava_a_coleta_e_diz_como_criar(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["greenhouse"]))
    memoria = Memoria()
    with respx.mock() as mock:
        robots(mock, "boards-api.greenhouse.io")
        mock.get(URL_GREENHOUSE.format(board="acme")).respond(200, json=greenhouse_com())
        feita = rodada_de(memoria, tmp_path, ler=lambda: None)
    assert len(memoria.gravadas) == 1
    assert feita.funil is None
    assert "make conteudo" in feita.erro
    assert "greenhouse novas=1" in formatar(feita)
    assert saida_da_rodada(feita) != 0


def test_complemento_roda_depois_da_coleta_e_antes_do_funil(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["greenhouse"]))
    passos: list[str] = []

    class Ordenada(Memoria):
        def gravar(self, vagas):
            passos.append("coleta")
            return super().gravar(vagas)

        def pendentes(self):
            passos.append("funil")
            return super().pendentes()

    with respx.mock() as mock:
        robots(mock, "boards-api.greenhouse.io")
        mock.get(URL_GREENHOUSE.format(board="acme")).respond(200, json=greenhouse_com())
        rodada_de(Ordenada(), tmp_path, completar=lambda: passos.append("completar"))
    assert passos == ["coleta", "completar", "funil"]


def test_falha_no_complemento_entra_no_relatorio_e_nao_impede_a_triagem(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["greenhouse"]))
    memoria = Memoria()

    def completar():
        raise RuntimeError("complemento quebrou")

    with respx.mock() as mock:
        robots(mock, "boards-api.greenhouse.io")
        mock.get(URL_GREENHOUSE.format(board="acme")).respond(200, json=greenhouse_com())
        feita = rodada_de(memoria, tmp_path, completar=completar)
    assert feita.funil.triadas == 1
    assert "complemento erro=RuntimeError: complemento quebrou" in formatar(feita)
    assert saida_da_rodada(feita) == 0


def test_falha_no_complemento_desfaz_a_transacao_antes_do_funil():
    class Transacao:
        desfeitas = 0

        def rollback(self):
            self.desfeitas += 1

    def quebra():
        raise RuntimeError("sql")

    conexao = Transacao()
    na_transacao(conexao, lambda: None)()
    assert conexao.desfeitas == 0
    with pytest.raises(RuntimeError):
        na_transacao(conexao, quebra)()
    assert conexao.desfeitas == 1


def test_board_com_timeout_aparece_no_relatorio_da_rodada(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["greenhouse"], boards=["quebrado", "acme"]))
    memoria = Memoria()
    with respx.mock() as mock:
        robots(mock, "boards-api.greenhouse.io")
        mock.get(URL_GREENHOUSE.format(board="quebrado")).mock(
            side_effect=httpx.ReadTimeout("estourou")
        )
        mock.get(URL_GREENHOUSE.format(board="acme")).respond(200, json=greenhouse_com())
        feita = rodada_de(memoria, tmp_path)
    assert por_fonte(feita)["greenhouse"].novas == 1
    assert por_fonte(feita)["greenhouse"].erros == ["quebrado: ReadTimeout: estourou"]


class Cursor:
    def __init__(self, conexao) -> None:
        self.conexao = conexao

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, parametros):
        self.conexao.comandos.append((sql, parametros))

    def fetchone(self):
        return (1,)


class Conexao:
    def __init__(self) -> None:
        self.comandos: list = []
        self.confirmacoes = 0

    def cursor(self):
        return Cursor(self)

    def commit(self):
        self.confirmacoes += 1

    def rollback(self):
        return None


def test_titulo_com_sql_vai_so_como_parametro(monkeypatch, tmp_path):
    aplicar(monkeypatch, configuracao(["greenhouse"]))
    conexao = Conexao()
    with respx.mock() as mock:
        robots(mock, "boards-api.greenhouse.io")
        mock.get(URL_GREENHOUSE.format(board="acme")).respond(200, json=greenhouse_com(ATAQUE))
        rodar(
            destino=DestinoNoBanco(conexao),
            criar_repositorio=Memoria,
            ler_inventario_atual=inventario,
            roteador=RoteadorIntocavel(habilitado=False),
            dados=tmp_path,
            cliente=httpx.Client(),
            agora=AGORA,
        )
    assert all("DROP" not in sql for sql, _ in conexao.comandos)
    assert any(ATAQUE in parametros for _, parametros in conexao.comandos)
    assert conexao.confirmacoes == 1


def test_config_da_rodada_so_lista_fonte_liberada_e_respeita_o_jobicy():
    fontes = carregar_real("fontes")
    listadas = fontes["rodada_diaria"]["fontes"]
    assert set(listadas) == {"greenhouse", "ashby", "remotive", "himalayas", "remoteok", "jobicy"}
    for slug in listadas:
        exigir_termos_permitidos(slug)
    assert fontes["fontes"]["jobicy"]["intervalo_min_entre_consultas"] >= 60


def test_rotina_descoberta_vem_primeiro_no_plist_e_no_registro(tmp_path):
    cfg = agendamento_do_config()
    primeira = cfg.rotinas[0]
    horario = carregar_real("limites")["horarios"]["descoberta"]
    assert (primeira.nome, primeira.comando, primeira.horario) == (
        "descoberta",
        ("/usr/bin/make", "descobrir"),
        horario,
    )
    hora, minuto = primeira.hora_e_minuto
    plist = plistlib.loads(gerar_plist(cfg, Path("/raiz/falsa"), Path("/raiz/falsa/log")))
    assert {"Hour": hora, "Minute": minuto} in plist["StartCalendarInterval"]
    registro = tmp_path / "execucoes.json"
    executar(cfg, registro, datetime(2030, 1, 10, hora, minuto + 1), lambda rotina: 0)
    assert "descoberta" in {entrada["rotina"] for entrada in ler_registro(registro)}
    assert "\ndescobrir:\n" in Path("Makefile").read_text(encoding="utf-8")
