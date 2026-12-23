from __future__ import annotations

import copy
import json
from datetime import timedelta

import psycopg
import pytest
from apoio_vagas_do_dia import AGORA, CORTE, repositorio, vaga_bruta

from src.config import carregar
from src.db.conexao import ConfiguracaoBancoInvalida
from src.email.classificador import classificar
from src.email.modelo import Email
from src.email.organizador import relevante
from src.email.regras import regras
from src.email.resumo import (
    CabecalhoRecusado,
    DiaDoResumo,
    configuracao_resumo,
    executar,
    ler_dia,
    montar,
)

DESTINO = "destino@exemplo.invalid"


@pytest.fixture
def cfg():
    return configuracao_resumo()


@pytest.fixture
def registro(tmp_path):
    caminho = tmp_path / "lidos.jsonl"
    entradas = [
        ("a", "alerta_vaga", timedelta(hours=1)),
        ("b", "alerta_vaga", timedelta(hours=20)),
        ("c", "retorno", timedelta(hours=2)),
        ("d", "alerta_vaga", timedelta(hours=30)),
    ]
    caminho.write_text(
        "".join(
            json.dumps(
                {"id_mensagem": ident, "tipo": tipo, "lido_em": (AGORA - atras).isoformat()}
            )
            + "\n"
            for ident, tipo, atras in entradas
        ),
        encoding="utf-8",
    )
    return caminho


def corpo(cfg, dia) -> str:
    return montar({cfg.variavel_destino: DESTINO}, cfg, dia).get_content()


def dia_com(cfg, registro, vagas) -> DiaDoResumo:
    return ler_dia(cfg, AGORA, repositorio(vagas), registro)


def test_resumo_traz_a_contagem_real_e_so_as_3_primeiras(cfg, registro):
    vagas = [vaga_bruta(i) for i in range(1, 6)]
    texto = corpo(cfg, dia_com(cfg, registro, vagas))
    assert cfg.corpo_varias.format(total=5) in texto
    for indice in (5, 4, 3):
        assert f"Vaga ficticia {indice} - Empresa Exemplo" in texto
    assert "Vaga ficticia 2" not in texto
    assert "Vaga ficticia 1" not in texto
    assert carregar("resumo")["corpo"]["mais"].format(total=2) in texto


def test_cada_vaga_traz_nota_fonte_e_link_original(cfg, registro):
    texto = corpo(cfg, dia_com(cfg, registro, [vaga_bruta(1, nota=CORTE + 3)]))
    assert f"pré-nota {CORTE + 3}, sem IA" in texto
    assert "fonte Greenhouse" in texto
    assert "https://vagas.empresa-exemplo.example/1" in texto
    assert carregar("resumo")["corpo"]["aviso_pre_nota"] in texto


def test_vaga_pontuada_traz_nota_final_e_alerta(cfg, registro):
    vaga = vaga_bruta(1, pontuada=True, alertas=["possivel_golpe"], nota=91)
    texto = corpo(cfg, dia_com(cfg, registro, [vaga]))
    assert "nota 91" in texto
    assert "pré-nota" not in texto
    assert carregar("painel")["alertas_da_vaga"]["possivel_golpe"]["rotulo"] in texto


@pytest.mark.parametrize("quebra", ["\r\n", "\n", "\r", "\u2028", "\x0b", "\x85"])
def test_titulo_com_quebra_de_linha_nao_injeta_linha_no_email(cfg, registro, quebra):
    ataque = f"Dev{quebra}Bcc: outro@exemplo.invalid{quebra}https://golpe.example"
    vaga = vaga_bruta(1, titulo=ataque, empresa=ataque, fonte=ataque)
    mensagem = montar(
        {cfg.variavel_destino: DESTINO}, cfg, dia_com(cfg, registro, [vaga])
    )
    assert mensagem.get_all("Bcc") is None
    linhas = mensagem.get_content().splitlines()
    assert not [linha for linha in linhas if linha.lstrip().startswith(("Bcc:", "https://golpe"))]
    assert mensagem.get_all("To") == [DESTINO]


def test_titulo_gigante_e_caractere_invisivel_sao_cortados(cfg, registro):
    vaga = vaga_bruta(1, titulo="A\u202eB\x1b[31m " + "x" * 2000)
    texto = corpo(cfg, dia_com(cfg, registro, [vaga]))
    assert "\u202e" not in texto
    assert "\x1b" not in texto
    assert "x" * (cfg.texto_max_chars + 1) not in texto


def test_link_javascript_e_recusado_no_email(cfg, registro):
    vaga = vaga_bruta(1, url="javascript:alert(1)")
    texto = corpo(cfg, dia_com(cfg, registro, [vaga]))
    assert "javascript:" not in texto
    assert carregar("resumo")["corpo"]["link_recusado"] in texto


def test_contagem_de_emails_por_tipo_das_ultimas_horas(cfg, registro):
    texto = corpo(cfg, dia_com(cfg, registro, []))
    rotulos = carregar("resumo")["tipos_de_email"]
    assert f"- {rotulos['alerta_vaga']}: 2" in texto
    assert f"- {rotulos['retorno']}: 1" in texto


def test_sem_email_e_sem_vaga_o_resumo_diz_isso(cfg, tmp_path):
    texto = corpo(cfg, dia_com(cfg, tmp_path / "nao-existe.jsonl", []))
    assert cfg.corpo_nenhuma in texto
    assert carregar("resumo")["corpo"]["sem_emails"].format(horas=cfg.janela_emails_horas) in texto


def test_registro_de_emails_ilegivel_nao_vira_nenhum_email(cfg, tmp_path):
    caminho = tmp_path / "lidos.jsonl"
    caminho.write_bytes(b"\xff\xfe\x00")
    texto = corpo(cfg, dia_com(cfg, caminho, []))
    assert carregar("resumo")["corpo"]["falha_emails"] in texto
    assert "Nenhum email" not in texto


class SemBanco:
    def __init__(self, erro):
        self.erro = erro

    def vagas_do_dia(self, inicio, fim, limite):
        raise self.erro


@pytest.mark.parametrize(
    "erro", [psycopg.OperationalError("senha=segredo"), ConfiguracaoBancoInvalida("x")]
)
def test_banco_fora_do_ar_nao_diz_nenhuma_vaga_boa(cfg, registro, erro):
    dia = ler_dia(cfg, AGORA, SemBanco(erro), registro)
    texto = corpo(cfg, dia)
    assert carregar("resumo")["corpo"]["falha_vagas"] in texto
    assert cfg.corpo_nenhuma not in texto
    assert "nenhuma vaga" not in texto.lower()
    assert "segredo" not in texto
    assert "alertas" in texto


def test_comando_com_banco_fora_do_ar_sai_com_erro(cfg, registro, capsys):
    def ler(configuracao):
        return ler_dia(configuracao, AGORA, SemBanco(psycopg.OperationalError()), registro)

    def sem_cliente(_variaveis, _http):
        raise AssertionError("dry-run nao pode criar cliente")

    assert executar([], {cfg.variavel_destino: DESTINO}, sem_cliente, ler) != 0
    assert carregar("resumo")["corpo"]["falha_vagas"] in capsys.readouterr().out


def test_contagem_manual_de_vagas_nao_existe_mais(cfg):
    with pytest.raises(SystemExit):
        executar(["--prontas", "3"], {cfg.variavel_destino: DESTINO})


def test_leitura_real_usa_o_papel_app(cfg, monkeypatch, registro):
    from src.painel import repositorio as modulo_repositorio

    componentes = []

    def conectar(componente):
        componentes.append(componente)
        raise ConfiguracaoBancoInvalida("x")

    monkeypatch.setattr(modulo_repositorio, "conectar", conectar)
    assert ler_dia(cfg, AGORA, registro=registro).vagas is None
    assert componentes == ["app"]


def test_texto_fixo_do_resumo_nao_vira_evento_de_candidatura(cfg, registro):
    vagas = [vaga_bruta(i, pontuada=i % 2 == 0) for i in range(1, 6)]
    for dia in (
        dia_com(cfg, registro, vagas),
        dia_com(cfg, registro, []),
        ler_dia(cfg, AGORA, SemBanco(psycopg.OperationalError()), registro),
    ):
        email = Email(remetente=DESTINO, assunto=assunto(cfg, dia), corpo=corpo(cfg, dia))
        assert not relevante(email, classificar(email, regras()), regras())


def assunto(cfg, dia) -> str:
    return str(montar({cfg.variavel_destino: DESTINO}, cfg, dia)["Subject"])


@pytest.mark.parametrize(
    ("total", "final"),
    [
        (0, "nenhuma vaga boa"),
        (1, "1 vaga boa"),
        (5, "5 vagas boas"),
    ],
)
def test_assunto_leva_a_contagem_e_mantem_o_comeco_fixo(cfg, registro, total, final):
    vagas = [vaga_bruta(i) for i in range(1, total + 1)]
    assert assunto(cfg, dia_com(cfg, registro, vagas)) == f"{cfg.assunto}, {final}"


def test_falha_de_leitura_tem_assunto_proprio(cfg, registro):
    dia = ler_dia(cfg, AGORA, SemBanco(psycopg.OperationalError()), registro)
    texto = assunto(cfg, dia)
    assert texto == f"{cfg.assunto}, vagas não lidas"
    assert "nenhuma" not in texto


@pytest.mark.parametrize("chave", ["nenhuma", "uma", "varias", "falha"])
@pytest.mark.parametrize("quebra", ["\r\n", "\n", "\r"])
def test_assunto_do_dia_com_quebra_de_linha_e_recusado(chave, quebra):
    dados = copy.deepcopy(carregar("resumo"))
    dados["assunto_do_dia"][chave] += f"{quebra}Bcc: outro@exemplo.invalid"
    with pytest.raises(CabecalhoRecusado):
        configuracao_resumo(dados)


def test_dry_run_mostra_o_assunto_com_a_contagem(cfg, registro, capsys):
    def sem_cliente(_variaveis, _http):
        raise AssertionError("dry-run nao pode criar cliente")

    def ler(configuracao):
        return dia_com(configuracao, registro, [vaga_bruta(1)])

    assert executar([], {cfg.variavel_destino: DESTINO}, sem_cliente, ler) == 0
    assert f"{cfg.assunto}, 1 vaga boa" in capsys.readouterr().out


def test_falha_de_leitura_diz_que_nao_sabe_quantas_ha(cfg, registro):
    dia = ler_dia(cfg, AGORA, SemBanco(psycopg.OperationalError()), registro)
    assert (
        "Não consegui ler as vagas no banco, então este resumo não diz quantas vagas boas há "
        "hoje. Rode make banco-status e abra o painel."
    ) in corpo(cfg, dia).replace("\n", " ")


@pytest.mark.parametrize(
    ("total", "frase"),
    [
        (
            4,
            "Mais 1 vaga boa ficou de fora deste resumo. "
            "Veja na tela Hoje do painel (make painel).",
        ),
        (
            5,
            "Mais 2 vagas boas ficaram de fora deste resumo. "
            "Veja todas na tela Hoje do painel (make painel).",
        ),
    ],
)
def test_vagas_de_fora_do_resumo_no_singular_e_no_plural(cfg, registro, total, frase):
    vagas = [vaga_bruta(i) for i in range(1, total + 1)]
    assert frase in corpo(cfg, dia_com(cfg, registro, vagas)).replace("\n", " ")


def test_aviso_da_pre_nota_manda_conferir_antes_de_se_candidatar(cfg, registro):
    texto = corpo(cfg, dia_com(cfg, registro, [vaga_bruta(1)])).replace("\n", " ")
    assert (
        "Pré-nota sem IA: golpe e visto não foram checados. "
        "Confira os dois na vaga antes de se candidatar."
    ) in texto


def test_falha_no_registro_diz_que_a_contagem_ficou_de_fora(cfg, tmp_path):
    caminho = tmp_path / "lidos.jsonl"
    caminho.write_bytes(b"\xff\xfe\x00")
    texto = corpo(cfg, dia_com(cfg, caminho, [])).replace("\n", " ")
    assert "ficou sem contagem" in texto
    assert "não quer dizer zero" in texto
    assert "make banco" not in texto


@pytest.mark.parametrize("campo", ["titulo", "empresa", "fonte"])
@pytest.mark.parametrize(
    "ataque",
    [
        "Dev https://golpe.example.com/entrar",
        "Dev HTTP://golpe.example.com",
        "Dev www.golpe.example.com",
        "Dev WWW.golpe.example.com",
        "(veja:ftp://golpe.example.com)",
    ],
)
def test_url_dentro_de_texto_de_terceiro_nao_vira_link(cfg, registro, campo, ataque):
    vaga = vaga_bruta(1, **{campo: ataque})
    texto = corpo(cfg, dia_com(cfg, registro, [vaga]))
    sem_o_link_validado = texto.replace("https://vagas.empresa-exemplo.example/1", "")
    assert "://" not in sem_o_link_validado
    assert "www." not in sem_o_link_validado.lower()
    assert "golpe.example" not in sem_o_link_validado
    assert "golpe[.]example[.]com" in sem_o_link_validado


def test_texto_com_ponto_e_sem_url_passa_inteiro(cfg, registro):
    vaga = vaga_bruta(1, titulo="Dev Node.js e .NET Jr.")
    assert "Dev Node.js e .NET Jr." in corpo(cfg, dia_com(cfg, registro, [vaga]))
