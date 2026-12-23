from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo

import yaml

from src.config import carregar
from src.db.conexao import conectar
from src.triagem.contratos import SEPARADOR_DETALHE
from src.triagem.repositorio import ACAO_PONTUACAO, ENTIDADE

COMPONENTE = "painel"
ESTADO_TRIADA = "triada"

SQL_EVENTOS_DO_DIA = """
SELECT ev.id, v.titulo, e.nome, ev.tipo, ev.remetente, ev.autenticado, ev.fila, ev.recebido_em
FROM pleito.evento_email ev
LEFT JOIN pleito.vaga v ON v.id = ev.vaga_id
LEFT JOIN pleito.empresa e ON e.id = v.empresa_id
WHERE ev.recebido_em >= %s AND ev.recebido_em < %s
ORDER BY ev.recebido_em DESC, ev.id DESC
LIMIT %s
"""
SQL_PENDENCIAS_ABERTAS = """
SELECT p.id, p.categoria, p.detalhe, v.titulo, e.nome, p.criada_em
FROM pleito.pendencia p
JOIN pleito.vaga v ON v.id = p.vaga_id
LEFT JOIN pleito.empresa e ON e.id = v.empresa_id
WHERE p.resolvida_em IS NULL
ORDER BY p.criada_em ASC, p.id ASC
LIMIT %s
"""
SQL_CANDIDATURAS = """
SELECT v.id, v.titulo, e.nome, v.estado::text, u.tipo, u.remetente, u.recebido_em
FROM pleito.vaga v
LEFT JOIN pleito.empresa e ON e.id = v.empresa_id
LEFT JOIN LATERAL (
    SELECT ev.tipo, ev.remetente, ev.recebido_em
    FROM pleito.evento_email ev
    WHERE ev.vaga_id = v.id
    ORDER BY ev.recebido_em DESC, ev.id DESC
    LIMIT 1
) u ON true
WHERE v.estado::text = ANY(%s)
ORDER BY u.recebido_em DESC NULLS LAST, v.id DESC
LIMIT %s
"""
SQL_VAGAS_DO_DIA = """
SELECT v.id, v.titulo, e.nome, COALESCE(e.alvo, false), f.nome, v.url, v.nota, v.estado::text,
       v.senioridade::text, v.modelo::text, v.local, v.pais, a.depois -> 'resultado',
       count(*) OVER ()
FROM pleito.vaga v
JOIN pleito.fonte f ON f.id = v.fonte_id
LEFT JOIN pleito.empresa e ON e.id = v.empresa_id
LEFT JOIN LATERAL (
    SELECT au.depois
    FROM pleito.auditoria au
    WHERE au.entidade = %s AND au.acao = %s AND au.entidade_id = v.id::text
    ORDER BY au.id DESC
    LIMIT 1
) a ON true
WHERE v.coletada_em >= %s AND v.coletada_em < %s
  AND v.estado::text = ANY(%s) AND v.motivo_descarte IS NULL AND v.nota >= %s
ORDER BY v.nota DESC, v.id DESC
LIMIT %s
"""
SQL_DESCARTES_DO_DIA = """
SELECT split_part(v.motivo_descarte, %s, 1) AS codigo, count(*)
FROM pleito.vaga v
WHERE v.motivo_descarte IS NOT NULL AND v.coletada_em >= %s AND v.coletada_em < %s
GROUP BY codigo
ORDER BY count(*) DESC, codigo
"""


def intervalo_do_dia(agora: datetime) -> tuple[datetime, datetime]:
    local = agora.astimezone(ZoneInfo(carregar("painel")["fuso"]))
    inicio = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return inicio, inicio + timedelta(days=1)


def corte_de_vaga_boa() -> int:
    return carregar("limites")["llm"]["pre_nota_minima_para_forte"]


@dataclass(frozen=True, slots=True)
class VagaDoDia:
    id: int
    titulo: str
    empresa: str | None
    alvo: bool
    fonte: str
    url: str
    nota: int
    pontuada: bool
    senioridade: str
    modelo: str
    local: str | None
    pais: str | None
    justificativa: str | None
    alertas: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class VagasDoDia:
    vagas: tuple[VagaDoDia, ...]
    total: int


def _resultado_gravado(resultado: object) -> tuple[str | None, tuple[str, ...]]:
    if not isinstance(resultado, dict):
        return None, ()
    justificativa = resultado.get("justificativa")
    alertas = resultado.get("alertas")
    return (
        justificativa if isinstance(justificativa, str) and justificativa else None,
        tuple(str(a) for a in alertas) if isinstance(alertas, list) else (),
    )


def _vaga_do_banco(linha: tuple) -> VagaDoDia:
    *campos, nota, estado, senioridade, modelo, local, pais, resultado = linha
    id_vaga, titulo, empresa, alvo, fonte, url = campos
    justificativa, alertas = _resultado_gravado(resultado)
    return VagaDoDia(
        id=id_vaga,
        titulo=titulo,
        empresa=empresa,
        alvo=alvo,
        fonte=fonte,
        url=url,
        nota=int(nota),
        pontuada=estado != ESTADO_TRIADA,
        senioridade=senioridade,
        modelo=modelo,
        local=local,
        pais=pais,
        justificativa=justificativa,
        alertas=alertas,
    )


@dataclass(frozen=True, slots=True)
class EventoDoDia:
    id: int
    vaga: str | None
    empresa: str | None
    tipo: str
    remetente: str
    autenticado: bool
    fila: str | None
    recebido_em: datetime


@dataclass(frozen=True, slots=True)
class PendenciaAberta:
    id: int
    categoria: str
    detalhe: str
    vaga: str
    empresa: str | None
    criada_em: datetime


@dataclass(frozen=True, slots=True)
class UltimoEvento:
    tipo: str
    remetente: str
    recebido_em: datetime


@dataclass(frozen=True, slots=True)
class Candidatura:
    id: int
    titulo: str
    empresa: str | None
    estado: str
    ultimo_evento: UltimoEvento | None


class RepositorioLeitura(Protocol):
    def vagas_do_dia(self, inicio: datetime, fim: datetime, limite: int) -> VagasDoDia: ...

    def descartes_do_dia(self, inicio: datetime, fim: datetime) -> dict[str, int]: ...

    def eventos_do_dia(self, inicio: datetime, fim: datetime) -> list[EventoDoDia]: ...

    def pendencias_abertas(self) -> list[PendenciaAberta]: ...

    def candidaturas(self, estados: Sequence[str]) -> list[Candidatura]: ...


class RepositorioBanco:
    def __init__(self, componente: str = COMPONENTE) -> None:
        self._componente = componente

    def _consultar(self, sql: str, parametros: tuple) -> list[tuple]:
        with conectar(self._componente) as conexao:
            conexao.read_only = True
            with conexao.cursor() as cursor:
                cursor.execute(sql, parametros)
                return cursor.fetchall()

    def vagas_do_dia(self, inicio: datetime, fim: datetime, limite: int) -> VagasDoDia:
        parametros = (
            ENTIDADE,
            ACAO_PONTUACAO,
            inicio,
            fim,
            carregar("painel")["estados_vaga_do_dia"],
            corte_de_vaga_boa(),
            limite,
        )
        linhas = self._consultar(SQL_VAGAS_DO_DIA, parametros)
        return VagasDoDia(
            vagas=tuple(_vaga_do_banco(linha[:-1]) for linha in linhas),
            total=linhas[0][-1] if linhas else 0,
        )

    def descartes_do_dia(self, inicio: datetime, fim: datetime) -> dict[str, int]:
        linhas = self._consultar(SQL_DESCARTES_DO_DIA, (SEPARADOR_DETALHE, inicio, fim))
        return {codigo: total for codigo, total in linhas}

    def eventos_do_dia(self, inicio: datetime, fim: datetime) -> list[EventoDoDia]:
        limite = carregar("painel")["limite_eventos_dia"]
        linhas = self._consultar(SQL_EVENTOS_DO_DIA, (inicio, fim, limite))
        return [EventoDoDia(*linha) for linha in linhas]

    def pendencias_abertas(self) -> list[PendenciaAberta]:
        limite = carregar("painel")["limite_pendencias"]
        linhas = self._consultar(SQL_PENDENCIAS_ABERTAS, (limite,))
        return [PendenciaAberta(*linha) for linha in linhas]

    def candidaturas(self, estados: Sequence[str]) -> list[Candidatura]:
        limite = carregar("painel")["limite_candidaturas"]
        linhas = self._consultar(SQL_CANDIDATURAS, (list(estados), limite))
        return [
            Candidatura(
                id=id_vaga,
                titulo=titulo,
                empresa=empresa,
                estado=estado,
                ultimo_evento=UltimoEvento(tipo, remetente, recebido_em) if tipo else None,
            )
            for id_vaga, titulo, empresa, estado, tipo, remetente, recebido_em in linhas
        ]


def _momento(agora: datetime, dias_atras: int, hora: str) -> datetime:
    dia: date = agora.date() - timedelta(days=dias_atras)
    return datetime.combine(dia, time.fromisoformat(hora), tzinfo=agora.tzinfo)


class RepositorioFicticio:
    def __init__(
        self,
        eventos: list[EventoDoDia],
        pendencias: list[PendenciaAberta],
        candidaturas: list[Candidatura],
        vagas: list[tuple[datetime, VagaDoDia]],
        descartes: dict[str, int],
    ) -> None:
        self._vagas = vagas
        self._descartes = descartes
        self._eventos = eventos
        self._pendencias = pendencias
        self._candidaturas = candidaturas

    @classmethod
    def de_dados(cls, dados: dict, agora: datetime) -> RepositorioFicticio:
        eventos = [
            EventoDoDia(
                id=bruto["id"],
                vaga=bruto["vaga"],
                empresa=bruto["empresa"],
                tipo=bruto["tipo"],
                remetente=bruto["remetente"],
                autenticado=bruto["autenticado"],
                fila=bruto["fila"],
                recebido_em=_momento(agora, bruto.get("dias_atras", 0), bruto["hora"]),
            )
            for bruto in dados.get("eventos", [])
        ]
        pendencias = [
            PendenciaAberta(
                id=bruto["id"],
                categoria=bruto["categoria"],
                detalhe=bruto["detalhe"],
                vaga=bruto["vaga"],
                empresa=bruto["empresa"],
                criada_em=_momento(agora, bruto.get("dias_atras", 0), bruto.get("hora", "00:00")),
            )
            for bruto in dados.get("pendencias", [])
        ]
        candidaturas = [
            Candidatura(
                id=bruto["id"],
                titulo=bruto["titulo"],
                empresa=bruto["empresa"],
                estado=bruto["estado"],
                ultimo_evento=_ultimo_evento(bruto["ultimo_evento"], agora),
            )
            for bruto in dados.get("candidaturas", [])
        ]
        vagas = [_vaga_ficticia(bruto, agora) for bruto in dados.get("vagas", [])]
        return cls(eventos, pendencias, candidaturas, vagas, dict(dados.get("descartes", {})))

    @classmethod
    def de_arquivo(cls, caminho: Path, agora: datetime) -> RepositorioFicticio:
        with Path(caminho).open(encoding="utf-8") as arquivo:
            return cls.de_dados(yaml.safe_load(arquivo) or {}, agora)

    def vagas_do_dia(self, inicio: datetime, fim: datetime, limite: int) -> VagasDoDia:
        corte = corte_de_vaga_boa()
        boas = sorted(
            (v for coleta, v in self._vagas if inicio <= coleta < fim and v.nota >= corte),
            key=lambda v: (v.nota, v.id),
            reverse=True,
        )
        return VagasDoDia(vagas=tuple(boas[:limite]), total=len(boas))

    def descartes_do_dia(self, inicio: datetime, fim: datetime) -> dict[str, int]:
        return dict(sorted(self._descartes.items(), key=lambda item: (-item[1], item[0])))

    def eventos_do_dia(self, inicio: datetime, fim: datetime) -> list[EventoDoDia]:
        do_dia = [e for e in self._eventos if inicio <= e.recebido_em < fim]
        return sorted(do_dia, key=lambda e: (e.recebido_em, e.id), reverse=True)

    def resolver_pendencia(self, ident: int) -> None:
        self._pendencias = [p for p in self._pendencias if p.id != ident]

    def pendencias_abertas(self) -> list[PendenciaAberta]:
        return sorted(self._pendencias, key=lambda p: (p.criada_em, p.id))

    def candidaturas(self, estados: Sequence[str]) -> list[Candidatura]:
        escolhidas = [c for c in self._candidaturas if c.estado in estados]
        return sorted(escolhidas, key=_chave_recente, reverse=True)


def _vaga_ficticia(bruto: dict, agora: datetime) -> tuple[datetime, VagaDoDia]:
    campos = {nome: valor for nome, valor in bruto.items() if nome not in ("dias_atras", "hora")}
    campos["alertas"] = tuple(campos["alertas"])
    coleta = _momento(agora, bruto.get("dias_atras", 0), bruto.get("hora", "00:00"))
    return coleta, VagaDoDia(**campos)


def _chave_recente(candidatura: Candidatura) -> tuple[bool, float]:
    ultimo = candidatura.ultimo_evento
    return (ultimo is not None, ultimo.recebido_em.timestamp() if ultimo else 0.0)


def _ultimo_evento(bruto: dict | None, agora: datetime) -> UltimoEvento | None:
    if bruto is None:
        return None
    return UltimoEvento(
        tipo=bruto["tipo"],
        remetente=bruto["remetente"],
        recebido_em=_momento(agora, bruto.get("dias_atras", 0), bruto["hora"]),
    )
