from __future__ import annotations

import ast
from contextlib import contextmanager
from pathlib import Path

import pytest

from src.config import carregar
from src.pendencias import aprovacao
from src.pendencias.regra import criar_pendencias_gupy, eh_gupy

CONFIG = carregar("pendencias")
PROIBIDOS = (
    "httpx",
    "requests",
    "urllib.request",
    "http.client",
    "socket",
    "aiohttp",
    "playwright",
    "selenium",
    "webbrowser",
    "subprocess",
    "src.aplicador",
    "src.coletor",
    "src.llm",
    "viabilidade",
)


@pytest.mark.parametrize(
    ("fonte", "url"),
    [
        ("gupy", "https://empresa-exemplo.example/vaga"),
        ("linkedin_alertas", "https://empresa-exemplo.gupy.io/jobs/1"),
        ("greenhouse", "https://gupy.io/jobs/1"),
    ],
)
def test_reconhece_vaga_da_gupy_por_fonte_ou_dominio(fonte, url):
    assert eh_gupy(fonte, url)


@pytest.mark.parametrize(
    "url",
    [
        "https://gupy.io.golpe.example/jobs/1",
        "https://naogupy.io/jobs/1",
        "https://usuario@empresa.gupy.io/jobs/1",
        "javascript:alert(1)//.gupy.io",
        "https://jobs.example/?volta=empresa.gupy.io",
    ],
)
def test_dominio_parecido_nao_e_gupy(url):
    assert not eh_gupy("greenhouse", url)


class CursorFalso:
    def __init__(self, conexao) -> None:
        self.conexao = conexao
        self.linhas: list = []

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        return None

    def execute(self, sql: str, parametros: tuple = ()) -> None:
        self.conexao.comandos.append((" ".join(sql.split()), parametros))
        if "FROM pleito.vaga v" in sql:
            self.linhas = self.conexao.candidatas
        elif "INSERT INTO pleito.pendencia" in sql:
            self.linhas = [(900 + parametros[3],)]
        elif "FROM pleito.aprovacao" in sql:
            vaga_id = parametros[0]
            self.linhas = [] if vaga_id in self.conexao.sem else [(b"h", "pt", None, vaga_id)]
        else:
            self.linhas = []

    def fetchall(self) -> list:
        return self.linhas

    def fetchone(self):
        return self.linhas[0] if self.linhas else None


class ConexaoFalsa:
    def __init__(self, candidatas: list, sem: tuple = ()) -> None:
        self.candidatas = candidatas
        self.sem = sem
        self.comandos: list = []

    def cursor(self) -> CursorFalso:
        return CursorFalso(self)


def test_cria_pendencia_so_para_gupy_com_auditoria_e_sem_mexer_na_vaga():
    conexao = ConexaoFalsa(
        [
            (1, "gupy", "https://empresa.gupy.io/jobs/1"),
            (2, "greenhouse", "https://boards.example/2"),
            (3, "gupy", "https://empresa.gupy.io/jobs/3"),
        ],
        sem=(3,),
    )

    criadas = criar_pendencias_gupy(conexao)

    assert criadas == [901]
    comandos = [sql for sql, _ in conexao.comandos]
    assert sum("INSERT INTO pleito.pendencia" in sql for sql in comandos) == 1
    assert sum("INSERT INTO pleito.auditoria" in sql for sql in comandos) == 1
    assert not any(sql.startswith("UPDATE") for sql in comandos)
    assert not any("FOR NO KEY UPDATE" in sql or "FOR UPDATE" in sql for sql in comandos)
    assert any("ON CONFLICT DO NOTHING" in sql for sql in comandos)


def test_apos_a_aprovacao_cria_pela_conexao_do_painel(monkeypatch):
    conexao = ConexaoFalsa([(5, "gupy", "https://empresa.gupy.io/jobs/5")])
    componentes: list[str] = []

    @contextmanager
    def conectar(componente):
        componentes.append(componente)
        yield conexao

    monkeypatch.setattr(aprovacao, "conectar", conectar)

    assert aprovacao.criar_pendencia_apos_aprovacao(5) == [905]
    assert componentes == ["painel"]
    assert conexao.comandos[0][1] == (5, 5)


def _importados(caminho: Path) -> set[str]:
    nomes: set[str] = set()
    for no in ast.walk(ast.parse(caminho.read_text(encoding="utf-8"))):
        if isinstance(no, ast.Import):
            nomes.update(apelido.name for apelido in no.names)
        elif isinstance(no, ast.ImportFrom) and no.module:
            nomes.add(no.module)
            nomes.update(f"{no.module}.{apelido.name}" for apelido in no.names)
    return nomes


def _arquivo_do_modulo(nome: str) -> Path | None:
    base = Path(*nome.split("."))
    for caminho in (base.with_suffix(".py"), base / "__init__.py"):
        if caminho.is_file():
            return caminho
    return None


def _proibido(nome: str) -> bool:
    return any(nome == p or nome.startswith(f"{p}.") for p in PROIBIDOS)


def test_nenhum_modulo_da_pendencia_alcanca_rede_navegador_ou_aplicador():
    fila = list(Path("src/pendencias").rglob("*.py"))
    vistos: set[Path] = set()
    achados: list[str] = []
    while fila:
        caminho = fila.pop()
        if caminho in vistos:
            continue
        vistos.add(caminho)
        for nome in _importados(caminho):
            if _proibido(nome):
                achados.append(f"{caminho}: {nome}")
            elif nome.startswith("src.") and (alvo := _arquivo_do_modulo(nome)):
                fila.append(alvo)
    diretos = _importados(Path("src/painel/telas_pendencias.py"))
    achados += [f"telas_pendencias: {nome}" for nome in diretos if _proibido(nome)]

    assert vistos
    assert not achados


def test_o_script_de_copiar_nao_faz_requisicao():
    script = Path("src/painel/static/copiar.js").read_text(encoding="utf-8")

    for proibido in ("fetch", "XMLHttpRequest", "sendBeacon", "http", "window.open", "innerHTML"):
        assert proibido not in script


def test_aplicador_nao_existe_para_a_gupy():
    for caminho in Path("src").rglob("*.py"):
        if "aplicador" in caminho.parts:
            assert "gupy" not in caminho.read_text(encoding="utf-8").lower()


def test_categoria_e_dominios_vem_da_configuracao():
    assert CONFIG["categoria"]
    assert CONFIG["fontes"] == ["gupy"]
