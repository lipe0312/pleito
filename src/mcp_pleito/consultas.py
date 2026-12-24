from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date, datetime

from src.mcp_pleito.fonte import FiltroDeVagas, VagaLida, VagasLidas

COLUNAS = """
    v.id, v.titulo, e.nome, v.local, v.pais, v.senioridade::text, v.modelo::text, v.nota,
    v.estado::text, f.nome, v.url, v.coletada_em
"""
ORIGEM = """
FROM pleito.vaga v
JOIN pleito.fonte f ON f.id = v.fonte_id
LEFT JOIN pleito.empresa e ON e.id = v.empresa_id
"""
ABERTA = """
    v.motivo_descarte IS NULL AND v.nota IS NOT NULL
    AND v.estado::text = ANY(%(estados)s)
    AND f.slug <> ALL(%(fontes_escondidas)s::text[])
    AND v.coletada_em >= now() - make_interval(days => %(dias)s)
"""
SQL_VAGAS = f"""
SELECT {COLUNAS}, count(*) OVER ()
{ORIGEM}
WHERE {ABERTA} AND v.nota >= %(nota_minima)s
ORDER BY v.nota DESC, v.id DESC
LIMIT %(limite)s
"""
SQL_VAGA = f"""
SELECT {COLUNAS}, v.descricao
{ORIGEM}
WHERE {ABERTA} AND v.id = %(vaga_id)s
"""
SQL_MOTIVOS = """
SELECT vaga_id, motivo, alertas FROM pleito.motivo_da_nota WHERE vaga_id = ANY(%s)
"""
SQL_SISTEMA_ATIVO = "SELECT ligada FROM pleito.flag_sistema WHERE chave = %s"
SQL_ABRIR_PENDENCIA = "SELECT pleito.abrir_pendencia_do_agente(%s, %s)"
CHAVE_DO_SISTEMA = "sistema_ativo"

DiaDe = Callable[[datetime], date]


def _motivos(cursor, ids: list[int]) -> dict[int, tuple[str | None, tuple[str, ...]]]:
    cursor.execute(SQL_MOTIVOS, (ids,))
    return {linha[0]: (linha[1], tuple(linha[2] or ())) for linha in cursor.fetchall()}


def _vaga(linha: tuple, motivos: dict, dia_de: DiaDe, descricao: str = "") -> VagaLida:
    justificativa, alertas = motivos.get(linha[0], (None, ()))
    return VagaLida(
        id=linha[0],
        titulo=linha[1],
        empresa=linha[2],
        local=linha[3],
        pais=linha[4],
        senioridade=linha[5],
        modelo=linha[6],
        nota=int(linha[7]),
        estado=linha[8],
        fonte=linha[9],
        url=linha[10],
        coletada_em=dia_de(linha[11]),
        justificativa=justificativa,
        alertas=alertas,
        descricao=descricao,
        pontuada=linha[0] in motivos,
    )


def consultar_vagas(
    conexao,
    filtro: FiltroDeVagas,
    estados: Sequence[str],
    fontes_escondidas: Sequence[str],
    dia_de: DiaDe,
) -> VagasLidas:
    parametros = {
        "estados": list(estados),
        "fontes_escondidas": list(fontes_escondidas),
        "dias": filtro.dias,
        "nota_minima": filtro.nota_minima,
        "limite": filtro.limite,
    }
    with conexao.cursor() as cursor:
        cursor.execute(SQL_VAGAS, parametros)
        linhas = cursor.fetchall()
        motivos = _motivos(cursor, [linha[0] for linha in linhas]) if linhas else {}
    vagas = tuple(_vaga(linha, motivos, dia_de) for linha in linhas)
    return VagasLidas(vagas=vagas, total=linhas[0][-1] if linhas else 0)


def consultar_vaga(
    conexao,
    vaga_id: int,
    dias: int,
    estados: Sequence[str],
    fontes_escondidas: Sequence[str],
    dia_de: DiaDe,
) -> VagaLida | None:
    parametros = {
        "estados": list(estados),
        "fontes_escondidas": list(fontes_escondidas),
        "dias": dias,
        "vaga_id": vaga_id,
    }
    with conexao.cursor() as cursor:
        cursor.execute(SQL_VAGA, parametros)
        linha = cursor.fetchone()
        if linha is None:
            return None
        return _vaga(linha, _motivos(cursor, [vaga_id]), dia_de, linha[-1])


def consultar_sistema_ativo(conexao) -> bool:
    with conexao.cursor() as cursor:
        cursor.execute(SQL_SISTEMA_ATIVO, (CHAVE_DO_SISTEMA,))
        linha = cursor.fetchone()
    return linha is not None and linha[0] is True


def pedir_pendencia(conexao, vaga_id: int, agente: str) -> None:
    with conexao.cursor() as cursor:
        cursor.execute(SQL_ABRIR_PENDENCIA, (vaga_id, agente))
