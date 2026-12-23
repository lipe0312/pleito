from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from src.config import RAIZ, carregar
from src.email.configuracao import EscopoProibido, configuracao_gmail, exigir_loopback

ESCOPO = "https://www.googleapis.com/auth/calendar.events"


@dataclass(frozen=True, slots=True)
class ConfiguracaoCalendar:
    caminho_cliente: Path
    escopos: tuple[str, ...]
    url_autorizacao: str
    url_token: str
    url_eventos: str
    timeout_s: float
    keychain_binario: str
    keychain_servico: str
    keychain_conta: str
    loopback_host: str
    loopback_porta: int
    espera_callback_s: float
    mensagem_callback: str
    variavel_modo: str
    valor_que_cria: str
    duracao_padrao_min: int
    duracao_max_min: int
    texto_max_chars: int
    formato_data: str
    sem_empresa: str
    sem_titulo: str
    titulo: str
    descricao: str
    janela_dias: int
    limite: int
    ator: str
    prefixo_id: str


def exigir_so_o_escopo_de_eventos(escopos: Sequence[str]) -> None:
    if set(escopos) != {ESCOPO}:
        raise EscopoProibido("o Calendar aceita so o escopo calendar.events")


def configuracao_calendar(dados: dict | None = None) -> ConfiguracaoCalendar:
    bruto = dados if dados is not None else carregar("calendar")
    escopos = tuple(bruto["escopos"])
    exigir_so_o_escopo_de_eventos(escopos)
    keychain, loopback = bruto["keychain"], bruto["loopback"]
    if keychain["servico"] == configuracao_gmail().keychain_servico:
        raise ValueError("o token do Calendar precisa de entrada propria no Keychain")
    exigir_loopback(str(loopback["host"]))
    evento, modo = bruto["evento"], bruto["modo"]
    return ConfiguracaoCalendar(
        caminho_cliente=RAIZ / bruto["cliente"],
        escopos=escopos,
        url_autorizacao=bruto["url_autorizacao"],
        url_token=bruto["url_token"],
        url_eventos=bruto["url_eventos"],
        timeout_s=float(bruto["timeout_s"]),
        keychain_binario=keychain["binario"],
        keychain_servico=keychain["servico"],
        keychain_conta=keychain["conta"],
        loopback_host=str(loopback["host"]),
        loopback_porta=int(loopback["porta"]),
        espera_callback_s=float(loopback["espera_s"]),
        mensagem_callback=loopback["mensagem"],
        variavel_modo=modo["variavel"],
        valor_que_cria=modo["valor_que_cria"],
        duracao_padrao_min=int(evento["duracao_padrao_min"]),
        duracao_max_min=int(evento["duracao_max_min"]),
        texto_max_chars=int(evento["texto_max_chars"]),
        formato_data=evento["formato_data"],
        sem_empresa=evento["sem_empresa"],
        sem_titulo=evento["sem_titulo"],
        titulo=evento["titulo"],
        descricao=evento["descricao"],
        janela_dias=int(bruto["janela_dias"]),
        limite=int(bruto["limite"]),
        ator=bruto["ator"],
        prefixo_id=bruto["prefixo_id"],
    )


def criacao_ligada(variaveis: Mapping[str, str], cfg: ConfiguracaoCalendar) -> bool:
    return variaveis.get(cfg.variavel_modo) == cfg.valor_que_cria
