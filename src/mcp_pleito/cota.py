from __future__ import annotations

import fcntl
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from src.mcp_pleito.configuracao import RegrasDaProposta
from src.mcp_pleito.erros import ErroDaFerramenta, Falha


@dataclass(frozen=True, slots=True)
class Tentativa:
    vaga_id: int
    em: datetime


@dataclass(frozen=True, slots=True)
class Reserva:
    tentativa: Tentativa
    restantes: int


def _agora() -> datetime:
    return datetime.now(UTC)


def _tentativa(bruta: dict) -> Tentativa:
    em = datetime.fromisoformat(bruta["em"])
    if em.tzinfo is None:
        raise ValueError("tentativa sem fuso")
    return Tentativa(int(bruta["vaga_id"]), em)


class Cota:
    def __init__(
        self,
        pasta_dados: Path,
        regras: RegrasDaProposta,
        agora: Callable[[], datetime] = _agora,
    ) -> None:
        self._pasta = pasta_dados / regras.pasta
        self._regras = regras
        self._agora = agora
        self._da_vaga = timedelta(days=regras.janela_da_vaga_dias)
        self._da_rodada = timedelta(hours=regras.rodada_horas)

    @contextmanager
    def _travada(self) -> Iterator[None]:
        self._pasta.mkdir(parents=True, exist_ok=True)
        with (self._pasta / self._regras.trava).open("a", encoding="utf-8") as trava:
            fcntl.flock(trava, fcntl.LOCK_EX)
            yield

    def _ler(self) -> list[Tentativa]:
        caminho = self._pasta / self._regras.arquivo
        if not caminho.exists():
            return []
        try:
            brutas = json.loads(caminho.read_text(encoding="utf-8"))
            if not isinstance(brutas, list):
                raise ValueError("contagem fora do formato")
            return [_tentativa(bruta) for bruta in brutas]
        except (OSError, ValueError, KeyError, TypeError):
            raise ErroDaFerramenta(Falha.DADOS_ILEGIVEIS) from None

    def _gravar(self, tentativas: list[Tentativa]) -> None:
        caminho = self._pasta / self._regras.arquivo
        novo = caminho.with_suffix(".novo")
        dados = [{"vaga_id": t.vaga_id, "em": t.em.isoformat()} for t in tentativas]
        novo.write_text(json.dumps(dados), encoding="utf-8")
        novo.replace(caminho)

    def reservar(self, vaga_id: int) -> Reserva:
        with self._travada():
            agora = self._agora()
            desde = agora - max(self._da_vaga, self._da_rodada)
            lidas = self._ler()
            sem_futuro = [Tentativa(t.vaga_id, min(t.em, agora)) for t in lidas]
            if sem_futuro != lidas:
                self._gravar(sem_futuro)
            tentativas = [t for t in sem_futuro if t.em > desde]
            da_vaga = [
                t for t in tentativas if t.vaga_id == vaga_id and t.em > agora - self._da_vaga
            ]
            if len(da_vaga) >= self._regras.tentativas_por_vaga:
                raise ErroDaFerramenta(Falha.LIMITE_DA_VAGA)
            da_rodada = [t for t in tentativas if t.em > agora - self._da_rodada]
            if len(da_rodada) >= self._regras.propostas_por_rodada:
                raise ErroDaFerramenta(Falha.LIMITE_DA_RODADA)
            nova = Tentativa(vaga_id, agora)
            self._gravar([*tentativas, nova])
        return Reserva(nova, self._regras.tentativas_por_vaga - len(da_vaga) - 1)

    def devolver(self, reserva: Reserva) -> None:
        with self._travada():
            tentativas = self._ler()
            if reserva.tentativa in tentativas:
                tentativas.remove(reserva.tentativa)
                self._gravar(tentativas)
