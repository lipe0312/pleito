from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo

import yaml
from psycopg.types.json import Jsonb

from src.calendar.configuracao import ConfiguracaoCalendar
from src.calendar.eventos import CompromissoDoEmail
from src.db.conexao import conectar
from src.email.modelo import Etapa

COMPONENTE = "painel"
ENTIDADE = "evento_calendar"
PEDIR = "pedir_evento_calendar"
CRIAR = "criar_evento_calendar"
INCERTO = "incerto_evento_calendar"
RECUSAR = "recusar_evento_calendar"
SIMULAR = "simular_evento_calendar"
ACOES_DE_ESTADO = (PEDIR, CRIAR, INCERTO, RECUSAR)

COLUNAS = """
SELECT ev.id, ev.vaga_id, v.titulo, e.nome, ev.dominio, ev.autenticado, ev.fila,
       ev.recebido_em, ev.payload -> 'entrevista',
       (SELECT max(novo.recebido_em)
        FROM pleito.evento_email novo
        WHERE novo.vaga_id = ev.vaga_id AND novo.recebido_em > ev.recebido_em)
FROM pleito.evento_email ev
LEFT JOIN pleito.vaga v ON v.id = ev.vaga_id
LEFT JOIN pleito.empresa e ON e.id = v.empresa_id
"""
SQL_LISTAR = f"""{COLUNAS}
WHERE ev.tipo = %s AND ev.recebido_em >= %s
ORDER BY ev.recebido_em DESC, ev.id DESC
LIMIT %s
"""
SQL_UM = f"{COLUNAS} WHERE ev.tipo = %s AND ev.id = %s"
SQL_ACOES = """
SELECT entidade_id, acao, count(*)
FROM pleito.auditoria
WHERE entidade = %s AND entidade_id = ANY(%s) AND acao = ANY(%s)
GROUP BY entidade_id, acao
"""
SQL_REGISTRAR = """
INSERT INTO pleito.auditoria (ator, acao, entidade, entidade_id, depois)
VALUES (%s, %s, %s, %s, %s)
"""


@dataclass(frozen=True, slots=True)
class Registro:
    acao: str
    id_no_calendar: str
    depois: Mapping[str, object]


class RepositorioCompromissos(Protocol):
    def listar(self, desde: datetime) -> list[CompromissoDoEmail]: ...

    def um(self, identificador: int) -> CompromissoDoEmail | None: ...

    def contar_acoes(self, ids: Sequence[str]) -> dict[str, dict[str, int]]: ...

    def registrar(
        self, acao: str, id_no_calendar: str, depois: Mapping[str, object]
    ) -> None: ...


def _agrupar(linhas: Iterable[tuple[str, str, int]]) -> dict[str, dict[str, int]]:
    agrupadas: dict[str, dict[str, int]] = {}
    for identificador, acao, total in linhas:
        agrupadas.setdefault(identificador, {})[acao] = total
    return agrupadas


class CompromissosNoBanco:
    def __init__(self, cfg: ConfiguracaoCalendar) -> None:
        self._cfg = cfg

    def _consultar(self, sql: str, parametros: tuple) -> list[tuple]:
        with conectar(COMPONENTE) as conexao:
            conexao.read_only = True
            with conexao.cursor() as cursor:
                cursor.execute(sql, parametros)
                return cursor.fetchall()

    def listar(self, desde: datetime) -> list[CompromissoDoEmail]:
        parametros = (Etapa.ENTREVISTA.value, desde, self._cfg.limite)
        return [CompromissoDoEmail(*linha) for linha in self._consultar(SQL_LISTAR, parametros)]

    def um(self, identificador: int) -> CompromissoDoEmail | None:
        linhas = self._consultar(SQL_UM, (Etapa.ENTREVISTA.value, identificador))
        return CompromissoDoEmail(*linhas[0]) if linhas else None

    def contar_acoes(self, ids: Sequence[str]) -> dict[str, dict[str, int]]:
        if not ids:
            return {}
        parametros = (ENTIDADE, list(ids), list(ACOES_DE_ESTADO))
        return _agrupar(self._consultar(SQL_ACOES, parametros))

    def registrar(self, acao: str, id_no_calendar: str, depois: Mapping[str, object]) -> None:
        with conectar(COMPONENTE) as conexao, conexao.cursor() as cursor:
            cursor.execute(
                SQL_REGISTRAR,
                (self._cfg.ator, acao, ENTIDADE, id_no_calendar, Jsonb(dict(depois))),
            )


def _entrevista_ficticia(bruto: dict | None, agora: datetime) -> dict | None:
    if bruto is None:
        return None
    zona = ZoneInfo(bruto["fuso"])
    dia = agora.date() + timedelta(days=bruto["dias_a_frente"])

    def momento(hora: str) -> str:
        return datetime.combine(dia, time.fromisoformat(hora), tzinfo=zona).isoformat()

    dados = {
        "inicio": momento(bruto["hora"]),
        "fuso": bruto["fuso"],
        "fuso_presumido": bruto["fuso_presumido"],
    }
    return dados | ({"fim": momento(bruto["hora_fim"])} if "hora_fim" in bruto else {})


class CompromissosEmMemoria:
    def __init__(self, compromissos: list[CompromissoDoEmail]) -> None:
        self._compromissos = compromissos
        self.registros: list[Registro] = []

    @classmethod
    def de_arquivo(cls, caminho: Path, agora: datetime) -> CompromissosEmMemoria:
        with Path(caminho).open(encoding="utf-8") as arquivo:
            brutos = (yaml.safe_load(arquivo) or {}).get("entrevistas", [])
        return cls(
            [
                CompromissoDoEmail(
                    **{
                        **bruto,
                        "recebido_em": agora - timedelta(days=1),
                        "email_mais_novo": agora if bruto.get("email_mais_novo") else None,
                        "entrevista": _entrevista_ficticia(bruto["entrevista"], agora),
                    }
                )
                for bruto in brutos
            ]
        )

    def listar(self, desde: datetime) -> list[CompromissoDoEmail]:
        return [c for c in self._compromissos if c.recebido_em >= desde]

    def um(self, identificador: int) -> CompromissoDoEmail | None:
        return next((c for c in self._compromissos if c.id == identificador), None)

    def contar_acoes(self, ids: Sequence[str]) -> dict[str, dict[str, int]]:
        contagem = Counter(
            (registro.id_no_calendar, registro.acao)
            for registro in self.registros
            if registro.id_no_calendar in ids and registro.acao in ACOES_DE_ESTADO
        )
        return _agrupar((ident, acao, total) for (ident, acao), total in contagem.items())

    def registrar(self, acao: str, id_no_calendar: str, depois: Mapping[str, object]) -> None:
        self.registros.append(Registro(acao, id_no_calendar, dict(depois)))
