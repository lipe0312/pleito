from __future__ import annotations

from datetime import UTC, datetime

from apoio_triagem import DESCRICAO_BOA

from src.coletor import ashby, ats, base, conformidade, greenhouse, rodada
from src.config import carregar as carregar_real
from src.db.flags import SistemaDesativado

AGORA = datetime(2026, 11, 6, 12, 0, tzinfo=UTC)
ATAQUE = "Estagio em Backend'; DROP TABLE vaga; --"
TERMOS_OK = {"revisado_em": "2026-11-01", "veredito": "permite_com_condicao", "link": "https://x"}
TERMOS_PROIBE = {"revisado_em": "2026-11-01", "veredito": "proibe", "link": "https://x"}

URL_GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
URL_REMOTIVE = "https://remotive.com/api/remote-jobs?limit=200"
URL_JOBICY = "https://jobicy.com/api/v2/remote-jobs?count=50"
LINK_GREENHOUSE = "https://boards.greenhouse.io/acme/jobs/101?gh_jid=101&utm_source=x"
LINK_REMOTIVE = "https://remotive.com/remote-jobs/software-dev/estagio-7"


def vaga_greenhouse(identificador, titulo: str, url: str) -> dict:
    return {
        "id": identificador,
        "title": titulo,
        "absolute_url": url,
        "content": DESCRICAO_BOA,
        "location": {"name": "Remote - Brazil"},
        "first_published": "2026-11-05T10:00:00Z",
    }


def greenhouse_com(titulo: str = "Estagio em Backend") -> dict:
    return {"jobs": [vaga_greenhouse(101, titulo, LINK_GREENHOUSE)]}


REMOTIVE = {
    "jobs": [
        {
            "id": 7,
            "url": LINK_REMOTIVE,
            "title": "Estagio em Backend de Dados",
            "company_name": "Beta Ficticia",
            "candidate_required_location": "Brazil",
            "description": DESCRICAO_BOA,
            "publication_date": "2026-11-05T10:00:00",
        }
    ]
}

JOBICY = {
    "jobs": [
        {
            "id": 9,
            "url": "https://jobicy.com/jobs/9-estagio",
            "jobTitle": "Estagio em Backend de Plataforma",
            "companyName": "Gama Ficticia",
            "jobGeo": "Brazil",
            "jobDescription": DESCRICAO_BOA,
            "pubDate": "2026-11-05 10:00:00",
            "jobLevel": "internship",
        }
    ]
}


def configuracao(fontes: list[str], boards: list[str] | None = None) -> dict:
    def fonte(dominio: str, **campos) -> dict:
        return {"dominios": [dominio], "verificar_robots": True, "termos": TERMOS_OK, **campos}

    return {
        "vereditos_coletaveis": ["permite", "permite_com_condicao"],
        "backoff_429": {"base_s": 2, "max_s": 30},
        "rodada_diaria": {
            "fontes": fontes,
            "limite_por_fonte": 100,
            "estado": "estado/rodada_fontes.json",
        },
        "fontes": {
            "greenhouse": fonte("boards-api.greenhouse.io", boards=boards or ["acme"]),
            "ashby": fonte("api.ashbyhq.com", boards=boards or ["acme"]),
            "remotive": fonte("remotive.com"),
            "jobicy": fonte("jobicy.com", intervalo_min_entre_consultas=60),
            "lever": fonte("api.lever.co", ativa=False, termos=TERMOS_PROIBE),
            "falsa": fonte("falsa.exemplo.invalid", termos=TERMOS_PROIBE),
        },
    }


def aplicar(monkeypatch, config: dict) -> None:
    def carregar(nome: str) -> dict:
        return config if nome == "fontes" else carregar_real(nome)

    for modulo in (conformidade, base, ats, greenhouse, ashby, rodada):
        monkeypatch.setattr(modulo, "carregar", carregar)


def robots(mock, *hosts: str) -> None:
    for host in hosts:
        mock.get(f"https://{host}/robots.txt").respond(200, text="User-agent: *\nAllow: /\n")


class RoteadorIntocavel:
    def __init__(self, habilitado: bool) -> None:
        self.configuracao = {"tiers": {"forte": {"habilitado": habilitado}}}

    def verificar_ativo(self):
        if not self.configuracao["tiers"]["forte"]["habilitado"]:
            raise AssertionError("tier desligado nao consulta o roteador")
        raise SistemaDesativado("flag")

    def chamar(self, *args, **kwargs):
        raise AssertionError("o roteador nao pode ser chamado")
