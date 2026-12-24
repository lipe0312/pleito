from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from psycopg import Connection

from src.db.auditoria import registrar_auditoria

ENTIDADE = "vaga"
ACAO_PEDIR = "pedir_refacao"
ACAO_ATENDIDA = "refacao_atendida"
ACAO_RECUSADA = "refacao_recusada"
ATOR_DO_COMANDO = "refazer_pedidos"

SQL_PENDENTES = """
SELECT p.id, v.id, p.depois ->> 'versao_id', COALESCE(p.depois ->> 'motivo', '')
FROM pleito.auditoria p
JOIN pleito.vaga v ON v.id::text = p.entidade_id
WHERE p.entidade = %(entidade)s AND p.acao = %(pedir)s AND p.ator = %(ator)s
  AND p.depois ->> 'versao_id' ~ '^[0-9]+$'
  AND (%(pedido)s::bigint IS NULL OR p.id = %(pedido)s)
  AND NOT EXISTS (
      SELECT 1 FROM pleito.auditoria r
      WHERE r.entidade = p.entidade AND r.entidade_id = p.entidade_id
        AND r.acao = ANY(%(encerradas)s) AND r.depois ->> 'pedido_id' = p.id::text
  )
ORDER BY p.id
"""
SQL_RESERVAR = "SELECT pg_try_advisory_lock(hashtextextended(%s, 0))"
SQL_LIBERAR = "SELECT pg_advisory_unlock(hashtextextended(%s, 0))"
SQL_SITUACAO = """
SELECT v.estado::text,
       v.motivo_descarte IS NOT NULL,
       EXISTS (
           SELECT 1 FROM pleito.aprovacao a
           WHERE a.versao_id = u.id AND a.invalidada_em IS NULL
             AND (a.consumida_em IS NOT NULL OR a.expira_em > now())
       ),
       u.id, u.familia::text, u.idioma::text
FROM pleito.vaga v
JOIN LATERAL (
    SELECT vc.id, vc.familia, vc.idioma
    FROM pleito.versao_curriculo vc
    WHERE vc.vaga_id = v.id
    ORDER BY vc.numero DESC
    LIMIT 1
) u ON true
WHERE v.id = %s
"""


@dataclass(frozen=True, slots=True)
class PedidoPendente:
    id: int
    vaga_id: int
    versao_id: int
    motivo: str


@dataclass(frozen=True, slots=True)
class SituacaoDaVaga:
    estado: str
    descartada: bool
    aprovada: bool
    ultima_versao_id: int
    familia: str
    idioma: str


class FilaNoBanco:
    def __init__(self, abrir: Callable[[], Connection], ator_do_pedido: str) -> None:
        self._abrir = abrir
        self._ator = ator_do_pedido
        self._reservas: dict[int, Connection] = {}

    def _linhas(self, conexao: Connection, pedido_id: int | None = None) -> list[tuple]:
        parametros = {
            "entidade": ENTIDADE,
            "pedir": ACAO_PEDIR,
            "ator": self._ator,
            "pedido": pedido_id,
            "encerradas": [ACAO_ATENDIDA, ACAO_RECUSADA],
        }
        with conexao.cursor() as cursor:
            cursor.execute(SQL_PENDENTES, parametros)
            return cursor.fetchall()

    def pendentes(self) -> list[PedidoPendente]:
        with self._abrir() as conexao:
            return [
                PedidoPendente(ident, vaga_id, int(versao_id), motivo)
                for ident, vaga_id, versao_id, motivo in self._linhas(conexao)
            ]

    def reservar(self, pedido: PedidoPendente) -> bool:
        conexao = self._abrir()
        conexao.autocommit = True
        with conexao.cursor() as cursor:
            cursor.execute(SQL_RESERVAR, (f"{ACAO_PEDIR}:{pedido.vaga_id}",))
            obtida = cursor.fetchone()[0]
        if not obtida or not self._linhas(conexao, pedido.id):
            conexao.close()
            return False
        self._reservas[pedido.id] = conexao
        return True

    def liberar(self, pedido: PedidoPendente) -> None:
        conexao = self._reservas.pop(pedido.id)
        try:
            with conexao.cursor() as cursor:
                cursor.execute(SQL_LIBERAR, (f"{ACAO_PEDIR}:{pedido.vaga_id}",))
        finally:
            conexao.close()

    def situacao(self, pedido: PedidoPendente) -> SituacaoDaVaga | None:
        with self._abrir() as conexao, conexao.cursor() as cursor:
            cursor.execute(SQL_SITUACAO, (pedido.vaga_id,))
            linha = cursor.fetchone()
        return None if linha is None else SituacaoDaVaga(*linha)

    def encerrar(self, pedido: PedidoPendente, acao: str, detalhe: dict) -> None:
        with self._abrir() as conexao:
            registrar_auditoria(
                conexao,
                ator=ATOR_DO_COMANDO,
                acao=acao,
                entidade=ENTIDADE,
                entidade_id=str(pedido.vaga_id),
                depois={**detalhe, "pedido_id": pedido.id},
            )
