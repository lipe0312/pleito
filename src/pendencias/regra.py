from __future__ import annotations

from urllib.parse import urlsplit

from psycopg.types.json import Jsonb

from src.config import carregar
from src.painel.links import dominio_do_link

SQL_APROVACAO_VALIDA = """
SELECT a.hash_aprovado, vc.idioma::text, vc.familia::text, a.id
FROM pleito.aprovacao a
JOIN pleito.versao_curriculo vc ON vc.id = a.versao_id AND vc.vaga_id = a.vaga_id
WHERE a.vaga_id = %s
  AND a.consumida_em IS NULL
  AND a.invalidada_em IS NULL
  AND a.expira_em > now()
  AND a.hash_aprovado = vc.hash_pdf
  AND vc.numero = (
      SELECT max(u.numero) FROM pleito.versao_curriculo u WHERE u.vaga_id = a.vaga_id
  )
ORDER BY a.id DESC
LIMIT 1
"""
SQL_CANDIDATAS = """
SELECT v.id, f.slug, v.url
FROM pleito.vaga v
JOIN pleito.fonte f ON f.id = v.fonte_id
WHERE (%s::bigint IS NULL OR v.id = %s)
  AND v.estado::text = 'aprovada'
  AND NOT EXISTS (SELECT 1 FROM pleito.candidatura c WHERE c.vaga_id = v.id)
ORDER BY v.id
"""
SQL_INSERIR = """
INSERT INTO pleito.pendencia (vaga_id, categoria, detalhe, link)
SELECT a.vaga_id, %s::text, %s::text, %s::text
FROM pleito.aprovacao a
WHERE a.id = %s
  AND NOT EXISTS (
      SELECT 1 FROM pleito.pendencia p
      WHERE p.vaga_id = a.vaga_id
        AND p.categoria = %s
        AND (p.resolvida_em IS NULL OR p.criada_em >= a.criada_em)
  )
ON CONFLICT DO NOTHING
RETURNING id
"""
SQL_AUDITAR = """
INSERT INTO pleito.auditoria (ator, acao, entidade, entidade_id, depois)
VALUES (%s, %s, 'pendencia', %s, %s)
"""


def eh_gupy(fonte: str, url: str) -> bool:
    configuracao = carregar("pendencias")
    if fonte in configuracao["fontes"]:
        return True
    dominio = dominio_do_link(url, carregar("painel")["link_de_vaga"]["esquemas"])
    if dominio is None or urlsplit(url).scheme == "":
        return False
    return any(dominio == d or dominio.endswith(f".{d}") for d in configuracao["dominios"])


def criar_pendencias_gupy(conexao, vaga_id: int | None = None) -> list[int]:
    configuracao = carregar("pendencias")
    categoria = configuracao["categoria"]
    criadas: list[int] = []
    with conexao.cursor() as cursor:
        cursor.execute(SQL_CANDIDATAS, (vaga_id, vaga_id))
        candidatas = cursor.fetchall()
        for ident, fonte, url in candidatas:
            if not eh_gupy(fonte, url):
                continue
            cursor.execute(SQL_APROVACAO_VALIDA, (ident,))
            aprovacao = cursor.fetchone()
            if aprovacao is None:
                continue
            cursor.execute(
                SQL_INSERIR,
                (categoria, configuracao["detalhe"], url, aprovacao[-1], categoria),
            )
            linha = cursor.fetchone()
            if linha is None:
                continue
            cursor.execute(
                SQL_AUDITAR,
                (
                    configuracao["ator"],
                    "criar_pendencia",
                    str(linha[0]),
                    Jsonb({"vaga_id": ident, "categoria": categoria}),
                ),
            )
            criadas.append(linha[0])
    return criadas
