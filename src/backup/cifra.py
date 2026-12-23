from __future__ import annotations

import hashlib
import hmac
import os
import subprocess
from typing import BinaryIO

MARCA = b"pleito-backup:1:"
TAMANHO_DO_SELO = hashlib.sha256().digest_size
TAMANHO_MAXIMO_DO_CABECALHO = 64
BLOCO = 1 << 16
ALGORITMO = "-aes-256-cbc"


class SeloInvalido(ValueError):
    pass


def _derivar(chave: str, uso: bytes) -> bytes:
    return hmac.new(chave.encode(), uso, hashlib.sha256).digest()


def senha_da_cifra(chave: str) -> str:
    return _derivar(chave, b"cifra").hex()


def chave_do_selo(chave: str) -> bytes:
    return _derivar(chave, b"selo")


def novo_selo(chave: str) -> hmac.HMAC:
    return hmac.new(chave_do_selo(chave), digestmod=hashlib.sha256)


def cabecalho(iteracoes: int) -> bytes:
    return MARCA + str(iteracoes).encode() + b"\n"


def abrir_openssl(
    binario: str, chave: str, iteracoes: int, decifrar: bool, **fluxos
) -> subprocess.Popen:
    leitura, escrita = os.pipe()
    try:
        try:
            os.write(escrita, senha_da_cifra(chave).encode() + b"\n")
        finally:
            os.close(escrita)
        argumentos = [binario, "enc", ALGORITMO, "-pbkdf2", "-iter", str(iteracoes)]
        argumentos += ["-md", "sha256", "-salt", "-pass", f"fd:{leitura}"]
        if decifrar:
            argumentos.append("-d")
        return subprocess.Popen(argumentos, pass_fds=(leitura,), **fluxos)
    finally:
        os.close(leitura)


def conferir_selo(arquivo: BinaryIO, chave: str) -> tuple[int, int, int]:
    fim = os.fstat(arquivo.fileno()).st_size - TAMANHO_DO_SELO
    arquivo.seek(0)
    primeira = arquivo.readline(TAMANHO_MAXIMO_DO_CABECALHO)
    iteracoes = primeira.removeprefix(MARCA).removesuffix(b"\n")
    if not primeira.startswith(MARCA) or not iteracoes.isdigit() or fim <= len(primeira):
        raise SeloInvalido
    selo = novo_selo(chave)
    arquivo.seek(0)
    restante = fim
    while restante and (bloco := arquivo.read(min(BLOCO, restante))):
        selo.update(bloco)
        restante -= len(bloco)
    if restante or not hmac.compare_digest(selo.digest(), arquivo.read(TAMANHO_DO_SELO)):
        raise SeloInvalido
    return int(iteracoes), len(primeira), fim
