from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from datetime import date
from pathlib import Path

import yaml
from mcp.client import Client

from src.config import carregar
from src.mcp_pleito.atendimento import Atendente
from src.mcp_pleito.configuracao import ConfiguracaoAgente, configuracao_agente
from src.mcp_pleito.fonte_ficticia import FonteFicticia
from src.mcp_pleito.servidor import criar_servidor

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "agente_ficticio.yaml"
HOJE = date(2026, 12, 23)
MODOS = ("legacy", "auto")
CHAMADAS = {
    "listar_vagas": [{}, {"dias": 30, "limite": 20, "nota_minima": 0}],
    "ler_vaga": [{"vaga_id": 301}, {"vaga_id": 302}, {"vaga_id": 303}, {"vaga_id": 999}],
    "ler_blocos": [{}, {"idioma": "en"}],
    "ler_padroes": [{}],
    "ler_curriculo": [{"vaga_id": 301}, {"vaga_id": 303}, {"vaga_id": 305}, {"vaga_id": 306}],
    "propor_curriculo": [
        {"vaga_id": 301, "familia": "dados_ml_ia", "idioma": "pt", "slots": {}},
        {"vaga_id": 305, "familia": "dados_ml_ia", "idioma": "pt", "slots": {}},
    ],
}
SO_COM_DADO_REAL = {"propor_curriculo": "modo_ficticio"}


def dados_ficticios() -> dict:
    return deepcopy(yaml.safe_load(FIXTURE.read_text(encoding="utf-8")))


def configuracao_sem_alertas() -> ConfiguracaoAgente:
    bruto = carregar("agente")
    vagas = {**bruto["vagas"], "incluir_alertas_de_email": False}
    return configuracao_agente({**bruto, "vagas": vagas})


def atendente_ficticio(
    dados: dict | None = None, config: ConfiguracaoAgente | None = None
) -> Atendente:
    config = config or configuracao_agente()
    return Atendente(config, FonteFicticia(config, dados or dados_ficticios(), HOJE))


def responder(atendente: Atendente, nome: str, argumentos: dict | None = None) -> dict:
    resposta = atendente.atender(nome, argumentos)
    assert not resposta.erro, resposta.texto
    return json.loads(resposta.texto)


def falhar(atendente: Atendente, nome: str, argumentos: dict | None = None) -> dict:
    resposta = atendente.atender(nome, argumentos)
    assert resposta.erro, resposta.texto
    return json.loads(resposta.texto)


def conferir_primeira_chamada(nome: str, resposta) -> None:
    dados = json.loads(resposta.content[0].text)
    assert dados
    assert bool(resposta.is_error) is (nome in SO_COM_DADO_REAL)
    assert dados.get("erro") == SO_COM_DADO_REAL.get(nome)


def conversar(atendente: Atendente, roteiro, modo: str = "legacy"):
    async def rodar():
        async with Client(criar_servidor(atendente), mode=modo) as cliente:
            return await roteiro(cliente)

    return asyncio.run(rodar())
