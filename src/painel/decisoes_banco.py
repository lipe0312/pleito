from __future__ import annotations

from datetime import datetime

import psycopg
from psycopg.types.json import Jsonb

from src.config import carregar
from src.db.conexao import conectar
from src.painel.decisoes import (
    ACAO_ADIAR,
    ACAO_APROVAR,
    ACAO_REFAZER,
    ACAO_REJEITAR,
    AGUARDANDO,
    APROVADA,
    REJEITADA,
    DecisaoDeVagaRecusada,
    Pedido,
    VagaEmDecisao,
    VagaNaFila,
    Versao,
)
from src.triagem.repositorio import ACAO_PONTUACAO, ENTIDADE

COMPONENTE = "painel"

SQL_FILA = """
SELECT v.id, v.titulo, e.nome, f.nome, v.nota, v.estado::text,
       u.numero, u.familia::text, u.idioma::text, u.agente,
       EXISTS (
           SELECT 1 FROM pleito.aprovacao a
           WHERE a.versao_id = u.id AND a.invalidada_em IS NULL
             AND (a.consumida_em IS NOT NULL OR a.expira_em > now())
       ),
       EXISTS (
           SELECT 1 FROM pleito.auditoria au
           WHERE au.entidade = %s AND au.entidade_id = v.id::text AND au.acao = %s
             AND au.depois ->> 'versao_id' = u.id::text
       )
FROM pleito.vaga v
JOIN pleito.fonte f ON f.id = v.fonte_id
LEFT JOIN pleito.empresa e ON e.id = v.empresa_id
JOIN LATERAL (
    SELECT vc.id, vc.numero, vc.familia, vc.idioma, vc.agente
    FROM pleito.versao_curriculo vc
    WHERE vc.vaga_id = v.id
    ORDER BY vc.numero DESC
    LIMIT 1
) u ON true
WHERE v.estado::text = ANY(%s)
ORDER BY v.nota DESC NULLS LAST, v.id DESC
LIMIT %s
"""
SQL_VAGA = """
SELECT v.id, v.titulo, e.nome, f.nome, v.url, v.nota, v.estado::text, a.depois -> 'resultado'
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
WHERE v.id = %s
"""
SQL_VERSOES = """
SELECT vc.id, vc.numero, vc.familia::text, vc.idioma::text, vc.origem::text, vc.agente,
       vc.hash_pdf, vc.validacao
FROM pleito.versao_curriculo vc
WHERE vc.vaga_id = %s
ORDER BY vc.numero
"""
SQL_PEDIDOS = """
SELECT au.acao, au.depois
FROM pleito.auditoria au
WHERE au.entidade = %s AND au.entidade_id = %s AND au.acao = ANY(%s)
ORDER BY au.id
"""
SQL_PEDIDO_REPETIDO = """
SELECT 1 FROM pleito.auditoria au
WHERE au.entidade = %s AND au.entidade_id = %s AND au.acao = %s
  AND au.depois ->> 'versao_id' = %s AND COALESCE(au.depois ->> 'motivo', '') = %s
LIMIT 1
"""
SQL_APROVACAO_VALIDA = """
SELECT 1 FROM pleito.aprovacao a
WHERE a.vaga_id = %s AND a.versao_id = %s AND a.invalidada_em IS NULL
  AND (a.consumida_em IS NOT NULL OR a.expira_em > now())
LIMIT 1
"""
SQL_TRAVAR_DECISAO = "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))"
SQL_SITUACAO = """
SELECT v.estado::text, u.id, u.hash_pdf
FROM pleito.vaga v
JOIN LATERAL (
    SELECT vc.id, vc.hash_pdf
    FROM pleito.versao_curriculo vc
    WHERE vc.vaga_id = v.id
    ORDER BY vc.numero DESC
    LIMIT 1
) u ON true
WHERE v.id = %s
"""
SQL_APROVAR = """
INSERT INTO pleito.aprovacao (vaga_id, versao_id, hash_aprovado, expira_em)
VALUES (%s, %s, %s, %s)
RETURNING id
"""
SQL_REJEITAR = """
INSERT INTO pleito.rejeicao_vaga (vaga_id, versao_id, motivo)
VALUES (%s, %s, %s)
"""
SQL_AUDITAR = """
INSERT INTO pleito.auditoria (ator, acao, entidade, entidade_id, depois)
VALUES (%s, %s, %s, %s, %s)
"""


def _nota(valor: object) -> int | None:
    return None if valor is None else int(valor)


def _resultado(resultado: object) -> tuple[str | None, tuple[str, ...]]:
    if not isinstance(resultado, dict):
        return None, ()
    justificativa = resultado.get("justificativa")
    alertas = resultado.get("alertas")
    return (
        justificativa if isinstance(justificativa, str) and justificativa else None,
        tuple(str(a) for a in alertas) if isinstance(alertas, list) else (),
    )


def _versao(linha: tuple) -> Versao:
    ident, numero, familia, idioma, origem, agente, hash_pdf, validacao = linha
    return Versao(
        id=ident,
        numero=numero,
        familia=familia,
        idioma=idioma,
        origem=origem,
        agente=agente,
        hash_pdf=bytes(hash_pdf),
        validacao=validacao if isinstance(validacao, dict) else {},
    )


def _pedido(acao: str, depois: object) -> Pedido | None:
    if not isinstance(depois, dict) or not isinstance(depois.get("versao_id"), int):
        return None
    return Pedido(acao, depois["versao_id"], str(depois.get("motivo") or ""))


class RepositorioBancoDecisoes:
    def listar(self) -> list[VagaNaFila]:
        configuracao = carregar("painel")["aprovacao"]
        parametros = (
            ENTIDADE,
            ACAO_ADIAR,
            list(configuracao["estados_na_fila"]),
            configuracao["limite"],
        )
        with conectar(COMPONENTE) as conexao:
            conexao.read_only = True
            with conexao.cursor() as cursor:
                cursor.execute(SQL_FILA, parametros)
                linhas = cursor.fetchall()
        return [
            VagaNaFila(*linha[:4], _nota(linha[4]), *linha[5:]) for linha in linhas
        ]

    def vaga(self, vaga_id: int) -> VagaEmDecisao | None:
        acoes = [ACAO_APROVAR, ACAO_REJEITAR, ACAO_REFAZER, ACAO_ADIAR]
        with conectar(COMPONENTE) as conexao:
            conexao.read_only = True
            with conexao.cursor() as cursor:
                cursor.execute(SQL_VAGA, (ENTIDADE, ACAO_PONTUACAO, vaga_id))
                linha = cursor.fetchone()
                if linha is None:
                    return None
                cursor.execute(SQL_VERSOES, (vaga_id,))
                versoes = tuple(_versao(bruta) for bruta in cursor.fetchall())
                cursor.execute(SQL_PEDIDOS, (ENTIDADE, str(vaga_id), acoes))
                pedidos = tuple(_pedido(*bruto) for bruto in cursor.fetchall())
                aprovacao_valida = False
                if versoes:
                    cursor.execute(SQL_APROVACAO_VALIDA, (vaga_id, versoes[-1].id))
                    aprovacao_valida = cursor.fetchone() is not None
        ident, titulo, empresa, fonte, url, nota, estado, resultado = linha
        justificativa, alertas = _resultado(resultado)
        return VagaEmDecisao(
            id=ident,
            titulo=titulo,
            empresa=empresa,
            fonte=fonte,
            url=url,
            nota=_nota(nota),
            estado=estado,
            justificativa=justificativa,
            alertas=alertas,
            versoes=versoes,
            aprovacao_valida=aprovacao_valida,
            pedidos=tuple(p for p in pedidos if p is not None),
        )

    def aprovar(
        self, vaga_id: int, versao_id: int, hash_pdf: bytes, expira_em: datetime, registro: dict
    ) -> int:
        def escrever(cursor) -> int:
            situacao = self._exigir_situacao(cursor, vaga_id, versao_id, (AGUARDANDO, APROVADA))
            if bytes(situacao[2]) != hash_pdf:
                raise DecisaoDeVagaRecusada("versao_mudou")
            self._exigir_sem_aprovacao(cursor, vaga_id, versao_id)
            cursor.execute(SQL_APROVAR, (vaga_id, versao_id, hash_pdf, expira_em))
            aprovacao_id = cursor.fetchone()[0]
            self._exigir_estado_novo(cursor, vaga_id, APROVADA)
            self._auditar(cursor, vaga_id, ACAO_APROVAR, registro | {"aprovacao_id": aprovacao_id})
            return aprovacao_id

        return self._decidir(vaga_id, escrever)

    def rejeitar(self, vaga_id: int, versao_id: int, motivo: str, registro: dict) -> None:
        def escrever(cursor) -> None:
            self._exigir_situacao(cursor, vaga_id, versao_id, (AGUARDANDO,))
            self._exigir_sem_aprovacao(cursor, vaga_id, versao_id)
            cursor.execute(SQL_REJEITAR, (vaga_id, versao_id, motivo))
            self._exigir_estado_novo(cursor, vaga_id, REJEITADA)
            self._auditar(cursor, vaga_id, ACAO_REJEITAR, registro)

        self._decidir(vaga_id, escrever)

    def registrar(self, vaga_id: int, acao: str, registro: dict) -> bool:
        def escrever(cursor) -> bool:
            repetido = (
                ENTIDADE,
                str(vaga_id),
                acao,
                str(registro["versao_id"]),
                str(registro.get("motivo", "")),
            )
            cursor.execute(SQL_PEDIDO_REPETIDO, repetido)
            if cursor.fetchone() is not None:
                return False
            self._auditar(cursor, vaga_id, acao, registro)
            return True

        return self._decidir(vaga_id, escrever)

    def _decidir(self, vaga_id: int, escrever):
        try:
            with conectar(COMPONENTE) as conexao, conexao.cursor() as cursor:
                cursor.execute(SQL_TRAVAR_DECISAO, (f"{ENTIDADE}:{vaga_id}",))
                return escrever(cursor)
        except (psycopg.errors.CheckViolation, psycopg.errors.UniqueViolation) as erro:
            raise DecisaoDeVagaRecusada("estado_mudou") from erro

    def _exigir_situacao(
        self, cursor, vaga_id: int, versao_id: int, estados: tuple[str, ...]
    ) -> tuple:
        cursor.execute(SQL_SITUACAO, (vaga_id,))
        situacao = cursor.fetchone()
        if situacao is None or situacao[1] != versao_id:
            raise DecisaoDeVagaRecusada("versao_mudou")
        if situacao[0] not in estados:
            raise DecisaoDeVagaRecusada("fora_da_fila")
        return situacao

    def _exigir_sem_aprovacao(self, cursor, vaga_id: int, versao_id: int) -> None:
        cursor.execute(SQL_APROVACAO_VALIDA, (vaga_id, versao_id))
        if cursor.fetchone() is not None:
            raise DecisaoDeVagaRecusada("ja_aprovada")

    def _exigir_estado_novo(self, cursor, vaga_id: int, esperado: str) -> None:
        cursor.execute(SQL_SITUACAO, (vaga_id,))
        situacao = cursor.fetchone()
        if situacao is None or situacao[0] != esperado:
            raise DecisaoDeVagaRecusada("estado_nao_mudou")

    def _auditar(self, cursor, vaga_id: int, acao: str, registro: dict) -> None:
        ator = carregar("painel")["aprovacao"]["ator"]
        cursor.execute(SQL_AUDITAR, (ator, acao, ENTIDADE, str(vaga_id), Jsonb(registro)))
