from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from urllib.parse import urlsplit


def _caractere_proibido(caractere: str) -> bool:
    return (
        caractere.isspace()
        or caractere == "\\"
        or unicodedata.category(caractere).startswith("C")
    )


def dominio_do_link(url: str, esquemas: Sequence[str]) -> str | None:
    if any(_caractere_proibido(caractere) for caractere in url):
        return None
    try:
        partes = urlsplit(url)
        _ = partes.port
    except ValueError:
        return None
    if partes.scheme not in esquemas or partes.username is not None:
        return None
    return partes.hostname or None
