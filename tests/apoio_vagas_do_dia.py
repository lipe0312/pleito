from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from src.config import carregar
from src.painel.repositorio import RepositorioFicticio

FUSO = ZoneInfo(carregar("painel")["fuso"])
AGORA = datetime(2026, 11, 5, 18, 0, tzinfo=FUSO)
CORTE = carregar("limites")["llm"]["pre_nota_minima_para_forte"]


def vaga_bruta(indice: int = 1, **campos) -> dict:
    base = {
        "id": indice,
        "titulo": f"Vaga ficticia {indice}",
        "empresa": "Empresa Exemplo",
        "alvo": False,
        "fonte": "Greenhouse",
        "url": f"https://vagas.empresa-exemplo.example/{indice}",
        "nota": CORTE + indice,
        "pontuada": False,
        "senioridade": "estagio",
        "modelo": "remoto",
        "local": None,
        "pais": "BR",
        "justificativa": None,
        "alertas": [],
        "dias_atras": 0,
    }
    return {**base, **campos}


def repositorio(vagas: list[dict] = (), descartes: dict[str, int] | None = None):
    return RepositorioFicticio.de_dados(
        {"vagas": list(vagas), "descartes": descartes or {}}, AGORA
    )
