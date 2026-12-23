from __future__ import annotations

import contextlib
import re
import secrets
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from src.backup.cifra import BLOCO, SeloInvalido, abrir_openssl, conferir_selo
from src.backup.configuracao import ConfiguracaoBackup, ErroBackup
from src.backup.processos import comando_no_container, encerrar
from src.backup.sinais import sinais_como_excecao

BYTES_DO_SUFIXO = 6
NOME_SEGURO = re.compile(r"[a-z0-9_]+")
SUFIXO = re.compile(f"[0-9a-f]{{{BYTES_DO_SUFIXO * 2}}}")
CONTAGEM = """
SELECT format('SELECT %L, count(*) FROM %I.%I',
              table_schema || '.' || table_name, table_schema, table_name)
FROM information_schema.tables
WHERE table_type = 'BASE TABLE' AND table_schema NOT IN ('pg_catalog', 'information_schema')
ORDER BY table_schema, table_name
\\gexec
"""


def nome_descartavel(cfg: ConfiguracaoBackup) -> str:
    return cfg.prefixo_descartavel + secrets.token_hex(BYTES_DO_SUFIXO)


def exigir_descartavel(cfg: ConfiguracaoBackup, nome: str) -> None:
    sufixo = nome.removeprefix(cfg.prefixo_descartavel)
    if (
        nome == cfg.banco
        or not nome.startswith(cfg.prefixo_descartavel)
        or not NOME_SEGURO.fullmatch(nome)
        or not SUFIXO.fullmatch(sufixo)
    ):
        raise ErroBackup(cfg.texto("banco_recusado", banco=nome, real=cfg.banco))


def _rodar(cfg: ConfiguracaoBackup, falha: str, nome: str, comando: list[str], entrada="") -> str:
    resultado = subprocess.run(
        comando,
        input=entrada,
        stdout=subprocess.PIPE,
        text=True,
        check=False,
        start_new_session=True,
    )
    if resultado.returncode != 0:
        raise ErroBackup(cfg.texto(falha, banco=nome))
    return resultado.stdout


def criar_banco(cfg: ConfiguracaoBackup, nome: str) -> None:
    exigir_descartavel(cfg, nome)
    comando = comando_no_container(cfg, "createdb", "--template=template0", nome)
    _rodar(cfg, "criar_banco", nome, comando)


def apagar_banco(cfg: ConfiguracaoBackup, nome: str) -> None:
    exigir_descartavel(cfg, nome)
    comando = comando_no_container(cfg, "dropdb", "--if-exists", "--force", nome)
    _rodar(cfg, "apagar_banco", nome, comando)


def contar_linhas(cfg: ConfiguracaoBackup, nome: str) -> list[tuple[str, int]]:
    exigir_descartavel(cfg, nome)
    comando = comando_no_container(
        cfg,
        "psql",
        f"--dbname={nome}",
        "--no-psqlrc",
        "--tuples-only",
        "--no-align",
        "--set=ON_ERROR_STOP=1",
    )
    saida = _rodar(cfg, "contagem_falhou", nome, comando, CONTAGEM)
    pares = (linha.rsplit("|", 1) for linha in saida.splitlines() if linha)
    return [(tabela, int(total)) for tabela, total in pares]


def _enviar(origem: BinaryIO, inicio: int, fim: int, destino: BinaryIO) -> None:
    origem.seek(inicio)
    restante = fim - inicio
    with contextlib.suppress(BrokenPipeError):
        while restante and (bloco := origem.read(min(BLOCO, restante))):
            destino.write(bloco)
            restante -= len(bloco)
    with contextlib.suppress(BrokenPipeError):
        destino.close()


def _restaurar(
    cfg: ConfiguracaoBackup,
    chave: str,
    origem: BinaryIO,
    trecho: tuple[int, int, int],
    nome: str,
) -> None:
    iteracoes, inicio, fim = trecho
    decifrador = restaurador = None
    try:
        decifrador = abrir_openssl(
            cfg.openssl,
            chave,
            iteracoes,
            decifrar=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        restaurador = subprocess.Popen(
            comando_no_container(cfg, "pg_restore", "--exit-on-error", f"--dbname={nome}"),
            stdin=decifrador.stdout,
        )
        decifrador.stdout.close()
        _enviar(origem, inicio, fim, decifrador.stdin)
        codigos = {"decifrador": decifrador.wait(), "restauro": restaurador.wait()}
        if any(codigos.values()):
            raise ErroBackup(
                cfg.texto("restauracao_falhou", arquivo=Path(origem.name).name, **codigos)
            )
    finally:
        encerrar(decifrador, restaurador)


@contextlib.contextmanager
def banco_restaurado(
    cfg: ConfiguracaoBackup, arquivo: Path, chave: str, nome: str | None = None
) -> Iterator[str]:
    nome = nome_descartavel(cfg) if nome is None else nome
    exigir_descartavel(cfg, nome)
    with arquivo.open("rb") as origem:
        try:
            trecho = conferir_selo(origem, chave)
        except SeloInvalido as erro:
            raise ErroBackup(cfg.texto("adulterado", arquivo=arquivo.name)) from erro
        with sinais_como_excecao(cfg) as interrupcao:
            criar_banco(cfg, nome)
            try:
                interrupcao.liberar()
                _restaurar(cfg, chave, origem, trecho, nome)
                yield nome
            finally:
                interrupcao.adiar()
                apagar_banco(cfg, nome)
            interrupcao.liberar()
