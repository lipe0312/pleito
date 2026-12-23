from __future__ import annotations

import contextlib
import subprocess

from src.backup.configuracao import ConfiguracaoBackup

NO_CONTAINER = 'exec "$0" --username="$POSTGRES_USER" "$@"'


def comando_no_container(cfg: ConfiguracaoBackup, programa: str, *argumentos: str) -> list[str]:
    base = [cfg.docker, "exec", "-i", cfg.container, "sh", "-c", NO_CONTAINER, programa]
    return base + list(argumentos)


def encerrar(*processos: subprocess.Popen | None) -> None:
    for processo in processos:
        if processo is None:
            continue
        if processo.poll() is None:
            processo.kill()
        processo.wait()
        for fluxo in (processo.stdin, processo.stdout):
            if fluxo:
                with contextlib.suppress(BrokenPipeError):
                    fluxo.close()
