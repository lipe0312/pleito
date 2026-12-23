from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta

import pytest
from apoio_mcp_proposta import regras_trocadas

from src.config import carregar
from src.mcp_pleito.configuracao import configuracao_agente
from src.mcp_pleito.cota import Cota
from src.mcp_pleito.erros import ErroDaFerramenta, Falha

INICIO = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
REGRAS = regras_trocadas(
    tentativas_por_vaga=2, janela_da_vaga_dias=7, propostas_por_rodada=3, rodada_horas=12
).proposta


class Relogio:
    def __init__(self) -> None:
        self.agora = INICIO

    def __call__(self) -> datetime:
        return self.agora


def _falha(cota: Cota, vaga_id: int) -> Falha:
    with pytest.raises(ErroDaFerramenta) as erro:
        cota.reservar(vaga_id)
    return erro.value.falha


def test_limite_da_vaga_sobrevive_a_reiniciar_o_servidor(tmp_path):
    assert Cota(tmp_path, REGRAS, Relogio()).reservar(1).restantes == 1
    assert Cota(tmp_path, REGRAS, Relogio()).reservar(1).restantes == 0
    assert _falha(Cota(tmp_path, REGRAS, Relogio()), 1) is Falha.LIMITE_DA_VAGA


def test_limite_da_vaga_so_volta_depois_da_janela(tmp_path):
    relogio = Relogio()
    cota = Cota(tmp_path, REGRAS, relogio)
    cota.reservar(1)
    cota.reservar(1)
    relogio.agora = INICIO + timedelta(days=7) - timedelta(seconds=1)
    assert _falha(cota, 1) is Falha.LIMITE_DA_VAGA
    relogio.agora = INICIO + timedelta(days=7)
    assert cota.reservar(1).restantes == 1


def test_limite_da_rodada_soma_todas_as_vagas(tmp_path):
    relogio = Relogio()
    cota = Cota(tmp_path, REGRAS, relogio)
    for vaga_id in (1, 2, 3):
        cota.reservar(vaga_id)
    assert _falha(cota, 4) is Falha.LIMITE_DA_RODADA
    relogio.agora = INICIO + timedelta(hours=12)
    assert cota.reservar(4).restantes == 1


def test_pedido_recusado_pelo_limite_nao_estende_o_bloqueio(tmp_path):
    cota = Cota(tmp_path, REGRAS, Relogio())
    cota.reservar(1)
    cota.reservar(1)
    arquivo = tmp_path / REGRAS.pasta / REGRAS.arquivo
    antes = arquivo.read_bytes()
    _falha(cota, 1)
    assert arquivo.read_bytes() == antes


def test_devolver_tira_so_a_propria_tentativa(tmp_path):
    relogio = Relogio()
    cota = Cota(tmp_path, REGRAS, relogio)
    cota.reservar(1)
    relogio.agora += timedelta(seconds=1)
    segunda = cota.reservar(1)
    cota.devolver(segunda)
    cota.devolver(segunda)
    guardadas = json.loads((tmp_path / REGRAS.pasta / REGRAS.arquivo).read_text())
    assert guardadas == [{"vaga_id": 1, "em": INICIO.isoformat()}]


@pytest.mark.parametrize(
    "conteudo",
    [
        "{",
        "{}",
        '""',
        "null",
        '{"a": 1}',
        '[{"vaga_id": 1}]',
        '[{"vaga_id": 1, "em": "2026-12-23"}]',
        "[1]",
    ],
)
def test_contagem_ilegivel_recusa_em_vez_de_zerar(tmp_path, conteudo):
    cota = Cota(tmp_path, REGRAS, Relogio())
    cota.reservar(1)
    (tmp_path / REGRAS.pasta / REGRAS.arquivo).write_text(conteudo, encoding="utf-8")
    assert _falha(cota, 1) is Falha.DADOS_ILEGIVEIS


def _gravar_tentativas(pasta, *momentos: str) -> None:
    destino = pasta / REGRAS.pasta
    destino.mkdir()
    dados = [{"vaga_id": 1, "em": em} for em in momentos]
    (destino / REGRAS.arquivo).write_text(json.dumps(dados), encoding="utf-8")


FUTURAS = ["9999-12-31T23:59:59+00:00", (INICIO + timedelta(days=1)).isoformat()]


@pytest.mark.parametrize("futura", FUTURAS)
def test_data_no_futuro_conta_como_tentativa_feita_agora(tmp_path, futura):
    _gravar_tentativas(tmp_path, futura)
    cota = Cota(tmp_path, REGRAS, Relogio())
    assert cota.reservar(1).restantes == 0
    assert _falha(cota, 1) is Falha.LIMITE_DA_VAGA


@pytest.mark.parametrize("futura", FUTURAS)
def test_data_no_futuro_nao_trava_a_vaga_para_sempre(tmp_path, futura):
    _gravar_tentativas(tmp_path, futura, futura)
    relogio = Relogio()
    assert _falha(Cota(tmp_path, REGRAS, relogio), 1) is Falha.LIMITE_DA_VAGA
    relogio.agora = INICIO + timedelta(days=7) - timedelta(seconds=1)
    assert _falha(Cota(tmp_path, REGRAS, relogio), 1) is Falha.LIMITE_DA_VAGA
    relogio.agora = INICIO + timedelta(days=7)
    assert Cota(tmp_path, REGRAS, relogio).reservar(1).restantes == 1


def test_pedidos_ao_mesmo_tempo_nao_passam_do_limite(tmp_path):
    regras = REGRAS.model_copy(update={"tentativas_por_vaga": 5, "propostas_por_rodada": 50})
    largada = threading.Barrier(20)
    saidas = []

    def pedir():
        cota = Cota(tmp_path, regras)
        largada.wait(10)
        try:
            saidas.append(cota.reservar(1).restantes)
        except ErroDaFerramenta as erro:
            saidas.append(erro.falha)

    fios = [threading.Thread(target=pedir) for _ in range(20)]
    for fio in fios:
        fio.start()
    for fio in fios:
        fio.join(10)
    assert sorted(s for s in saidas if isinstance(s, int)) == [0, 1, 2, 3, 4]
    assert saidas.count(Falha.LIMITE_DA_VAGA) == 15


@pytest.mark.parametrize(
    "troca",
    [
        {"tentativas_por_vaga": 0},
        {"propostas_por_rodada": 0},
        {"estados": ["aprovada"]},
        {"estados": ["triada", "entrevista"]},
        {"agente": "Claude"},
        {"agente": "claude; --"},
        {"arquivo": "../fora.json"},
        {"pasta": "../fora"},
    ],
)
def test_config_recusa_limite_estado_nome_e_caminho_errados(troca):
    bruto = carregar("agente")
    with pytest.raises(ValueError, match="proposta"):
        configuracao_agente({**bruto, "proposta": bruto["proposta"] | troca})


def test_config_recusa_proposta_para_vaga_que_o_agente_nao_ve():
    bruto = carregar("agente")
    vagas = bruto["vagas"] | {"estados_visiveis": ["pontuada", "aprovada"]}
    with pytest.raises(ValueError, match="nao ve"):
        configuracao_agente({**bruto, "vagas": vagas})
