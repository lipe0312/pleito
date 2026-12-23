from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

import psycopg

from src.calendar.cliente import Estado, Resultado, criar_evento
from src.calendar.configuracao import (
    ConfiguracaoCalendar,
    configuracao_calendar,
    criacao_ligada,
)
from src.calendar.eventos import (
    CompromissoDoEmail,
    Impedimento,
    Proposta,
    avaliar,
    corpo_do_evento,
    id_do_evento,
)
from src.calendar.repositorio import (
    CRIAR,
    INCERTO,
    PEDIR,
    RECUSAR,
    SIMULAR,
    CompromissosEmMemoria,
    CompromissosNoBanco,
    RepositorioCompromissos,
)
from src.db.conexao import ConfiguracaoBancoInvalida

FALHAS_DE_BANCO = (psycopg.Error, ConfiguracaoBancoInvalida)
SIMULADO = "simulado"
JA_CRIADO = "ja_criado"
SEM_BANCO = "sem_banco"
ACAO_DO_ESTADO = {
    Estado.CRIADO: CRIAR,
    Estado.JA_EXISTIA: CRIAR,
    Estado.INCERTO: INCERTO,
    Estado.NAO_CRIADO: RECUSAR,
}


def estado_das_acoes(contagem: Mapping[str, int]) -> Estado | None:
    if contagem.get(CRIAR):
        return Estado.CRIADO
    sem_resposta = contagem.get(PEDIR, 0) - contagem.get(RECUSAR, 0)
    return Estado.INCERTO if contagem.get(INCERTO) or sem_resposta > 0 else None


@dataclass(frozen=True, slots=True)
class ItemDaAgenda:
    compromisso: CompromissoDoEmail
    avaliacao: Proposta | Impedimento
    estado: Estado | None = None


@dataclass(frozen=True, slots=True)
class Resposta:
    item: ItemDaAgenda
    chave: str


class Agenda:
    def __init__(
        self,
        repositorio: RepositorioCompromissos,
        cfg: ConfiguracaoCalendar,
        ligada: Callable[[], bool],
        criar: Callable[[Mapping[str, object]], Resultado],
    ) -> None:
        self.cfg = cfg
        self.ligada = ligada
        self._repositorio = repositorio
        self._criar = criar

    @classmethod
    def do_banco(cls) -> Agenda:
        cfg = configuracao_calendar()
        return cls(
            CompromissosNoBanco(cfg),
            cfg,
            ligada=lambda: criacao_ligada(os.environ, cfg),
            criar=lambda corpo: criar_evento(corpo, cfg),
        )

    @classmethod
    def ficticia(cls, repositorio: CompromissosEmMemoria | None = None) -> Agenda:
        return cls(
            repositorio or CompromissosEmMemoria([]),
            configuracao_calendar(),
            ligada=lambda: False,
            criar=lambda _corpo: Resultado(Estado.NAO_CRIADO, "trava"),
        )

    def itens(self, agora: datetime) -> list[ItemDaAgenda]:
        desde = agora - timedelta(days=self.cfg.janela_dias)
        return self._com_estado(self._repositorio.listar(desde), agora)

    def _com_estado(
        self, compromissos: list[CompromissoDoEmail], agora: datetime
    ) -> list[ItemDaAgenda]:
        avaliados = [(c, avaliar(c, agora, self.cfg)) for c in compromissos]
        ids = {
            c.id: id_do_evento(c.vaga_id, a.inicio, self.cfg)
            for c, a in avaliados
            if isinstance(a, Proposta)
        }
        acoes = self._repositorio.contar_acoes(sorted(set(ids.values())))
        return [
            ItemDaAgenda(c, a, estado_das_acoes(acoes.get(ids.get(c.id, ""), {})))
            for c, a in avaliados
        ]

    def clicar(self, identificador: int, agora: datetime) -> Resposta | None:
        compromisso = self._repositorio.um(identificador)
        if compromisso is None:
            return None
        item = self._com_estado([compromisso], agora)[0]
        proposta = item.avaliacao
        if isinstance(proposta, Impedimento):
            return Resposta(item, proposta.value)
        if item.estado is Estado.CRIADO:
            return Resposta(item, JA_CRIADO)
        corpo = corpo_do_evento(compromisso, proposta, self.cfg)
        registro = {
            "evento_email_id": compromisso.id,
            "vaga_id": compromisso.vaga_id,
            "inicio": proposta.inicio.isoformat(),
            "fim": proposta.fim.isoformat(),
        }
        ligada = self.ligada()
        try:
            self._repositorio.registrar(PEDIR if ligada else SIMULAR, corpo["id"], registro)
        except FALHAS_DE_BANCO:
            return Resposta(item, SEM_BANCO)
        if not ligada:
            return Resposta(item, SIMULADO)
        return self._criar_e_registrar(item, corpo, registro)

    def _criar_e_registrar(
        self, item: ItemDaAgenda, corpo: dict[str, object], registro: dict[str, object]
    ) -> Resposta:
        resultado = self._criar(corpo)
        acao = ACAO_DO_ESTADO[resultado.estado]
        depois = registro | ({"motivo": resultado.motivo} if resultado.motivo else {})
        try:
            self._repositorio.registrar(acao, corpo["id"], depois)
            contagem = self._repositorio.contar_acoes([corpo["id"]]).get(corpo["id"], {})
            estado = estado_das_acoes(contagem)
        except FALHAS_DE_BANCO:
            estado = estado_das_acoes({acao: 1}) or item.estado
        final = ItemDaAgenda(item.compromisso, item.avaliacao, estado)
        return Resposta(final, resultado.motivo or resultado.estado.value)
