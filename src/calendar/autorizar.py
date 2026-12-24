from __future__ import annotations

import webbrowser
from collections.abc import Callable

from src.calendar.cliente import chave_do_calendar
from src.calendar.configuracao import (
    ConfiguracaoCalendar,
    configuracao_calendar,
    exigir_so_o_escopo_de_eventos,
)
from src.calendar.trava import cliente_travado
from src.email.oauth import ClienteOAuth, ServidorLoopback, autorizar


def autorizar_calendar(
    cfg: ConfiguracaoCalendar,
    chave,
    cliente: ClienteOAuth | None = None,
    abrir_navegador: Callable[[str], object] = webbrowser.open,
    criar_servidor: Callable[[str, int, str], ServidorLoopback] = ServidorLoopback,
) -> None:
    with cliente_travado(cfg) as http:
        autorizar(
            cfg,
            chave,
            http,
            cliente,
            abrir_navegador,
            criar_servidor,
            exigir_so_o_escopo_de_eventos,
        )


def main() -> None:
    cfg = configuracao_calendar()
    print("Abrindo o navegador para autorizar a agenda, so com o escopo:")
    print(f"  {cfg.escopos[0]}")
    autorizar_calendar(cfg, chave_do_calendar(cfg))
    print(f"Token guardado no Keychain (servico {cfg.keychain_servico}).")


if __name__ == "__main__":
    main()
