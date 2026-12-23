from __future__ import annotations

import asyncio

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from src.mcp_pleito.atendimento import Atendente


def _descrever(atendente: Atendente) -> list[types.Tool]:
    descricoes = atendente.config.ferramentas
    return [
        types.Tool(
            name=ferramenta.nome,
            title=descricoes[ferramenta.nome].titulo,
            description=descricoes[ferramenta.nome].descricao,
            input_schema=ferramenta.entrada.model_json_schema(),
            annotations=types.ToolAnnotations(
                read_only_hint=not ferramenta.escreve,
                destructive_hint=False,
                idempotent_hint=not ferramenta.escreve,
                open_world_hint=False,
            ),
        )
        for ferramenta in atendente.ferramentas.values()
    ]


def criar_servidor(atendente: Atendente) -> Server:
    ferramentas = _descrever(atendente)

    async def listar(contexto, parametros) -> types.ListToolsResult:
        return types.ListToolsResult(tools=ferramentas)

    async def chamar(contexto, parametros: types.CallToolRequestParams) -> types.CallToolResult:
        resposta = await asyncio.to_thread(
            atendente.atender, parametros.name, parametros.arguments
        )
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=resposta.texto)], is_error=resposta.erro
        )

    dados = atendente.config.servidor
    return Server(
        dados.nome,
        version=dados.versao,
        instructions=dados.instrucoes,
        on_list_tools=listar,
        on_call_tool=chamar,
    )


async def servir(servidor: Server) -> None:
    async with stdio_server() as (leitura, escrita):
        await servidor.run(leitura, escrita, servidor.create_initialization_options())
