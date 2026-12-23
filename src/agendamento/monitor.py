from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from src.agendamento.configuracao import Agendamento, Rotina, agendamento_do_config
from src.agendamento.executor import (
    gravar_registro,
    janela_mais_recente,
    ler_execucoes,
    ler_registro,
)
from src.config import RAIZ, carregar
from src.email.resumo import (
    CabecalhoRecusado,
    DestinoRecusado,
    RotuloNaoAplicado,
    configuracao_resumo,
    enviar_aviso,
    montar_aviso,
)
from src.email.rotulos import RotuloAusente

PREFIXO_REGISTRO = "registro|"


@dataclass(frozen=True, slots=True)
class ConfiguracaoMonitor:
    registro: Path
    log: Path
    avisados: Path
    rotinas: tuple[str, ...]
    dias_conferidos: int
    formato_janela: str
    assunto_janela: str
    assunto_registro: str
    corpo_janela: str
    linha_janela: str
    motivos: Mapping[str, str]
    problemas: Mapping[str, str]
    comando: Mapping[str, str]
    erro_assunto: str
    assunto_varias: str
    por_rotina: Mapping[str, Mapping]


@dataclass(frozen=True, slots=True)
class Aviso:
    chaves: tuple[str, ...]
    assunto: str
    texto: str


class RegistroRuim(ValueError):
    def __init__(self, problema: str) -> None:
        super().__init__(problema)
        self.problema = problema


def configuracao_monitor() -> ConfiguracaoMonitor:
    bruto = carregar("monitor")
    agendamento = carregar("limites")["agendamento"]
    return ConfiguracaoMonitor(
        registro=RAIZ / agendamento["registro"],
        log=RAIZ / agendamento["log"],
        avisados=RAIZ / bruto["avisados"],
        rotinas=tuple(bruto["rotinas"]),
        dias_conferidos=int(bruto["dias_conferidos"]),
        formato_janela=bruto["formato_janela"],
        assunto_janela=bruto["janela"]["assunto"],
        assunto_registro=bruto["registro_ruim"]["assunto"],
        corpo_janela=bruto["janela"]["corpo"],
        linha_janela=bruto["janela"]["linha"],
        motivos=dict(bruto["janela"]["motivos"]),
        problemas=dict(bruto["registro_ruim"]["problemas"]),
        comando=dict(bruto["comando"]),
        erro_assunto=bruto["erros"]["assunto"],
        assunto_varias=bruto["janela"]["assunto_varias"],
        por_rotina=dict(bruto["janela"]["por_rotina"]),
    )


def ler_registro_conferido(caminho: Path) -> list[dict]:
    if not caminho.is_file():
        raise RegistroRuim("ausente")
    try:
        if not caminho.read_bytes().strip():
            raise RegistroRuim("vazio")
        entradas = ler_execucoes(caminho)
    except RegistroRuim:
        raise
    except (OSError, ValueError) as erro:
        raise RegistroRuim("corrompido") from erro
    if not entradas:
        raise RegistroRuim("vazio")
    return entradas


def janelas_sem_resumo(
    cfg: ConfiguracaoMonitor, agendamento: Agendamento, entradas: list[dict], agora: datetime
) -> list[tuple[str, datetime, str]]:
    carencia = timedelta(minutes=agendamento.timeout_min + agendamento.tolerancia_min)
    inicio = min(datetime.fromisoformat(e["em"]) for e in entradas)
    por_nome: dict[str, Rotina] = {r.nome: r for r in agendamento.rotinas}
    perdidas = []
    for nome in cfg.rotinas:
        ultima = janela_mais_recente(por_nome[nome], agora - carencia)
        desde = inicio
        if cfg.por_rotina.get(nome, {}).get("conta_do_primeiro_registro"):
            proprias = (datetime.fromisoformat(e["em"]) for e in entradas if e["rotina"] == nome)
            desde = min(proprias, default=inicio)
        por_dia: dict = {}
        for e in entradas:
            if e["rotina"] == nome and e["janela"]:
                dia = datetime.fromisoformat(e["janela"]).date()
                por_dia.setdefault(dia, []).append(e["status"])
        for atraso in reversed(range(cfg.dias_conferidos)):
            janela = ultima - timedelta(days=atraso)
            status = por_dia.get(janela.date(), [])
            if "ok" in status or (not status and janela < desde):
                continue
            perdidas.append((nome, janela, status[-1] if status else "sem_registro"))
    return perdidas


def ler_avisados(caminho: Path) -> set[str]:
    try:
        chaves = ler_registro(caminho)
    except ValueError:
        return set()
    if not isinstance(chaves, list):
        return set()
    return {chave for chave in chaves if isinstance(chave, str)}


def _gravar_avisados(caminho: Path, chaves: set[str]) -> None:
    gravar_registro(caminho, sorted(chaves))


def _relativo(caminho: Path) -> str:
    if caminho.is_relative_to(RAIZ):
        return str(caminho.relative_to(RAIZ))
    return caminho.name


def _aviso_de_janelas(
    cfg: ConfiguracaoMonitor, perdidas: list[tuple[str, datetime, str]], avisados: set[str]
) -> Aviso | None:
    chaves: list[str] = []
    linhas: dict[str, list[str]] = {}
    for nome, janela, status in perdidas:
        chave = f"{nome}|{janela.date().isoformat()}"
        if chave in avisados:
            continue
        chaves.append(chave)
        motivos = {**cfg.motivos, **cfg.por_rotina.get(nome, {}).get("motivos", {})}
        linhas.setdefault(nome, []).append(
            cfg.linha_janela.format(
                rotina=nome,
                janela=janela.strftime(cfg.formato_janela),
                motivo=motivos.get(status, motivos["sem_registro"]),
            )
        )
    if not chaves:
        return None
    blocos, assuntos = [], []
    for nome, da_rotina in linhas.items():
        textos = cfg.por_rotina.get(nome, {})
        corpo = textos.get("corpo", cfg.corpo_janela)
        blocos.append(corpo.format(linhas="\n".join(da_rotina), log=_relativo(cfg.log)))
        assuntos.append(textos.get("assunto", cfg.assunto_janela))
    assunto = assuntos[0] if len(assuntos) == 1 else cfg.assunto_varias
    return Aviso(tuple(chaves), assunto, "\n".join(blocos))


def avaliar(
    cfg: ConfiguracaoMonitor, agendamento: Agendamento, agora: datetime, avisados: set[str]
) -> tuple[Aviso | None, set[str]]:
    try:
        entradas = ler_registro_conferido(cfg.registro)
    except RegistroRuim as erro:
        chave = PREFIXO_REGISTRO + erro.problema
        if chave in avisados:
            return None, avisados
        texto = cfg.problemas[erro.problema].format(
            caminho=_relativo(cfg.registro), log=_relativo(cfg.log)
        )
        return Aviso((chave,), cfg.assunto_registro, texto), avisados
    vigentes = {chave for chave in avisados if not chave.startswith(PREFIXO_REGISTRO)}
    perdidas = janelas_sem_resumo(cfg, agendamento, entradas, agora)
    return _aviso_de_janelas(cfg, perdidas, vigentes), vigentes


def _certamente_nao_saiu(erro: Exception, tentou_enviar: bool) -> bool:
    if not tentou_enviar or isinstance(erro, (httpx.ConnectError, httpx.ConnectTimeout)):
        return True
    return isinstance(erro, httpx.HTTPStatusError) and erro.response.is_client_error


def executar(
    argumentos: list[str],
    variaveis: Mapping[str, str],
    agora: datetime,
    criar_cliente: Callable | None = None,
    cfg: ConfiguracaoMonitor | None = None,
    agendamento: Agendamento | None = None,
) -> int:
    cfg = cfg or configuracao_monitor()
    leitor = argparse.ArgumentParser(description=cfg.comando["descricao"])
    leitor.add_argument("--enviar", action="store_true")
    opcoes = leitor.parse_args(argumentos)
    avisados = ler_avisados(cfg.avisados)
    aviso, vigentes = avaliar(cfg, agendamento or agendamento_do_config(), agora, avisados)
    if opcoes.enviar and vigentes != avisados:
        _gravar_avisados(cfg.avisados, vigentes)
    if aviso is None:
        print(cfg.comando["sem_aviso"])
        return 0
    resumo = configuracao_resumo()
    try:
        mensagem = montar_aviso(variaveis, resumo, aviso.assunto, aviso.texto, cfg.erro_assunto)
        if not opcoes.enviar:
            print(cfg.comando["simulacao"].format(variavel=resumo.variavel_destino))
            print(cfg.comando["assunto"].format(assunto=aviso.assunto))
            print(mensagem.get_content().strip())
            return 0
        _gravar_avisados(cfg.avisados, vigentes | set(aviso.chaves))
        pedidos: list[str] = []
        try:
            identificador = enviar_aviso(
                mensagem,
                variaveis,
                criar_cliente,
                lambda pedido: pedidos.append(pedido.url.path),
            )
        except RotuloNaoAplicado:
            raise
        except Exception as erro:
            tentou_enviar = any(caminho.endswith("send") for caminho in pedidos)
            if _certamente_nao_saiu(erro, tentou_enviar):
                _gravar_avisados(cfg.avisados, vigentes)
            raise
    except (DestinoRecusado, CabecalhoRecusado, RotuloAusente) as erro:
        print(cfg.comando["recusado"].format(erro=erro), file=sys.stderr)
        return 2
    except RotuloNaoAplicado as erro:
        print(
            cfg.comando["sem_rotulo"].format(id=erro.identificador, rotulo=resumo.rotulo),
            file=sys.stderr,
        )
        return 3
    print(cfg.comando["enviado"].format(id=identificador))
    return 0


def main() -> None:
    raise SystemExit(executar(sys.argv[1:], os.environ, datetime.now()))


if __name__ == "__main__":
    main()
