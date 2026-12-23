from __future__ import annotations

import json
import re
from datetime import date, datetime

import httpx

from src.coletor.base import ColetorHttp, inferir_modelo, inferir_senioridade, registrar
from src.coletor.conformidade import DominioNaoPermitido
from src.coletor.contratos import MotivoNoGo, ResultadoColeta, VagaBruta
from src.config import carregar

API = "https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
TAGS = re.compile(r"<[^>]+>")
CAMPOS_DE_TEXTO = ("id_externo", "url", "titulo", "descricao", "local")
FORA_DO_FORMATO = "resposta fora do formato"


class FormatoInesperado(ValueError):
    pass


FALHAS_DE_BOARD = (
    httpx.HTTPError,
    DominioNaoPermitido,
    json.JSONDecodeError,
    UnicodeDecodeError,
    FormatoInesperado,
)


def limpar_html(bruto: str) -> str:
    import html

    return html.unescape(TAGS.sub(" ", bruto or "")).replace("\xa0", " ").strip()


def parse_jobs(payload: dict, board: str, coletor: ColetorHttp) -> list:
    vagas = []
    for job in payload.get("jobs", []):
        descricao = limpar_html(job.get("content", ""))
        titulo = job.get("title", "")
        local = (job.get("location") or {}).get("name", "")
        publicada = None
        bruto_data = job.get("first_published") or job.get("updated_at")
        if bruto_data:
            try:
                publicada = datetime.fromisoformat(bruto_data.replace("Z", "+00:00")).date()
            except ValueError:
                publicada = None
        vaga = coletor._vaga(
            id_externo=str(job.get("id", "")),
            url=job.get("absolute_url", ""),
            titulo=titulo,
            empresa=board,
            descricao=descricao,
            local=local,
            senioridade=inferir_senioridade(f"{titulo} {descricao[:400]}"),
            modelo=inferir_modelo(f"{titulo} {local} {descricao[:800]}"),
            publicada_em=publicada if isinstance(publicada, date) else None,
        )
        if vaga:
            vagas.append(vaga)
    return vagas


def traduzir_board(traduzir, payload, board: str, coletor: ColetorHttp) -> list[VagaBruta]:
    try:
        vagas = traduzir(payload, board, coletor)
    except (AttributeError, KeyError, TypeError) as exc:
        raise FormatoInesperado(FORA_DO_FORMATO) from exc
    if not all(isinstance(getattr(v, c), str) for v in vagas for c in CAMPOS_DE_TEXTO):
        raise FormatoInesperado(FORA_DO_FORMATO)
    return vagas


def percorrer_boards(
    coletor: ColetorHttp,
    resultado: ResultadoColeta,
    boards: list[str],
    api: str,
    traduzir,
    limite: int,
) -> None:
    sem_rede = False
    for board in boards:
        if len(resultado.vagas) >= limite:
            break
        try:
            resposta = coletor._buscar(api.format(board=board))
            resultado.http_status = resposta.status_code
            if resposta.status_code != 200:
                resultado.evidencia[board] = f"status {resposta.status_code}"
                continue
            encontradas = traduzir_board(traduzir, resposta.json(), board, coletor)
        except FALHAS_DE_BOARD as erro:
            sem_rede = sem_rede or isinstance(erro, httpx.HTTPError)
            falhas = resultado.evidencia.setdefault("falhas", {})
            falhas[board] = f"{type(erro).__name__}: {erro}"
            continue
        resultado.evidencia[board] = len(encontradas)
        resultado.vagas.extend(encontradas[: limite - len(resultado.vagas)])
    if not resultado.vagas and not resultado.motivos:
        resultado.motivos.append(
            MotivoNoGo.BLOQUEIO_HTTP if sem_rede else MotivoNoGo.SEM_DADOS
        )


@registrar
class FonteGreenhouse(ColetorHttp):
    slug = "greenhouse"

    def _executar(self, resultado: ResultadoColeta, limite: int) -> None:
        boards = carregar("fontes")["fontes"]["greenhouse"]["boards"]
        if not self._preparar(resultado, API.format(board=boards[0])):
            return
        percorrer_boards(self, resultado, boards, API, parse_jobs, limite)
