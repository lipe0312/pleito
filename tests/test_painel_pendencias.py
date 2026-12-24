from __future__ import annotations

import hashlib
import html
import re
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest
from apoio_painel_decisao import Bancada
from apoio_painel_telas import AGORA, FIXTURE, ORIGEM, com_token, relogio
from fastapi.testclient import TestClient

from src.config import carregar
from src.painel import __main__ as principal
from src.painel.app import _fontes_de_decisao, criar_app
from src.painel.decisoes import AprovacaoFeita
from src.painel.ficticio import ConteudoFicticio, CurriculosFicticio
from src.painel.repositorio import RepositorioFicticio
from src.pendencias import aprovacao
from src.pendencias.leitura import (
    MateriaisBanco,
    MateriaisFicticios,
    Material,
    RegistroRecusado,
    Resposta,
)

CONFIG = carregar("pendencias")
AVISOS = carregar("painel")["textos"]["aprovacao"]["avisos"]
TEXTOS = CONFIG["textos"]
PDF = b"%PDF-1.4 ficticio"
ATAQUE = "<script>alert(1)</script>"
VISTA = {"aprovacao_id": "5"}
EM_BRANCO = VISTA | {"motivo": "  "}


class Curriculos:
    def __init__(self, pdf: bytes | None = PDF, erro: Exception | None = None) -> None:
        self._pdf = pdf
        self._erro = erro
        self.pedidos: list[tuple[str, str]] = []

    def curriculos(self) -> list:
        return []

    def pdf(self, tipo: str, ident: str) -> bytes | None:
        self.pedidos.append((tipo, ident))
        if self._erro:
            raise self._erro
        return self._pdf


def _material(**campos) -> Material:
    base = {
        "id": 7,
        "vaga_id": 42,
        "titulo": "Desenvolvedor Backend Junior",
        "empresa": "Empresa Exemplo",
        "url": "https://empresa-exemplo.gupy.io/jobs/42",
        "hash_aprovado": hashlib.sha256(PDF).digest(),
        "aprovacao_id": 5,
        "estado_vaga": "aprovada",
        "tem_candidatura": False,
        "respostas": (Resposta(3, "Pretensao salarial?", "Resposta ficticia\nem duas linhas"),),
    }
    return Material(**(base | campos))


def _cliente(material: Material | None = None, curriculos=None) -> TestClient:
    materiais = MateriaisFicticios([material] if material else [])
    aplicacao = criar_app(
        repositorio=RepositorioFicticio.de_arquivo(FIXTURE, AGORA),
        relogio=relogio,
        curriculos=curriculos or Curriculos(),
        conteudo=ConteudoFicticio.de_arquivo(FIXTURE),
        pendencias=materiais,
    )
    return TestClient(aplicacao, base_url=ORIGEM)


def test_pagina_mostra_link_pdf_e_resposta_para_copiar():
    pagina = _cliente(_material()).get("/pendencias/7").text

    assert 'href="https://empresa-exemplo.gupy.io/jobs/42"' in pagina
    assert 'rel="noopener noreferrer"' in pagina
    assert 'href="/pendencias/7/pdf"' in pagina
    assert "Resposta ficticia\nem duas linhas" in pagina
    assert 'data-copiar="resposta-3"' in pagina
    assert 'id="resposta-3"' in pagina
    assert '<script src="/assets/copiar.js" defer></script>' in pagina


def test_pagina_nao_tem_script_inline_nem_manipulador_e_formulario_so_por_post():
    pagina = _cliente(_material()).get("/pendencias/7").text

    assert not re.search(r"<script(?![^>]*\ssrc=)", pagina)
    assert not re.search(r"\son\w+=", pagina)
    assert " style=" not in pagina
    formularios = re.findall(r"<form[^>]*>", pagina)
    assert formularios
    assert all("hx-post=" in f and "action=" not in f for f in formularios)


def test_script_de_copiar_e_servido_pelo_proprio_painel():
    assert _cliente().get("/assets/copiar.js").status_code == 200


def test_pdf_aprovado_baixa_com_nome_neutro():
    curriculos = Curriculos()

    resposta = _cliente(_material(), curriculos).get("/pendencias/7/pdf")

    assert resposta.status_code == 200
    assert resposta.content == PDF
    assert resposta.headers["content-type"] == "application/pdf"
    assert resposta.headers["content-disposition"] == f'attachment; filename="{CONFIG["pdf"]}"'
    assert curriculos.pedidos == [("vaga", "42")]


def test_hash_diferente_nao_entrega_o_pdf_e_avisa():
    cliente = _cliente(_material(), Curriculos(b"%PDF-1.4 outro"))

    pagina = cliente.get("/pendencias/7").text
    download = cliente.get("/pendencias/7/pdf")

    assert TEXTOS["pdf_diferente"] in html.unescape(pagina)
    assert "/pendencias/7/pdf" not in pagina
    assert download.status_code == 409
    assert b"%PDF" not in download.content


def test_sem_aprovacao_valida_nao_entrega_o_pdf():
    cliente = _cliente(_material(hash_aprovado=None, respostas=()))

    pagina = cliente.get("/pendencias/7").text

    assert TEXTOS["sem_aprovacao"] in html.unescape(pagina)
    assert "/pendencias/7/pdf" not in pagina
    assert cliente.get("/pendencias/7/pdf").status_code == 409


@pytest.mark.parametrize("curriculos", [Curriculos(None), Curriculos(erro=OSError("disco"))])
def test_sem_arquivo_de_pdf_avisa(curriculos):
    cliente = _cliente(_material(), curriculos)

    pagina = cliente.get("/pendencias/7").text

    assert TEXTOS["sem_pdf"] in html.unescape(pagina)
    assert "/pendencias/7/pdf" not in pagina
    assert cliente.get("/pendencias/7/pdf").status_code == 404
    assert "disco" not in pagina


def test_sem_resposta_aprovada_a_tela_diz():
    pagina = _cliente(_material(respostas=())).get("/pendencias/7").text

    assert TEXTOS["sem_respostas"] in html.unescape(pagina)
    assert "data-copiar" not in pagina


def test_texto_externo_sai_escapado():
    material = _material(
        titulo=ATAQUE, empresa=ATAQUE, respostas=(Resposta(1, ATAQUE, ATAQUE),)
    )

    pagina = _cliente(material).get("/pendencias/7").text

    assert ATAQUE not in pagina
    assert "&lt;script&gt;alert(1)" in pagina


@pytest.mark.parametrize("url", ["javascript:alert(1)", "https://a@empresa.gupy.io/jobs/1"])
def test_link_invalido_nao_vira_ancora(url):
    pagina = _cliente(_material(url=url)).get("/pendencias/7").text

    assert url not in pagina
    assert TEXTOS["link_recusado"] in html.unescape(pagina)


def test_pendencia_inexistente_responde_404():
    cliente = _cliente()

    assert cliente.get("/pendencias/99").status_code == 404
    assert cliente.get("/pendencias/99/pdf").status_code == 404


def test_hoje_liga_a_pendencia_da_gupy_ao_material_e_so_ela():
    pagina = _cliente().get("/hoje").text

    assert TEXTOS["rotulo"] in pagina
    assert re.findall(r'href="/pendencias/(\d+)"', pagina) == ["3"]


def test_preview_ficticio_entrega_o_pdf_que_confere():
    curriculos = CurriculosFicticio.de_arquivo(FIXTURE, AGORA)
    cliente = TestClient(
        criar_app(
            repositorio=RepositorioFicticio.de_arquivo(FIXTURE, AGORA),
            relogio=relogio,
            curriculos=curriculos,
            conteudo=ConteudoFicticio.de_arquivo(FIXTURE),
            pendencias=MateriaisFicticios.de_arquivo(FIXTURE, curriculos),
        ),
        base_url=ORIGEM,
    )

    assert cliente.get("/pendencias/3/pdf").status_code == 200
    assert cliente.get("/pendencias/4/pdf").status_code == 409


def _painel(material: Material | None = None, curriculos=None):
    materiais = MateriaisFicticios([material] if material else [])
    aplicacao = criar_app(
        repositorio=RepositorioFicticio.de_arquivo(FIXTURE, AGORA),
        relogio=relogio,
        curriculos=curriculos or Curriculos(),
        conteudo=ConteudoFicticio.de_arquivo(FIXTURE),
        pendencias=materiais,
    )
    return TestClient(aplicacao, base_url=ORIGEM), materiais


def _texto(resposta) -> str:
    return html.unescape(resposta.text)


def test_botoes_dizem_o_efeito_antes_de_confirmar():
    pagina = html.unescape(_painel(_material())[0].get("/pendencias/7").text)

    for chave in ("aplicar_resumo", "aplicar_efeito", "aplicar_confirmar", "descartar_efeito"):
        assert TEXTOS["acoes"][chave] in pagina
    assert 'hx-post="/pendencias/7/aplicada"' in pagina
    assert len(re.findall(r"<details\s*>", pagina)) == 2


def test_sem_pdf_conferido_nao_ha_botao_de_aplicada():
    cliente, _ = _painel(_material(), Curriculos(b"%PDF outro"))

    pagina = cliente.get("/pendencias/7").text

    assert "/pendencias/7/aplicada" not in pagina
    assert "/pendencias/7/descartar" in pagina


@pytest.mark.parametrize("acao", ["aplicada", "descartar"])
def test_post_sem_token_e_recusado(acao):
    cliente, materiais = _painel(_material())

    resposta = cliente.post(f"/pendencias/7/{acao}", data={"motivo": "x"})

    assert resposta.status_code == 403
    assert materiais.aplicadas == []
    assert materiais.descartadas == {}


def test_get_nas_rotas_de_acao_nao_muda_nada():
    cliente, materiais = _painel(_material())

    assert cliente.get("/pendencias/7/aplicada").status_code == 405
    assert cliente.get("/pendencias/7/descartar").status_code == 405
    assert materiais.aplicadas == []


def test_marcar_aplicada_e_clique_duplo_registra_uma_vez():
    cliente, materiais = _painel(_material())
    cabecalhos = com_token(cliente)

    primeira = cliente.post("/pendencias/7/aplicada", headers=cabecalhos, data=VISTA)
    segunda = cliente.post("/pendencias/7/aplicada", headers=cabecalhos, data=VISTA)

    assert primeira.status_code == 200
    assert TEXTOS["acoes"]["aplicada"] in _texto(primeira)
    assert segunda.status_code == 409
    assert TEXTOS["acoes"]["ja_resolvida"] in _texto(segunda)
    assert materiais.aplicadas == [7]


@pytest.mark.parametrize(
    ("campos", "curriculos", "chave"),
    [
        ({"hash_aprovado": None}, None, "sem_aprovacao"),
        ({}, Curriculos(b"%PDF outro"), "pdf_diferente"),
        ({}, Curriculos(None), "sem_pdf"),
        ({}, Curriculos(erro=OSError("disco")), "sem_pdf"),
    ],
)
def test_marcar_aplicada_confere_o_pdf_de_novo_no_servidor(campos, curriculos, chave):
    cliente, materiais = _painel(_material(**campos), curriculos)

    resposta = cliente.post("/pendencias/7/aplicada", headers=com_token(cliente), data=VISTA)

    assert resposta.status_code == 409
    assert TEXTOS[chave] in _texto(resposta)
    assert materiais.aplicadas == []


def test_descartar_exige_motivo_dentro_do_limite():
    cliente, materiais = _painel(_material())
    cabecalhos = com_token(cliente)
    maximo = carregar("painel")["motivo_max_chars"]

    vazio = cliente.post("/pendencias/7/descartar", headers=cabecalhos, data=EM_BRANCO)
    longo = cliente.post(
        "/pendencias/7/descartar", headers=cabecalhos, data=VISTA | {"motivo": "a" * (maximo + 1)}
    )

    assert (vazio.status_code, longo.status_code) == (422, 422)
    assert TEXTOS["acoes"]["motivo_vazio"] in _texto(vazio)
    assert materiais.descartadas == {}


def test_descartar_resolve_uma_vez_sem_marcar_aplicada():
    cliente, materiais = _painel(_material())
    cabecalhos = com_token(cliente)
    dados = VISTA | {"motivo": "vaga fechou"}

    primeira = cliente.post("/pendencias/7/descartar", headers=cabecalhos, data=dados)
    segunda = cliente.post("/pendencias/7/descartar", headers=cabecalhos, data=dados)

    assert primeira.status_code == 200
    assert TEXTOS["acoes"]["descartada"] in _texto(primeira)
    assert segunda.status_code == 409
    assert materiais.descartadas == {7: "vaga fechou"}
    assert materiais.aplicadas == []


class _CursorQueFalha:
    def __init__(self, erro: Exception | None, linha: tuple | None) -> None:
        self.erro = erro
        self.linha = linha
        self.comandos: list[str] = []

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        return None

    def execute(self, sql: str, parametros: tuple) -> None:
        self.comandos.append(" ".join(sql.split()))
        if self.erro:
            raise self.erro

    def fetchone(self):
        return self.linha


def _banco(erro: Exception | None = None, linha: tuple | None = (42,)):
    cursor = _CursorQueFalha(erro, linha)
    componentes: list[str] = []

    class Conexao:
        def cursor(self):
            return cursor

    @contextmanager
    def conectar(componente):
        componentes.append(componente)
        yield Conexao()

    return MateriaisBanco(conectar), cursor, componentes


@pytest.mark.parametrize(
    ("erro", "chave"),
    [
        (psycopg.errors.UniqueViolation("x"), "ja_resolvida"),
        (psycopg.errors.CheckViolation("x"), "recusada"),
        (psycopg.errors.UndefinedTable("x"), "indisponivel"),
        (psycopg.errors.InsufficientPrivilege("x"), "indisponivel"),
        (psycopg.OperationalError("x"), "indisponivel"),
    ],
)
def test_recusa_do_banco_vira_aviso_e_nunca_erro_500(erro, chave):
    materiais, _, _ = _banco(erro)

    with pytest.raises(RegistroRecusado) as recusa:
        materiais.marcar_aplicada(7, 5)

    assert recusa.value.chave == chave


def test_banco_so_insere_a_decisao_com_o_papel_do_painel():
    materiais, cursor, componentes = _banco()

    materiais.marcar_aplicada(7, 5)

    assert componentes == ["painel"]
    assert cursor.comandos == [
        "INSERT INTO pleito.aplicacao_manual (pendencia_id, aprovacao_id) VALUES (%s, %s)"
    ]


def test_descarte_no_banco_resolve_e_audita_sem_tocar_em_aprovacao_ou_vaga():
    materiais, cursor, componentes = _banco()

    materiais.descartar(7, "motivo")

    assert componentes == ["painel"]
    assert cursor.comandos[0].startswith("UPDATE pleito.pendencia SET resolvida_em")
    assert cursor.comandos[1].startswith("INSERT INTO pleito.auditoria")
    assert len(cursor.comandos) == 2


def test_descarte_de_pendencia_ja_resolvida_nao_audita():
    materiais, cursor, _ = _banco(linha=None)

    with pytest.raises(RegistroRecusado):
        materiais.descartar(7, "motivo")

    assert len(cursor.comandos) == 1


@pytest.mark.parametrize("acao", ["aplicada", "descartar"])
def test_formularios_levam_a_aprovacao_mostrada(acao):
    pagina = _painel(_material())[0].get("/pendencias/7").text

    formulario = re.search(rf'<form[^>]*/{acao}".*?</form>', pagina, re.S).group(0)
    assert '<input type="hidden" name="aprovacao_id" value="5">' in formulario


@pytest.mark.parametrize(
    ("acao", "chave"), [("aplicada", "curriculo_mudou"), ("descartar", "descarte_mudou")]
)
def test_aprovacao_trocada_entre_abrir_e_clicar_recusa(acao, chave):
    cliente, materiais = _painel(_material())
    cabecalhos = com_token(cliente)
    cliente.get("/pendencias/7")
    materiais.trocar(_material(aprovacao_id=6))

    resposta = cliente.post(
        f"/pendencias/7/{acao}", headers=cabecalhos, data=VISTA | {"motivo": "x"}
    )

    assert resposta.status_code == 409
    assert TEXTOS["acoes"][chave] in _texto(resposta)
    assert materiais.aplicadas == []
    assert materiais.descartadas == {}


@pytest.mark.parametrize("acao", ["aplicada", "descartar"])
def test_post_sem_a_aprovacao_mostrada_e_recusado(acao):
    cliente, materiais = _painel(_material())

    resposta = cliente.post(
        f"/pendencias/7/{acao}", headers=com_token(cliente), data={"motivo": "x"}
    )

    assert resposta.status_code == 409
    assert materiais.aplicadas == []
    assert materiais.descartadas == {}


@pytest.mark.parametrize(
    ("campos", "chave"),
    [
        ({"estado_vaga": "aguardando_aprovacao"}, "vaga_fora_de_aprovada"),
        ({"tem_candidatura": True, "hash_aprovado": None, "aprovacao_id": None}, "ja_aplicada"),
    ],
)
def test_vaga_que_nao_espera_aplicacao_esconde_o_botao_e_recusa_o_post(campos, chave):
    cliente, materiais = _painel(_material(**campos))

    pagina = html.unescape(cliente.get("/pendencias/7").text)
    resposta = cliente.post("/pendencias/7/aplicada", headers=com_token(cliente), data=VISTA)

    assert "/pendencias/7/aplicada" not in pagina
    assert TEXTOS["acoes"][chave] in pagina
    assert TEXTOS["orientacao_sem_registro"] in pagina
    assert TEXTOS["sem_aprovacao"] not in pagina
    assert resposta.status_code == 409
    assert TEXTOS["acoes"][chave] in _texto(resposta)
    assert materiais.aplicadas == []


@pytest.mark.parametrize("curriculos", [Curriculos(b"%PDF outro"), Curriculos(None)])
def test_orientacao_sem_pdf_conferido_nao_manda_anexar(curriculos):
    pagina = html.unescape(_painel(_material(), curriculos)[0].get("/pendencias/7").text)

    assert TEXTOS["orientacao_sem_pdf"] in pagina
    assert TEXTOS["orientacao"] not in pagina
    assert "anexe o PDF" not in TEXTOS["orientacao_sem_pdf"]


def test_resultado_e_erro_recebem_o_foco():
    cliente, _ = _painel(_material())
    cabecalhos = com_token(cliente)

    vazio = cliente.post("/pendencias/7/descartar", headers=cabecalhos, data=VISTA)
    feito = cliente.post("/pendencias/7/aplicada", headers=cabecalhos, data=VISTA)
    repetido = cliente.post("/pendencias/7/aplicada", headers=cabecalhos, data=VISTA)

    assert re.search(r'<input name="motivo"[^>]*\sautofocus', vazio.text)
    for resposta in (feito, repetido):
        assert re.search(r'<p[^>]*tabindex="-1" autofocus>', resposta.text)
    assert "autofocus" not in _painel(_material())[0].get("/pendencias/7").text


def test_links_da_tela_tem_o_alvo_de_clique_do_pdf():
    pagina = _painel(_material())[0].get("/pendencias/7").text

    assert '<a class="acao" href="/hoje">' in pagina
    assert '<a class="acao" href="https://empresa-exemplo.gupy.io/jobs/42"' in pagina


def test_copiar_outra_resposta_volta_o_rotulo_da_anterior():
    pagina = _painel(_material())[0].get("/pendencias/7").text
    script = Path("src/painel/static/copiar.js").read_text(encoding="utf-8")

    assert f'data-rotulo="{TEXTOS["copiar"]}"' in pagina
    assert "outro.textContent = outro.dataset.rotulo" in script


@pytest.mark.parametrize("acao", ["aplicada", "descartar"])
def test_pendencia_resolvida_some_da_hoje_no_ficticio(acao):
    curriculos = CurriculosFicticio.de_arquivo(FIXTURE, AGORA)
    repositorio = RepositorioFicticio.de_arquivo(FIXTURE, AGORA)
    materiais = MateriaisFicticios.de_arquivo(
        FIXTURE, curriculos, repositorio.resolver_pendencia
    )
    cliente = TestClient(
        criar_app(
            repositorio=repositorio,
            relogio=relogio,
            curriculos=curriculos,
            conteudo=ConteudoFicticio.de_arquivo(FIXTURE),
            pendencias=materiais,
        ),
        base_url=ORIGEM,
    )
    dados = {"aprovacao_id": str(materiais.material(3).aprovacao_id), "motivo": "x"}

    resposta = cliente.post(f"/pendencias/3/{acao}", headers=com_token(cliente), data=dados)

    assert resposta.status_code == 200
    assert 'href="/pendencias/3"' not in cliente.get("/hoje").text


def test_banco_le_a_aprovacao_o_estado_e_a_candidatura():
    linhas = iter(
        [(7, 42, "Titulo", None, "https://x.gupy.io/1", "aprovada", False), (b"h", "pt", None, 5)]
    )

    class Cursor(_CursorQueFalha):
        def fetchone(self):
            return next(linhas)

        def fetchall(self):
            return []

    cursor = Cursor(None, None)

    class Conexao:
        def cursor(self):
            return cursor

    @contextmanager
    def conectar(componente):
        yield Conexao()

    material = MateriaisBanco(conectar).material(7)

    assert (material.aprovacao_id, material.estado_vaga, material.tem_candidatura) == (
        5,
        "aprovada",
        False,
    )
    assert "FROM pleito.candidatura" in cursor.comandos[0]


def test_no_modo_real_aprovar_cria_a_pendencia_da_vaga_aprovada(monkeypatch):
    pedidas: list[int] = []
    monkeypatch.setattr(
        "src.painel.app.criar_pendencia_apos_aprovacao", lambda vaga_id: pedidas.append(vaga_id)
    )
    feita = AprovacaoFeita(42, 1, 5, "ab", AGORA)

    _fontes_de_decisao(False, relogio).depois_de_aprovar(feita)

    assert pedidas == [42]


def test_falha_ao_criar_a_pendencia_avisa_e_nao_desfaz_a_aprovacao(monkeypatch):
    def sem_banco(componente):
        raise psycopg.OperationalError("detalhe interno")

    monkeypatch.setattr(aprovacao, "conectar", sem_banco)
    bancada = Bancada(depois_de_aprovar=_fontes_de_decisao(False, relogio).depois_de_aprovar)

    resposta = bancada.aprovar()

    assert resposta.status_code == 200
    assert bancada.estado() == "aprovada"
    assert AVISOS["passo_seguinte_falhou"] in resposta.text
    assert "detalhe interno" not in resposta.text


def test_aprovar_no_painel_ficticio_nao_toca_no_banco(monkeypatch):
    servidos: list = []
    tocados: list[str] = []

    def proibido(*args, **kwargs):
        tocados.append("banco")
        raise AssertionError("o modo ficticio nao usa banco")

    monkeypatch.setattr(principal.uvicorn, "run", lambda aplicacao, **_: servidos.append(aplicacao))
    monkeypatch.setattr(psycopg, "connect", proibido)
    principal.main(["--ficticio", str(FIXTURE)])
    cliente = TestClient(servidos[0], base_url=ORIGEM)
    cabecalhos = com_token(cliente)
    fila = cliente.get("/aprovacoes").text

    for vaga in re.findall(r'href="/aprovacoes/(\d+)"', fila):
        pagina = cliente.get(f"/aprovacoes/{vaga}").text
        if f'hx-post="/aprovacoes/{vaga}/aprovar"' not in pagina:
            continue
        campos = dict(re.findall(r'type="hidden" name="(\w+)" value="([^"]*)"', pagina))
        resposta = cliente.post(
            f"/aprovacoes/{vaga}/aprovar", headers=cabecalhos, data=campos | {"confirmo": "sim"}
        )
        break
    else:
        pytest.fail("a fixture nao tem vaga aprovavel")

    assert resposta.status_code == 200
    assert AVISOS["passo_seguinte_falhou"] not in resposta.text
    assert tocados == []
