from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path

from src.backup.cifra import SeloInvalido, conferir_selo
from src.backup.configuracao import ConfiguracaoBackup, ErroBackup

PERMISSAO_DO_DIRETORIO = 0o700


def nome_do_backup(cfg: ConfiguracaoBackup, momento: datetime) -> str:
    return f"{cfg.prefixo}{momento.strftime(cfg.formato_data)}{cfg.sufixo}"


def momento_do_nome(cfg: ConfiguracaoBackup, nome: str) -> datetime | None:
    meio = nome.removeprefix(cfg.prefixo).removesuffix(cfg.sufixo)
    try:
        momento = datetime.strptime(meio, cfg.formato_data)
    except ValueError:
        return None
    return momento if nome == nome_do_backup(cfg, momento) else None


def abrir_diretorio(cfg: ConfiguracaoBackup) -> int:
    recusa = cfg.texto("diretorio_link", caminho=cfg.relativo(cfg.diretorio))
    if cfg.diretorio.is_symlink():
        raise ErroBackup(recusa)
    cfg.diretorio.mkdir(mode=PERMISSAO_DO_DIRETORIO, parents=True, exist_ok=True)
    descritor = os.open(cfg.diretorio, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    os.fchmod(descritor, PERMISSAO_DO_DIRETORIO)
    return descritor


def _listar(cfg: ConfiguracaoBackup, descritor: int) -> list[tuple[datetime, str]]:
    achados = []
    with os.scandir(descritor) as itens:
        for item in itens:
            momento = momento_do_nome(cfg, item.name)
            if momento and item.is_file(follow_symlinks=False):
                achados.append((momento, item.name))
    return sorted(achados, reverse=True)


def _integro(caminho: Path, chave: str) -> bool:
    with caminho.open("rb") as arquivo:
        try:
            conferir_selo(arquivo, chave)
        except SeloInvalido:
            return False
    return True


def _primeiro_integro(
    cfg: ConfiguracaoBackup, backups: list[tuple[datetime, str]], chave: str
) -> str | None:
    return next((nome for _, nome in backups if _integro(cfg.diretorio / nome, chave)), None)


def mais_recente_integro(cfg: ConfiguracaoBackup, chave: str) -> Path | None:
    descritor = abrir_diretorio(cfg)
    try:
        nome = _primeiro_integro(cfg, _listar(cfg, descritor), chave)
    finally:
        os.close(descritor)
    return cfg.diretorio / nome if nome else None


def aplicar_retencao(cfg: ConfiguracaoBackup, chave: str, agora: datetime) -> list[str]:
    if cfg.retencao_dias < 0:
        return []
    corte = agora - timedelta(days=cfg.retencao_dias)
    descritor = abrir_diretorio(cfg)
    try:
        backups = _listar(cfg, descritor)
        preservado = _primeiro_integro(cfg, backups, chave)
        if preservado is None:
            return []
        vencidos = [nome for momento, nome in backups if momento < corte and nome != preservado]
        for nome in vencidos:
            os.unlink(nome, dir_fd=descritor)
    finally:
        os.close(descritor)
    return vencidos
