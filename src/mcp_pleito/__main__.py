from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from src.config import carregar
from src.mcp_pleito.atendimento import Atendente
from src.mcp_pleito.configuracao import ConfiguracaoAgente, configuracao_agente
from src.mcp_pleito.fonte import FonteDeDados
from src.mcp_pleito.servidor import criar_servidor, servir


def _argumentos(argv: Sequence[str]) -> argparse.Namespace:
    analisador = argparse.ArgumentParser(prog="mcp_pleito")
    analisador.add_argument("--ficticio", type=Path, default=None)
    return analisador.parse_args(list(argv))


def escolher_fonte(config: ConfiguracaoAgente, ficticio: Path | None) -> FonteDeDados:
    if ficticio is not None:
        from src.mcp_pleito.fonte_ficticia import FonteFicticia

        hoje = datetime.now(ZoneInfo(carregar("painel")["fuso"])).date()
        return FonteFicticia.de_arquivo(config, ficticio, hoje)
    from src.mcp_pleito.fonte_real import FonteReal

    return FonteReal(config)


def main(argv: Sequence[str] = ()) -> None:
    config = configuracao_agente()
    logging.basicConfig(
        stream=sys.stderr,
        level=config.servidor.nivel_do_log,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
        force=True,
    )
    fonte = escolher_fonte(config, _argumentos(argv).ficticio)
    asyncio.run(servir(criar_servidor(Atendente(config, fonte))))


if __name__ == "__main__":
    main(sys.argv[1:])
