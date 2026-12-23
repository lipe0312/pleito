from __future__ import annotations

import html
import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from apoio_vagas_do_dia import AGORA, CORTE, repositorio, vaga_bruta
from fastapi.testclient import TestClient

from src.config import carregar
from src.db.conexao import ConfiguracaoBancoInvalida
from src.painel import repositorio as modulo_repositorio
from src.painel.app import criar_app
from src.painel.links import dominio_do_link
from src.painel.repositorio import RepositorioBanco, RepositorioFicticio, intervalo_do_dia
from src.triagem.contratos import Motivo

CONFIG = carregar("painel")
TEXTOS = CONFIG["textos"]["hoje"]
ORIGEM = f"http://127.0.0.1:{CONFIG['porta']}"
FIXTURE = Path("tests/fixtures/painel_ficticio.yaml")


def hoje(fonte) -> str:
    cliente = TestClient(criar_app(repositorio=fonte, relogio=lambda: AGORA), base_url=ORIGEM)
    resposta = cliente.get("/hoje")
    assert resposta.status_code == 200
    return resposta.text


def linhas_de_vaga(texto: str) -> list[str]:
    return re.findall(r'<li class="item item--vaga.*?</li>', texto, re.DOTALL)


def test_fixture_com_3_vagas_e_40_descartes_mostra_3_linhas_e_o_agregado():
    fonte = RepositorioFicticio.de_arquivo(FIXTURE, AGORA)
    descartes = fonte.descartes_do_dia(*intervalo_do_dia(AGORA))
    assert sum(descartes.values()) == 40
    texto = hoje(fonte)
    assert len(linhas_de_vaga(texto)) == 3
    linhas = re.findall(r'<li class="item item--descarte".*?</li>', texto, re.DOTALL)
    assert len(linhas) == len(descartes)
    for codigo, total in descartes.items():
        rotulo = CONFIG["motivos_descarte"][codigo]
        assert any(rotulo in linha and f">{total}<" in linha for linha in linhas)
    assert f'<span class="contagem">{sum(descartes.values())}</span>' in texto


def test_vaga_mostra_titulo_empresa_fonte_link_original_e_nota():
    texto = hoje(repositorio([vaga_bruta(1, nota=88)]))
    linha = linhas_de_vaga(texto)[0]
    assert "Vaga ficticia 1" in linha
    assert "Empresa Exemplo" in linha
    assert TEXTOS["fonte"].format(fonte="Greenhouse") in linha
    assert 'href="https://vagas.empresa-exemplo.example/1"' in linha
    assert 'rel="noopener noreferrer"' in linha
    assert TEXTOS["ver_vaga"].format(dominio="vagas.empresa-exemplo.example") in linha
    assert ">88<" in linha


def test_vagas_saem_por_nota_da_maior_para_a_menor():
    texto = hoje(repositorio([vaga_bruta(1), vaga_bruta(9), vaga_bruta(5)]))
    posicoes = [texto.index(f"Vaga ficticia {i}<") for i in (9, 5, 1)]
    assert posicoes == sorted(posicoes)


def test_abaixo_do_corte_e_coletada_ontem_ficam_de_fora():
    texto = hoje(
        repositorio(
            [
                vaga_bruta(1, titulo="No corte", nota=CORTE),
                vaga_bruta(2, titulo="Abaixo do corte", nota=CORTE - 1, pontuada=True),
                vaga_bruta(3, titulo="De ontem", dias_atras=1),
            ]
        )
    )
    assert "No corte" in texto
    assert "Abaixo do corte" not in texto
    assert "De ontem" not in texto


def test_vaga_so_triada_diz_pre_nota_sem_ia_e_nao_inventa_motivo():
    linha = linhas_de_vaga(hoje(repositorio([vaga_bruta(1)])))[0]
    assert TEXTOS["nota_pre"] in linha
    assert TEXTOS["motivo_pre_nota"] in linha
    assert "selo--" not in linha


def test_vaga_pontuada_mostra_o_motivo_gravado_e_os_alertas():
    vaga = vaga_bruta(
        1,
        pontuada=True,
        justificativa="Cobre Python e SQL do anuncio.",
        alertas=["possivel_golpe", "exige_visto", "senioridade_acima"],
    )
    linha = linhas_de_vaga(hoje(repositorio([vaga])))[0]
    assert "Cobre Python e SQL do anuncio." in linha
    assert TEXTOS["motivo_pre_nota"] not in linha
    assert TEXTOS["nota_pre"] not in linha
    for alerta in vaga["alertas"]:
        assert CONFIG["alertas_da_vaga"][alerta]["rotulo"] in linha
    assert "item--erro" in linha


def test_vaga_pontuada_sem_registro_de_motivo_diz_que_nao_ha_motivo():
    linha = linhas_de_vaga(hoje(repositorio([vaga_bruta(1, pontuada=True)])))[0]
    assert TEXTOS["sem_motivo"] in linha
    assert TEXTOS["nota_final"] in linha


def test_dia_sem_vaga_boa_diz_isso_com_o_corte():
    texto = hoje(repositorio())
    assert TEXTOS["sem_vagas"].format(corte=CORTE) in texto
    assert TEXTOS["sem_descartes"] in texto


def test_lista_e_curta_e_diz_quantas_ficaram_de_fora():
    limite = CONFIG["limite_vagas_dia"]
    total = limite + 4
    texto = hoje(repositorio([vaga_bruta(i) for i in range(1, total + 1)]))
    assert len(linhas_de_vaga(texto)) == limite
    assert TEXTOS["mais_vagas"].format(mostradas=limite, total=total) in texto
    assert f'<span class="contagem">{total}</span>' in texto


def test_titulo_empresa_fonte_e_motivo_com_script_saem_escapados():
    ataque = "<script>alert('x')</script>"
    vaga = vaga_bruta(
        1,
        titulo=ataque,
        empresa=ataque,
        fonte=ataque,
        local=ataque,
        pontuada=True,
        justificativa=ataque,
    )
    texto = hoje(repositorio([vaga], {ataque: 2}))
    assert "<script>alert" not in texto
    assert texto.count(html.escape(ataque, quote=True)) >= 5


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "JavaScript:alert(1)",
        "java\nscript:alert(1)",
        " javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "vbscript:msgbox",
        "file:///etc/passwd",
        "//sem-esquema.example/x",
        "https://",
        "https://usuario@golpe.example/x",
        "https://boa.example\\@golpe.example/x",
        "https://exemplo.example/a b",
        "https://[invalido/x",
        "https://exemplo.example:porta/x",
        "",
    ],
)
def test_link_fora_do_formato_web_e_recusado(url):
    assert dominio_do_link(url, CONFIG["link_de_vaga"]["esquemas"]) is None
    linha = linhas_de_vaga(hoje(repositorio([vaga_bruta(1, url=url)])))[0]
    assert "<a " not in linha
    assert "href" not in linha
    assert TEXTOS["link_recusado"] in linha


def test_link_web_e_aceito_com_o_dominio_de_verdade():
    esquemas = CONFIG["link_de_vaga"]["esquemas"]
    assert dominio_do_link("https://a.example/x?y=1&z=2", esquemas) == "a.example"
    assert dominio_do_link("http://b.example", esquemas) == "b.example"


def test_todo_motivo_de_descarte_e_todo_alerta_tem_rotulo():
    for motivo in Motivo:
        assert CONFIG["motivos_descarte"][motivo.value]
    for alerta in carregar("triagem")["pontuacao_final"]["alertas"]:
        assert CONFIG["alertas_da_vaga"][alerta]["rotulo"]


def test_intervalo_do_dia_usa_o_fuso_do_painel():
    inicio, fim = intervalo_do_dia(AGORA.astimezone(AGORA.tzinfo))
    assert (inicio.hour, inicio.minute, inicio.date()) == (0, 0, AGORA.date())
    assert fim - inicio == timedelta(days=1)


class Cursor:
    def __init__(self, conexao):
        self.conexao = conexao

    def __enter__(self):
        return self

    def __exit__(self, *erro):
        return False

    def execute(self, sql, parametros=None):
        self.conexao.consultas.append((sql, parametros))
        self.ultima = sql

    def fetchall(self):
        if "split_part" in self.ultima:
            return [("senioridade_recusada", 40)]
        return self.conexao.linhas


class Conexao:
    def __init__(self, linhas):
        self.linhas = linhas
        self.consultas = []
        self.read_only = False

    def __enter__(self):
        return self

    def __exit__(self, *erro):
        return False

    def cursor(self):
        return Cursor(self)


def linha_do_banco(estado="triada", resultado=None):
    return (
        7,
        "Vaga do banco",
        None,
        False,
        "Greenhouse",
        "https://vagas.empresa-exemplo.example/7",
        Decimal("81.0"),
        estado,
        "junior",
        "hibrido",
        "Salvador",
        "BR",
        resultado,
        12,
    )


def ligar(monkeypatch, linhas):
    abertas = []

    def conectar(componente):
        conexao = Conexao(linhas)
        abertas.append((componente, conexao))
        return conexao

    monkeypatch.setattr(modulo_repositorio, "conectar", conectar)
    return abertas


@pytest.mark.parametrize("componente", ["painel", "app"])
def test_banco_le_so_com_select_em_conexao_de_leitura_e_com_o_papel_pedido(
    monkeypatch, componente
):
    abertas = ligar(monkeypatch, [linha_do_banco()])
    fonte = RepositorioBanco() if componente == "painel" else RepositorioBanco("app")
    do_dia = fonte.vagas_do_dia(*intervalo_do_dia(AGORA), 3)
    descartes = fonte.descartes_do_dia(*intervalo_do_dia(AGORA))
    assert do_dia.total == 12
    assert do_dia.vagas[0].nota == 81
    assert not do_dia.vagas[0].pontuada
    assert descartes == {"senioridade_recusada": 40}
    assert {nome for nome, _ in abertas} == {componente}
    for _, conexao in abertas:
        assert conexao.read_only
        for sql, _ in conexao.consultas:
            assert sql.lstrip().startswith("SELECT")
            assert not re.search(r"\b(INSERT|UPDATE|DELETE|TRUNCATE|DROP|ALTER|GRANT)\b", sql)
            assert all(t.startswith("pleito.") for t in re.findall(r"\bFROM\s+([a-z_.]+)", sql))
            assert "coletada_em" in sql
    assert CORTE in abertas[0][1].consultas[0][1]


def test_banco_le_justificativa_e_alertas_da_auditoria(monkeypatch):
    resultado = {"justificativa": "Motivo gravado", "alertas": ["exige_visto"]}
    ligar(monkeypatch, [linha_do_banco("pontuada", resultado)])
    vaga = RepositorioBanco().vagas_do_dia(*intervalo_do_dia(AGORA), 3).vagas[0]
    assert vaga.pontuada
    assert vaga.justificativa == "Motivo gravado"
    assert vaga.alertas == ("exige_visto",)


@pytest.mark.parametrize("resultado", [None, "texto", {"alertas": "exige_visto"}, {}])
def test_registro_de_auditoria_torto_nao_vira_motivo_nem_derruba(monkeypatch, resultado):
    ligar(monkeypatch, [linha_do_banco("pontuada", resultado)])
    vaga = RepositorioBanco().vagas_do_dia(*intervalo_do_dia(AGORA), 3).vagas[0]
    assert vaga.justificativa is None
    assert vaga.alertas == ()


def test_banco_fora_do_ar_usa_o_erro_que_ja_existe(monkeypatch):
    def conectar(componente):
        raise ConfiguracaoBancoInvalida("senha=nao-pode-vazar")

    monkeypatch.setattr(modulo_repositorio, "conectar", conectar)
    cliente = TestClient(criar_app(relogio=lambda: AGORA), base_url=ORIGEM)
    resposta = cliente.get("/hoje")
    assert resposta.status_code == 503
    assert CONFIG["textos"]["erro"]["titulo"] in resposta.text
    assert TEXTOS["sem_vagas"].format(corte=CORTE) not in resposta.text
    assert "nao-pode-vazar" not in resposta.text
