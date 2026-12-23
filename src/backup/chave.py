from __future__ import annotations

import secrets

from src.backup.arquivos import ha_backups
from src.backup.configuracao import ConfiguracaoBackup, ErroBackup
from src.email.keychain import ErroKeychain, Keychain, TokenAusente

BYTES_DA_CHAVE = 48


def keychain_do_backup(cfg: ConfiguracaoBackup) -> Keychain:
    return Keychain(cfg.keychain["binario"], cfg.keychain["servico"], cfg.keychain["conta"])


def ler_chave(cfg: ConfiguracaoBackup, keychain: Keychain) -> str:
    try:
        chave = keychain.ler()
    except TokenAusente as erro:
        raise ErroBackup(cfg.texto("sem_chave")) from erro
    except ErroKeychain as erro:
        raise ErroBackup(cfg.texto("keychain", erro=erro)) from erro
    if not chave.strip():
        raise ErroBackup(cfg.texto("sem_chave"))
    return chave


def criar_chave(cfg: ConfiguracaoBackup, keychain: Keychain) -> None:
    try:
        try:
            keychain.ler()
        except TokenAusente:
            if ha_backups(cfg):
                caminho = cfg.relativo(cfg.diretorio)
                raise ErroBackup(cfg.texto("chave_com_backups", caminho=caminho)) from None
            keychain.gravar(secrets.token_urlsafe(BYTES_DA_CHAVE))
            return
    except ErroKeychain as erro:
        raise ErroBackup(cfg.texto("keychain", erro=erro)) from erro
    raise ErroBackup(cfg.texto("chave_existe"))
