from __future__ import annotations

import os
import secrets
import subprocess
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from src.backup.arquivos import abrir_diretorio, nome_do_backup
from src.backup.cifra import BLOCO, abrir_openssl, cabecalho, novo_selo
from src.backup.configuracao import ConfiguracaoBackup, ErroBackup
from src.backup.processos import comando_no_container, encerrar

PERMISSAO_DO_ARQUIVO = 0o600


def _cifrar_o_despejo(cfg: ConfiguracaoBackup, chave: str, saida: BinaryIO) -> None:
    despejo = cifrador = None
    try:
        despejo = subprocess.Popen(
            comando_no_container(cfg, "pg_dump", "--format=custom", f"--dbname={cfg.banco}"),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
        )
        cifrador = abrir_openssl(
            cfg.openssl,
            chave,
            cfg.iteracoes,
            decifrar=False,
            stdin=despejo.stdout,
            stdout=subprocess.PIPE,
        )
        despejo.stdout.close()
        selo = novo_selo(chave)
        bloco = cabecalho(cfg.iteracoes)
        while bloco:
            selo.update(bloco)
            saida.write(bloco)
            bloco = cifrador.stdout.read(BLOCO)
        codigos = {"cifrador": cifrador.wait(), "despejo": despejo.wait()}
        if any(codigos.values()):
            raise ErroBackup(cfg.texto("falhou", **codigos))
        saida.write(selo.digest())
    finally:
        encerrar(despejo, cifrador)


def gerar_backup(cfg: ConfiguracaoBackup, chave: str, agora: datetime) -> Path:
    diretorio = abrir_diretorio(cfg)
    try:
        destino = cfg.diretorio / nome_do_backup(cfg, agora)
        if os.path.lexists(destino):
            raise ErroBackup(cfg.texto("ja_existe", arquivo=destino.name))
        temporario = cfg.diretorio / f".{destino.name}.{secrets.token_hex(4)}.tmp"
        descritor = os.open(
            temporario, os.O_WRONLY | os.O_CREAT | os.O_EXCL, PERMISSAO_DO_ARQUIVO
        )
        try:
            with os.fdopen(descritor, "wb") as saida:
                os.fchmod(saida.fileno(), PERMISSAO_DO_ARQUIVO)
                _cifrar_o_despejo(cfg, chave, saida)
                saida.flush()
                os.fsync(saida.fileno())
            os.replace(temporario, destino)
        finally:
            temporario.unlink(missing_ok=True)
        os.fsync(diretorio)
    finally:
        os.close(diretorio)
    return destino
