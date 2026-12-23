from __future__ import annotations

import ast
import asyncio
import json
import re
import sys
from pathlib import Path

import psycopg
import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters, stdio_client

from src.config import RAIZ, ambiente
from src.mcp_pleito.__main__ import escolher_fonte
from src.mcp_pleito.configuracao import configuracao_agente
from src.mcp_pleito.fonte_ficticia import FonteFicticia
from src.mcp_pleito.fonte_real import FonteReal
from tests.apoio_mcp import CHAMADAS, FIXTURE, conferir_primeira_chamada

PACOTE = RAIZ / "src" / "mcp_pleito"
MODULOS_PROIBIDOS = {
    "aiohttp",
    "fastapi",
    "httpx",
    "httpx2",
    "mcp.client",
    "mcp.server.auth",
    "mcp.server.sse",
    "mcp.server.streamable_http",
    "mcp.server.streamable_http_manager",
    "os",
    "requests",
    "shutil",
    "socket",
    "src.agendamento",
    "src.aplicador",
    "src.calendar",
    "src.coletor",
    "src.db.auditoria",
    "src.db.flags",
    "src.email",
    "src.llm",
    "starlette",
    "subprocess",
    "urllib.request",
    "uvicorn",
}


ESCRITAS_PERMITIDAS = {"cota.py": {"mkdir", "write_text"}}


def _importados(caminho: Path) -> set[str]:
    nomes = set()
    for no in ast.walk(ast.parse(caminho.read_text(encoding="utf-8"))):
        if isinstance(no, ast.Import):
            nomes |= {alias.name for alias in no.names}
        elif isinstance(no, ast.ImportFrom) and no.module:
            nomes |= {no.module} | {f"{no.module}.{alias.name}" for alias in no.names}
    return nomes


def _textos(caminho: Path) -> list[str]:
    arvore = ast.parse(caminho.read_text(encoding="utf-8"))
    return [
        no.value
        for no in ast.walk(arvore)
        if isinstance(no, ast.Constant) and isinstance(no.value, str)
    ]


def _chamadas(caminho: Path) -> set[str]:
    arvore = ast.parse(caminho.read_text(encoding="utf-8"))
    alvos = [no.func for no in ast.walk(arvore) if isinstance(no, ast.Call)]
    return {getattr(alvo, "attr", None) or getattr(alvo, "id", "") for alvo in alvos}


def _usar_por_stdio(argumentos: list[str], comando: str = sys.executable) -> list[str]:
    async def rodar():
        parametros = StdioServerParameters(command=comando, args=argumentos, cwd=str(RAIZ))
        async with Client(stdio_client(parametros), mode="legacy") as cliente:
            nomes = [f.name for f in (await cliente.list_tools()).tools]
            for nome in nomes:
                resposta = await cliente.call_tool(nome, CHAMADAS[nome][0])
                conferir_primeira_chamada(nome, resposta)
            return nomes

    return asyncio.run(asyncio.wait_for(rodar(), timeout=60))


def test_modo_ficticio_por_stdio_nao_abre_banco_porta_nem_dados(tmp_path):
    diario = tmp_path / "eventos.jsonl"
    apoio = str(RAIZ / "tests" / "apoio_mcp_auditado.py")
    nomes = _usar_por_stdio([apoio, str(diario), "--ficticio", str(FIXTURE)])
    assert set(nomes) == set(CHAMADAS)
    eventos = [json.loads(linha) for linha in diario.read_text(encoding="utf-8").splitlines()]
    assert {evento for evento, _ in eventos} == {"open"}
    abertos = [alvo for _, alvo in eventos]
    assert any(alvo.endswith("agente_ficticio.yaml") for alvo in abertos)
    dados = {str(RAIZ / "dados"), str((RAIZ / "dados").resolve())}
    assert not [alvo for alvo in abertos if any(alvo.startswith(pasta) for pasta in dados)]


def test_alvo_do_makefile_fala_o_protocolo_sem_sujar_o_stdout():
    argumentos = ["-s", "--no-print-directory", "-C", str(RAIZ), "mcp-ficticio"]
    assert set(_usar_por_stdio(argumentos, "/usr/bin/make")) == set(CHAMADAS)


def test_modo_ficticio_nao_usa_a_fonte_real(monkeypatch):
    def proibido(*_, **__):
        raise AssertionError("modo ficticio tentou o banco")

    monkeypatch.setattr(psycopg, "connect", proibido)
    config = configuracao_agente()
    assert isinstance(escolher_fonte(config, FIXTURE), FonteFicticia)
    assert isinstance(escolher_fonte(config, None), FonteReal)
    assert ambiente().dados == RAIZ / "dados"


@pytest.mark.parametrize("caminho", sorted(PACOTE.glob("*.py")), ids=lambda c: c.name)
def test_pacote_nao_importa_rede_email_nem_comando(caminho):
    proibidos = {
        nome
        for nome in _importados(caminho)
        if any(nome == raiz or nome.startswith(f"{raiz}.") for raiz in MODULOS_PROIBIDOS)
    }
    assert not proibidos


@pytest.mark.parametrize("caminho", sorted(PACOTE.glob("*.py")), ids=lambda c: c.name)
def test_pacote_nao_escreve_no_banco_nem_em_arquivo(caminho):
    comandos = ("insert ", "update ", "delete ", "truncate ", "alter ", "grant ", "copy ")
    sql = [texto.strip().lower() for texto in _textos(caminho)]
    assert not [texto for texto in sql if texto.startswith(comandos)]
    escritas = {"write_text", "write_bytes", "mkdir", "unlink", "commit", "print", "eval", "exec"}
    assert _chamadas(caminho) & escritas == ESCRITAS_PERMITIDAS.get(caminho.name, set())


@pytest.mark.parametrize("caminho", sorted(PACOTE.glob("*.py")), ids=lambda c: c.name)
def test_pacote_so_consulta_e_so_chama_a_funcao_de_pendencia(caminho):
    sql = [t for t in _textos(caminho) if re.search(r"\bpleito\.|\bFROM\b", t)]
    chamadas = {nome for texto in sql for nome in re.findall(r"pleito\.(\w+)\(", texto)}
    assert chamadas <= {"abrir_pendencia_do_agente"}
    proibidas = r"\b(?:insert|update|delete|aprovacao|candidatura|evento_email)\b"
    assert not [texto for texto in sql if re.search(proibidas, texto, re.IGNORECASE)]
