from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import psycopg
import yaml
from psycopg.types.json import Jsonb

from src.config import carregar
from src.db.conexao import ConfiguracaoBancoInvalida, conectar
from src.pendencias.regra import SQL_APROVACAO_VALIDA, SQL_AUDITAR

SQL_MATERIAL = """
SELECT p.id, v.id, v.titulo, e.nome, v.url, v.estado::text,
       EXISTS (SELECT 1 FROM pleito.candidatura c WHERE c.vaga_id = v.id)
FROM pleito.pendencia p
JOIN pleito.vaga v ON v.id = p.vaga_id
LEFT JOIN pleito.empresa e ON e.id = v.empresa_id
WHERE p.id = %s AND p.categoria = %s AND p.resolvida_em IS NULL
"""
SQL_RESPOSTAS = """
SELECT r.id, r.pergunta, r.resposta
FROM pleito.resposta_banco r
WHERE r.aprovada_em IS NOT NULL
  AND r.idioma = %s::pleito.idioma
  AND (r.familia IS NULL OR r.familia = %s::pleito.familia)
ORDER BY r.pergunta_norm, r.id
LIMIT %s
"""
SQL_APLICADA = (
    "INSERT INTO pleito.aplicacao_manual (pendencia_id, aprovacao_id) VALUES (%s, %s)"
)
SQL_DESCARTAR = """
UPDATE pleito.pendencia SET resolvida_em = now()
WHERE id = %s AND categoria = %s AND resolvida_em IS NULL
RETURNING vaga_id
"""
JA_RESOLVIDA = "ja_resolvida"
RECUSADA = "recusada"
INDISPONIVEL = "indisponivel"


class RegistroRecusado(Exception):
    def __init__(self, chave: str) -> None:
        super().__init__(chave)
        self.chave = chave


@dataclass(frozen=True, slots=True)
class Resposta:
    id: int
    pergunta: str
    resposta: str


@dataclass(frozen=True, slots=True)
class Material:
    id: int
    vaga_id: int
    titulo: str
    empresa: str | None
    url: str
    estado_vaga: str
    tem_candidatura: bool
    hash_aprovado: bytes | None
    aprovacao_id: int | None
    respostas: tuple[Resposta, ...]


class RepositorioMateriais(Protocol):
    def material(self, ident: int) -> Material | None: ...

    def marcar_aplicada(self, ident: int, aprovacao_id: int) -> None: ...

    def descartar(self, ident: int, motivo: str) -> None: ...


class MateriaisBanco:
    def __init__(self, conexao_de: Callable = conectar, limite: int | None = None) -> None:
        self._conexao_de = conexao_de
        self._limite = limite

    def material(self, ident: int) -> Material | None:
        configuracao = carregar("pendencias")
        limite = self._limite or configuracao["limite_respostas"]
        with self._conexao_de("painel") as conexao:
            conexao.read_only = True
            with conexao.cursor() as cursor:
                cursor.execute(SQL_MATERIAL, (ident, configuracao["categoria"]))
                linha = cursor.fetchone()
                if linha is None:
                    return None
                cursor.execute(SQL_APROVACAO_VALIDA, (linha[1],))
                marca, idioma, familia, aprovacao_id = cursor.fetchone() or (None, None, None, None)
                respostas: tuple[Resposta, ...] = ()
                if marca is not None:
                    cursor.execute(SQL_RESPOSTAS, (idioma, familia, limite))
                    respostas = tuple(Resposta(*bruta) for bruta in cursor.fetchall())
        return Material(
            *linha,
            hash_aprovado=None if marca is None else bytes(marca),
            aprovacao_id=aprovacao_id,
            respostas=respostas,
        )

    def _escrever(self, comandos: Callable) -> None:
        try:
            with self._conexao_de("painel") as conexao, conexao.cursor() as cursor:
                comandos(cursor)
        except psycopg.errors.UniqueViolation as erro:
            raise RegistroRecusado(JA_RESOLVIDA) from erro
        except psycopg.IntegrityError as erro:
            raise RegistroRecusado(RECUSADA) from erro
        except (psycopg.Error, ConfiguracaoBancoInvalida) as erro:
            raise RegistroRecusado(INDISPONIVEL) from erro

    def marcar_aplicada(self, ident: int, aprovacao_id: int) -> None:
        self._escrever(lambda cursor: cursor.execute(SQL_APLICADA, (ident, aprovacao_id)))

    def descartar(self, ident: int, motivo: str) -> None:
        configuracao = carregar("pendencias")

        def comandos(cursor) -> None:
            cursor.execute(SQL_DESCARTAR, (ident, configuracao["categoria"]))
            linha = cursor.fetchone()
            if linha is None:
                raise RegistroRecusado(JA_RESOLVIDA)
            depois = Jsonb({"vaga_id": linha[0], "motivo": motivo})
            cursor.execute(
                SQL_AUDITAR,
                (carregar("painel")["aprovador"], "descartar_pendencia", str(ident), depois),
            )

        self._escrever(comandos)


class MateriaisFicticios:
    def __init__(
        self, materiais: list[Material], ao_resolver: Callable[[int], None] | None = None
    ) -> None:
        self._ao_resolver = ao_resolver
        self._materiais = {material.id: material for material in materiais}
        self.aplicadas: list[int] = []
        self.descartadas: dict[int, str] = {}

    @classmethod
    def de_arquivo(
        cls, caminho: Path, curriculos, ao_resolver: Callable[[int], None] | None = None
    ) -> MateriaisFicticios:
        with Path(caminho).open(encoding="utf-8") as arquivo:
            dados = yaml.safe_load(arquivo) or {}
        materiais = []
        for bruto in dados.get("materiais_de_pendencia", []):
            pdf = curriculos.pdf("vaga", str(bruto["vaga_id"])) or b""
            if not bruto.get("pdf_confere", True):
                pdf += b"outro"
            materiais.append(
                Material(
                    id=bruto["id"],
                    vaga_id=bruto["vaga_id"],
                    titulo=bruto["titulo"],
                    empresa=bruto["empresa"],
                    url=bruto["url"],
                    estado_vaga="aprovada",
                    tem_candidatura=False,
                    hash_aprovado=hashlib.sha256(pdf).digest(),
                    aprovacao_id=bruto["id"],
                    respostas=tuple(Resposta(**r) for r in bruto.get("respostas", [])),
                )
            )
        return cls(materiais, ao_resolver)

    def material(self, ident: int) -> Material | None:
        return self._materiais.get(ident)

    def trocar(self, material: Material) -> None:
        self._materiais[material.id] = material

    def _resolver(self, ident: int) -> None:
        if self._materiais.pop(ident, None) is None:
            raise RegistroRecusado(JA_RESOLVIDA)
        if self._ao_resolver:
            self._ao_resolver(ident)

    def marcar_aplicada(self, ident: int, aprovacao_id: int) -> None:
        self._resolver(ident)
        self.aplicadas.append(ident)

    def descartar(self, ident: int, motivo: str) -> None:
        self._resolver(ident)
        self.descartadas[ident] = motivo
