from __future__ import annotations

import html
import re
from datetime import UTC, date, datetime, timedelta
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


def test_intervalo_do_dia_converte_o_instante_para_o_fuso_do_painel():
    inicio, fim = intervalo_do_dia(datetime(2026, 11, 6, 1, 0, tzinfo=UTC))
    assert (inicio.date(), inicio.hour, inicio.minute) == (date(2026, 11, 5), 0, 0)
    assert inicio.utcoffset() == timedelta(hours=-3)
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


def bloco_css(seletor: str) -> str:
    css = Path("src/painel/static/painel.css").read_text(encoding="utf-8")
    achado = re.search(rf"(?m)^{re.escape(seletor)} \{{(.*?)\}}", css, re.DOTALL)
    assert achado, seletor
    return achado.group(1)


def contraste(um: str, outro: str) -> float:
    def luz(cor: str) -> float:
        canais = [int(cor[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in canais]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    claro, escuro = sorted((luz(um), luz(outro)), reverse=True)
    return (claro + 0.05) / (escuro + 0.05)


def test_rotulo_dos_descartes_diz_que_sao_das_coletadas_hoje():
    assert TEXTOS["descartes"] == "Descartadas entre as vagas coletadas hoje"
    assert TEXTOS["descartes"] in hoje(repositorio(descartes={"duplicata": 1}))


def test_sem_vaga_boa_so_aponta_os_descartes_quando_ha_descarte():
    frase = "Veja abaixo por que as outras foram descartadas."
    vazio = TEXTOS["sem_vagas"].format(corte=CORTE)
    com = hoje(repositorio(descartes={"duplicata": 1}))
    sem = hoje(repositorio())
    assert f"{vazio} {frase}" in com
    assert vazio in sem
    assert frase not in sem


def test_link_recusado_diz_onde_procurar_a_vaga():
    linha = linhas_de_vaga(hoje(repositorio([vaga_bruta(1, url="javascript:alert(1)")])))[0]
    assert "Procure a vaga pelo nome na fonte indicada." in linha


def test_pre_nota_tem_peso_e_cor_de_apoio_e_a_nota_final_nao():
    pre = linhas_de_vaga(hoje(repositorio([vaga_bruta(1)])))[0]
    final = linhas_de_vaga(hoje(repositorio([vaga_bruta(1, pontuada=True)])))[0]
    assert 'class="nota nota--pre"' in pre
    assert 'class="nota nota--final"' in final
    regra = bloco_css(".nota--pre .nota__valor")
    assert "font-weight: 400" in regra
    assert "color: var(--texto-suave)" in regra


def test_cor_de_apoio_mantem_contraste_nos_dois_temas():
    css = Path("src/painel/static/painel.css").read_text(encoding="utf-8")
    fundos = re.findall(r"--superficie: (#[0-9a-f]{6});", css)
    apoios = re.findall(r"--texto-suave: (#[0-9a-f]{6});", css)
    assert len(fundos) == len(apoios) == 2
    for fundo, apoio in zip(fundos, apoios, strict=True):
        assert contraste(fundo, apoio) >= 4.5


def test_motivo_usa_a_cor_de_texto_principal():
    linha = linhas_de_vaga(hoje(repositorio([vaga_bruta(1)])))[0]
    assert f'<p class="motivo">{TEXTOS["motivo_pre_nota"]}</p>' in linha
    assert "color: var(--texto);" in bloco_css(".motivo")


def test_selo_longo_quebra_dentro_da_tela():
    regra = bloco_css(".selo")
    assert "white-space: normal" in regra
    assert "overflow-wrap: anywhere" in regra
    assert "max-width: 100%" in regra


@pytest.mark.parametrize("campo", ["titulo", "local", "fonte"])
def test_texto_muito_longo_e_cortado_na_tela(campo):
    maximo = CONFIG["texto_max_chars"]
    linha = linhas_de_vaga(hoje(repositorio([vaga_bruta(1, **{campo: "z" * 2000})])))[0]
    assert "z" * (maximo - 1) + "…" in linha
    assert "z" * maximo not in linha


def test_texto_no_limite_nao_e_cortado_e_o_corte_vem_antes_do_escape():
    maximo = CONFIG["texto_max_chars"]
    inteiro = linhas_de_vaga(hoje(repositorio([vaga_bruta(1, titulo="z" * maximo)])))[0]
    assert "z" * maximo in inteiro
    assert "…" not in inteiro
    ataque = "<" * 2000
    linha = linhas_de_vaga(hoje(repositorio([vaga_bruta(1, titulo=ataque)])))[0]
    assert "&lt;" * (maximo - 1) + "…" in linha


ESTADOS_DO_DIA = [
    "triada",
    "pontuada",
    "variante_gerada",
    "aguardando_aprovacao",
    "aprovada",
    "aplicada_aguardando_confirmacao",
    "aplicada_confirmada",
    "aplicada_nao_confirmada",
    "pendente",
    "teste",
    "entrevista",
    "oferta",
]


def test_estados_que_contam_como_vaga_do_dia_moram_no_config():
    assert CONFIG["estados_vaga_do_dia"] == ESTADOS_DO_DIA


def test_consulta_do_dia_usa_a_lista_de_estados_do_config(monkeypatch):
    abertas = ligar(monkeypatch, [])
    RepositorioBanco().vagas_do_dia(*intervalo_do_dia(AGORA), 3)
    assert CONFIG["estados_vaga_do_dia"] in abertas[0][1].consultas[0][1]


@pytest.mark.parametrize("estado", ESTADOS_DO_DIA[1:])
def test_vaga_que_avancou_mantem_nota_final_motivo_e_alerta(monkeypatch, estado):
    resultado = {"justificativa": "Motivo gravado", "alertas": ["possivel_golpe"]}
    abertas = ligar(monkeypatch, [linha_do_banco(estado, resultado)])
    vaga = RepositorioBanco().vagas_do_dia(*intervalo_do_dia(AGORA), 3).vagas[0]
    assert vaga.pontuada
    assert vaga.justificativa == "Motivo gravado"
    assert vaga.alertas == ("possivel_golpe",)
    assert ") a ON true" in abertas[0][1].consultas[0][0]


@pytest.mark.parametrize("estado", ("aguardando_aprovacao", "aprovada"))
def test_vaga_que_avancou_sem_pontuacao_final_continua_pre_nota(monkeypatch, estado):
    ligar(monkeypatch, [linha_do_banco(estado, None)])
    vaga = RepositorioBanco().vagas_do_dia(*intervalo_do_dia(AGORA), 3).vagas[0]
    assert not vaga.pontuada
