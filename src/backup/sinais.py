from __future__ import annotations

import contextlib
import signal
from collections.abc import Iterator

from src.backup.configuracao import ConfiguracaoBackup, ErroBackup

SINAIS = (signal.SIGTERM, signal.SIGHUP)


class Interrupcao:
    def __init__(self, cfg: ConfiguracaoBackup) -> None:
        self.cfg = cfg
        self.adiada = True
        self.pendente: int | None = None

    def receber(self, numero: int, _quadro: object) -> None:
        self.pendente = numero
        if not self.adiada:
            self.liberar()

    def adiar(self) -> None:
        self.adiada = True

    def liberar(self) -> None:
        self.adiada = False
        if self.pendente is None:
            return
        nome = signal.Signals(self.pendente).name
        self.pendente = None
        self.adiada = True
        raise ErroBackup(self.cfg.texto("interrompido", sinal=nome))


@contextlib.contextmanager
def sinais_como_excecao(cfg: ConfiguracaoBackup) -> Iterator[Interrupcao]:
    interrupcao = Interrupcao(cfg)
    anteriores = {sinal: signal.signal(sinal, interrupcao.receber) for sinal in SINAIS}
    try:
        yield interrupcao
    finally:
        for sinal, anterior in anteriores.items():
            signal.signal(sinal, anterior)
