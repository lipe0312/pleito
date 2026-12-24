from __future__ import annotations

import re

from apoio_painel_telas import AGORA, CABECALHO, ORIGEM, relogio
from fastapi.testclient import TestClient

from src.painel.app import criar_app
from src.painel.decisoes import FontesDeDecisao
from src.painel.decisoes_ficticias import DecisoesFicticias
from src.painel.repositorio import RepositorioFicticio

VAGA = 7
ROTA = f"/aprovacoes/{VAGA}"


def dados_da_vaga(**mudancas) -> dict:
    base = {
        "id": VAGA,
        "titulo": "Desenvolvedor Backend Ficticio",
        "empresa": "Empresa Ficticia",
        "fonte": "Greenhouse",
        "url": "https://boards.exemplo.invalid/vaga/7",
        "nota": 86,
        "estado": "aguardando_aprovacao",
        "justificativa": "Cobre Python.",
        "alertas": [],
        "versoes": [
            {
                "id": 71,
                "numero": 1,
                "familia": "backend_arquitetura",
                "idioma": "pt",
                "origem": "gerada",
                "texto_pdf": ["versao um"],
            },
            {
                "id": 72,
                "numero": 2,
                "familia": "backend_arquitetura",
                "idioma": "pt",
                "origem": "agente",
                "agente": "agente-ficticio",
                "texto_pdf": ["versao dois"],
            },
        ],
        "validacao": {"aprovado": True, "bloqueios": [], "indicios": []},
        "violacoes": [],
        "diff_familia": {
            "base": "backend_arquitetura (pt)",
            "linhas": [{"nome": "sobre", "saiu": ["da familia"], "entrou": ["da vaga"]}],
        },
        "diff_anterior": {
            "linhas": [{"nome": "sobre", "saiu": ["da v1"], "entrou": ["da v2"]}]
        },
        "tentativas": [{"numero": 1, "aprovado": True, "custo_usd": "0.0100"}],
    }
    return base | mudancas


class Bancada:
    def __init__(self, *vagas: dict, depois_de_aprovar=None, pedir_refacao=None) -> None:
        dados = {"aprovacoes": list(vagas) or [dados_da_vaga()]}
        self.ficticias = DecisoesFicticias.de_dados(dados, AGORA)
        self.aprovadas: list = []
        self.refacoes: list = []
        fontes = FontesDeDecisao(
            repositorio=self.ficticias,
            material=self.ficticias,
            depois_de_aprovar=depois_de_aprovar or self.aprovadas.append,
            pedir_refacao=pedir_refacao or self.refacoes.append,
        )
        aplicacao = criar_app(
            repositorio=RepositorioFicticio.de_dados({}, AGORA),
            relogio=relogio,
            decisoes=fontes,
        )
        self.cliente = TestClient(aplicacao, base_url=ORIGEM)
        pagina = self.cliente.get("/aprovacoes").text
        self.token = {CABECALHO: re.search(rf'"{CABECALHO}": "([^"]+)"', pagina).group(1)}

    def hash_atual(self, vaga: int = VAGA) -> str:
        return self.ficticias.vaga(vaga).versoes[-1].hash_pdf.hex()

    def versao_atual(self, vaga: int = VAGA) -> int:
        return self.ficticias.vaga(vaga).versoes[-1].id

    def campos_de_aprovacao(self, **mudancas) -> dict:
        base = {
            "versao_id": str(self.versao_atual()),
            "hash_pdf": self.hash_atual(),
            "confirmo": "sim",
        }
        return base | mudancas

    def enviar(self, acao: str, campos: dict, vaga: int = VAGA, cabecalhos=None):
        return self.cliente.post(
            f"/aprovacoes/{vaga}/{acao}",
            data=campos,
            headers=self.token if cabecalhos is None else cabecalhos,
        )

    def aprovar(self, **mudancas):
        return self.enviar("aprovar", self.campos_de_aprovacao(**mudancas))

    def com_motivo(self, acao: str, motivo: str, **mudancas):
        campos = {
            "versao_id": str(self.versao_atual()),
            "motivo": motivo,
            "confirmo": "sim",
        } | mudancas
        return self.enviar(acao, campos)

    def estado(self, vaga: int = VAGA) -> str:
        return self.ficticias.vaga(vaga).estado
