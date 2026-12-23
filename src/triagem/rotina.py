from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
import yaml

from src.coletor.alertas_coleta import DestinoNoBanco
from src.coletor.rodada import ColetaDaFonte, coletar_e_gravar
from src.config import ambiente
from src.conteudo.arquivo import ler_inventario
from src.conteudo.configuracao import configuracao_conteudo
from src.conteudo.modelo import Inventario
from src.db.conexao import conectar
from src.db.flags import SistemaDesativado
from src.llm.roteador import Roteador
from src.triagem.configuracao import configuracao_triagem
from src.triagem.funil import RepositorioDoFunil, ResumoDoFunil, executar_funil
from src.triagem.repositorio import RepositorioPostgres

SEM_INVENTARIO = (
    "inventario ausente em dados/conteudo: coleta gravada, triagem nao rodou; "
    "rode make conteudo e depois make descobrir"
)
INVENTARIO_INVALIDO = (
    "inventario invalido em dados/conteudo: coleta gravada, triagem nao rodou; rode make conteudo"
)


@dataclass(slots=True)
class Rodada:
    coletas: list[ColetaDaFonte]
    funil: ResumoDoFunil | None = None
    modelo_disponivel: bool = False
    erro: str = ""
    falha_no_complemento: str = ""


def nao_completar() -> None:
    return None


def na_transacao(conexao, acao: Callable[[], object]) -> Callable[[], object]:
    def executar() -> object:
        try:
            return acao()
        except Exception:
            conexao.rollback()
            raise

    return executar


def _modelo_disponivel(roteador: Roteador, tier: str) -> bool:
    if not roteador.configuracao.get("tiers", {}).get(tier, {}).get("habilitado"):
        return False
    try:
        roteador.verificar_ativo()
    except SistemaDesativado:
        return False
    return True


def rodar(
    destino,
    criar_repositorio: Callable[[], RepositorioDoFunil],
    ler_inventario_atual: Callable[[], Inventario | None],
    roteador: Roteador,
    dados: Path,
    agora: datetime,
    cliente: httpx.Client | None = None,
    completar: Callable[[], object] = nao_completar,
) -> Rodada:
    rodada = Rodada(coletas=coletar_e_gravar(destino, dados, agora, cliente))
    try:
        completar()
    except Exception as erro:
        rodada.falha_no_complemento = f"{type(erro).__name__}: {erro}"
    try:
        inventario = ler_inventario_atual()
    except (ValueError, yaml.YAMLError):
        rodada.erro = INVENTARIO_INVALIDO
        return rodada
    if inventario is None:
        rodada.erro = SEM_INVENTARIO
        return rodada
    config = configuracao_triagem()
    rodada.modelo_disponivel = _modelo_disponivel(roteador, config.pontuacao_final.tier)
    rodada.funil = executar_funil(
        criar_repositorio(),
        inventario,
        roteador,
        config,
        hoje=agora.astimezone().date(),
        pontuar=rodada.modelo_disponivel,
    )
    for coleta in rodada.coletas:
        coleta.descartadas = rodada.funil.descartadas_por_fonte[coleta.fonte]
    return rodada


def _linha(coleta: ColetaDaFonte) -> str:
    if coleta.adiada:
        return (
            f"{coleta.fonte} adiada pela frequencia da fonte "
            f"descartadas={coleta.descartadas}"
        )
    erros = "; ".join(coleta.erros) or "-"
    return (
        f"{coleta.fonte} novas={coleta.novas} repetidas={coleta.repetidas} "
        f"descartadas={coleta.descartadas} erros={erros}"
    )


def formatar(rodada: Rodada) -> str:
    linhas = [_linha(coleta) for coleta in rodada.coletas]
    if rodada.falha_no_complemento:
        linhas.append(f"complemento erro={rodada.falha_no_complemento}")
    funil = rodada.funil
    if funil is None:
        return "\n".join(linhas)
    coletadas = {coleta.fonte for coleta in rodada.coletas}
    linhas += [
        f"{fonte} descartadas={total}"
        for fonte, total in sorted(funil.descartadas_por_fonte.items())
        if fonte not in coletadas
    ]
    descartadas = sum(funil.descartadas_por_fonte.values())
    pontuacao = "ligada" if rodada.modelo_disponivel else "desligada"
    linhas.append(
        f"triagem: recebidas={funil.recebidas} triadas={funil.triadas} "
        f"descartadas={descartadas} na_fila={funil.aguardando} pontuacao={pontuacao}"
    )
    return "\n".join(linhas)


def saida_da_rodada(rodada: Rodada) -> int:
    return 2 if rodada.erro else 0


def main() -> None:
    dados = ambiente().dados
    with conectar("app") as conexao:
        rodada = rodar(
            destino=DestinoNoBanco(conexao),
            criar_repositorio=lambda: RepositorioPostgres(conexao),
            ler_inventario_atual=lambda: ler_inventario(dados, configuracao_conteudo()),
            roteador=Roteador(),
            dados=dados,
            agora=datetime.now(UTC),
            completar=na_transacao(conexao, nao_completar),
        )
    print(formatar(rodada))
    if rodada.erro:
        print(rodada.erro, file=sys.stderr)
    raise SystemExit(saida_da_rodada(rodada))


if __name__ == "__main__":
    main()
