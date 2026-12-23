from __future__ import annotations

import ast
import hashlib
from datetime import timedelta
from pathlib import Path

import pytest
from apoio_painel_decisao import ROTA, VAGA, Bancada, dados_da_vaga
from apoio_painel_telas import AGORA

from src.config import carregar
from src.gerador.configuracao import configuracao_gerador
from src.painel.decisoes_ficticias import DecisoesFicticias

CONFIG = carregar("painel")["aprovacao"]
TEXTOS = carregar("painel")["textos"]["aprovacao"]
REFACOES_MAX = configuracao_gerador().laco.refacoes_max
MOTIVO_MAX = configuracao_gerador().laco.motivo_max_chars


def nada_mudou(bancada: Bancada) -> None:
    assert bancada.ficticias.aprovacoes == []
    assert bancada.ficticias.rejeicoes == []
    assert bancada.ficticias.auditoria == []
    assert bancada.aprovadas == []
    assert bancada.refacoes == []


def test_aprovar_prende_vaga_versao_hash_e_prazo():
    bancada = Bancada()
    versao, hash_visto = bancada.versao_atual(), bancada.hash_atual()

    resposta = bancada.aprovar()

    assert resposta.status_code == 200
    [aprovacao] = bancada.ficticias.aprovacoes
    assert (aprovacao["vaga_id"], aprovacao["versao_id"]) == (VAGA, versao)
    assert aprovacao["hash_aprovado"].hex() == hash_visto
    assert aprovacao["expira_em"] == AGORA + timedelta(hours=CONFIG["validade_horas"])
    assert bancada.estado() == "aprovada"
    [registro] = bancada.ficticias.auditoria
    assert registro["acao"] == "aprovar_vaga"
    assert registro["depois"]["hash_pdf"] == hash_visto
    assert [feita.vaga_id for feita in bancada.aprovadas] == [VAGA]


@pytest.mark.parametrize("acao", ["aprovar", "rejeitar", "refazer", "adiar"])
def test_post_sem_csrf_e_recusado_e_nada_muda(acao):
    bancada = Bancada()
    campos = bancada.campos_de_aprovacao(motivo="motivo ficticio")

    resposta = bancada.enviar(acao, campos, cabecalhos={})

    assert resposta.status_code == 403
    nada_mudou(bancada)


@pytest.mark.parametrize("acao", ["aprovar", "rejeitar", "refazer", "adiar"])
def test_get_nao_muda_nada(acao):
    bancada = Bancada()

    resposta = bancada.cliente.get(
        f"{ROTA}/{acao}", params=bancada.campos_de_aprovacao(motivo="motivo ficticio")
    )

    assert resposta.status_code == 405
    assert bancada.cliente.get(ROTA).status_code == 200
    nada_mudou(bancada)


def test_aprovar_com_hash_diferente_do_pdf_atual_e_recusado():
    bancada = Bancada()
    bancada.ficticias.trocar_pdf(VAGA, b"%PDF-1.4 outro arquivo")

    resposta = bancada.aprovar()

    assert resposta.status_code == 409
    assert TEXTOS["erros"]["pdf_diferente"] in resposta.text
    nada_mudou(bancada)


def test_aprovar_sem_pdf_e_recusado():
    bancada = Bancada(dados_da_vaga(pdf="ausente"))

    assert bancada.aprovar().status_code == 409
    nada_mudou(bancada)


def test_versao_nova_entre_abrir_e_clicar_recusa_e_pede_recarregar():
    bancada = Bancada()
    visto = bancada.campos_de_aprovacao()
    bancada.ficticias.nova_versao(VAGA, ["versao tres"])

    resposta = bancada.enviar("aprovar", visto)

    assert resposta.status_code == 409
    assert TEXTOS["erros"]["versao_mudou"] in resposta.text
    assert f'href="{ROTA}"' in resposta.text
    assert "hx-post" not in resposta.text
    nada_mudou(bancada)


@pytest.mark.parametrize(
    "mudanca",
    [{"versao_id": "71"}, {"versao_id": "abc"}, {"hash_pdf": "0" * 64}, {"hash_pdf": ""}],
)
def test_versao_ou_hash_que_nao_sao_os_da_tela_atual_sao_recusados(mudanca):
    bancada = Bancada()

    assert bancada.aprovar(**mudanca).status_code == 409
    nada_mudou(bancada)


@pytest.mark.parametrize(
    "mudanca",
    [
        {"validacao": {"aprovado": False, "bloqueios": ["V10"], "indicios": []}},
        {"validacao": {"aprovado": True, "bloqueios": ["V10"], "indicios": []}},
        {"violacoes": [{"codigo": "V10", "regra": "tecnologia", "nivel": "bloqueia"}]},
    ],
)
def test_versao_com_bloqueio_nao_e_aprovada_nem_com_post_direto(mudanca):
    bancada = Bancada(dados_da_vaga(**mudanca))

    resposta = bancada.aprovar()

    assert resposta.status_code == 409
    assert TEXTOS["erros"]["com_bloqueio"] in resposta.text
    nada_mudou(bancada)


@pytest.mark.parametrize("mudanca", [{"validacao": {}}, {"violacoes": None}])
def test_versao_sem_validacao_gravada_nao_e_aprovada(mudanca):
    bancada = Bancada(dados_da_vaga(**mudanca))

    resposta = bancada.aprovar()

    assert resposta.status_code == 409
    assert TEXTOS["erros"]["sem_validacao"] in resposta.text
    nada_mudou(bancada)


def test_versao_com_bloqueio_nao_mostra_o_botao_de_aprovar():
    bancada = Bancada(
        dados_da_vaga(
            violacoes=[{"codigo": "V10", "regra": "tecnologia", "nivel": "bloqueia"}]
        )
    )

    pagina = bancada.cliente.get(ROTA).text

    assert f'hx-post="{ROTA}/aprovar"' not in pagina
    assert f'hx-post="{ROTA}/rejeitar"' in pagina
    assert TEXTOS["erros"]["com_bloqueio"] in pagina


def test_indicio_nao_impede_a_aprovacao():
    bancada = Bancada(
        dados_da_vaga(
            violacoes=[{"codigo": "V20", "regra": "pontuacao", "nivel": "indicio"}]
        )
    )

    assert bancada.aprovar().status_code == 200
    assert bancada.estado() == "aprovada"


def test_aprovar_sem_marcar_a_confirmacao_e_recusado():
    bancada = Bancada()

    resposta = bancada.aprovar(confirmo="")

    assert resposta.status_code == 422
    assert TEXTOS["erros"]["sem_confirmacao"] in resposta.text
    assert f'hx-post="{ROTA}/aprovar"' in resposta.text
    nada_mudou(bancada)


@pytest.mark.parametrize(
    "acao, campos",
    [("aprovar", {"confirmo": ""}), ("rejeitar", {"motivo": ""}), ("refazer", {"motivo": ""})],
)
def test_formulario_devolvido_com_erro_nunca_troca_para_uma_versao_que_nao_foi_vista(
    monkeypatch, acao, campos
):
    bancada = Bancada()
    visto = bancada.campos_de_aprovacao(**campos)
    ler = bancada.ficticias.vaga
    leituras = []

    def ler_e_trocar_de_versao(vaga_id):
        lida = ler(vaga_id)
        if not leituras:
            bancada.ficticias.nova_versao(vaga_id, ["versao que chegou no meio"])
        leituras.append(vaga_id)
        return lida

    monkeypatch.setattr(bancada.ficticias, "vaga", ler_e_trocar_de_versao)

    resposta = bancada.enviar(acao, visto)

    recusas = [TEXTOS["erros"][chave] for chave in ("versao_mudou", "pdf_diferente")]
    assert resposta.status_code == 409
    assert any(texto in resposta.text for texto in recusas)
    assert "hx-post" not in resposta.text
    nada_mudou(bancada)


def test_dois_cliques_gravam_uma_aprovacao_so_e_o_segundo_avisa():
    bancada = Bancada()
    campos = bancada.campos_de_aprovacao()

    primeira = bancada.enviar("aprovar", campos)
    segunda = bancada.enviar("aprovar", campos)

    assert (primeira.status_code, segunda.status_code) == (200, 409)
    assert TEXTOS["erros"]["ja_aprovada"] in segunda.text
    assert len(bancada.ficticias.aprovacoes) == 1
    assert len(bancada.aprovadas) == 1


def test_aprovacao_vencida_permite_aprovar_de_novo():
    bancada = Bancada(dados_da_vaga(estado="aprovada"))

    assert TEXTOS["aprovacao_vencida"] in bancada.cliente.get(ROTA).text
    assert bancada.aprovar().status_code == 200
    assert len(bancada.ficticias.aprovacoes) == 1


@pytest.mark.parametrize(
    "estado", ["rejeitada_pelo_filipe", "aplicada_confirmada", "encerrada", "triada"]
)
def test_vaga_fora_da_fila_nao_aceita_decisao(estado):
    bancada = Bancada(dados_da_vaga(estado=estado))

    respostas = [
        bancada.aprovar(),
        bancada.com_motivo("rejeitar", "motivo"),
        bancada.com_motivo("refazer", "motivo"),
        bancada.com_motivo("adiar", ""),
    ]

    assert [r.status_code for r in respostas] == [409] * 4
    nada_mudou(bancada)


def test_vaga_que_nao_existe_recebe_404():
    bancada = Bancada()

    assert bancada.cliente.get("/aprovacoes/999").status_code == 404
    assert bancada.enviar("adiar", {"versao_id": "1"}, vaga=999).status_code == 404


def test_falha_no_passo_depois_de_aprovar_nao_desfaz_a_aprovacao():
    def quebrar(feita):
        raise RuntimeError("detalhe interno")

    bancada = Bancada(depois_de_aprovar=quebrar)

    resposta = bancada.aprovar()

    assert resposta.status_code == 200
    assert bancada.estado() == "aprovada"
    assert len(bancada.ficticias.aprovacoes) == 1
    assert TEXTOS["avisos"]["passo_seguinte_falhou"] in resposta.text
    assert "detalhe interno" not in resposta.text


@pytest.mark.parametrize("acao", ["rejeitar", "refazer"])
@pytest.mark.parametrize("motivo", ["", "   ", "\x00\x01"])
def test_rejeitar_e_refazer_exigem_motivo(acao, motivo):
    bancada = Bancada()

    resposta = bancada.com_motivo(acao, motivo)

    assert resposta.status_code == 422
    assert f'hx-post="{ROTA}/{acao}"' in resposta.text
    nada_mudou(bancada)


@pytest.mark.parametrize("acao", ["rejeitar", "refazer"])
def test_motivo_longo_demais_e_recusado(acao):
    bancada = Bancada()

    assert bancada.com_motivo(acao, "a" * (MOTIVO_MAX + 1)).status_code == 422
    nada_mudou(bancada)


def test_rejeitar_grava_o_motivo_e_tira_a_vaga_da_fila():
    bancada = Bancada()
    versao = bancada.versao_atual()

    resposta = bancada.com_motivo("rejeitar", "  salario\x00 baixo  ")

    assert resposta.status_code == 200
    [rejeicao] = bancada.ficticias.rejeicoes
    assert rejeicao == {"vaga_id": VAGA, "versao_id": versao, "motivo": "salario baixo"}
    assert bancada.estado() == "rejeitada_pelo_filipe"
    [registro] = bancada.ficticias.auditoria
    assert (registro["acao"], registro["depois"]["motivo"]) == ("rejeitar_vaga", "salario baixo")
    assert "Desenvolvedor Backend Ficticio" not in bancada.cliente.get("/aprovacoes").text


def test_rejeitar_depois_de_aprovada_e_recusado():
    bancada = Bancada()
    bancada.aprovar()

    resposta = bancada.com_motivo("rejeitar", "mudei de ideia")

    assert resposta.status_code == 409
    assert bancada.ficticias.rejeicoes == []
    assert bancada.estado() == "aprovada"
    assert f'hx-post="{ROTA}/rejeitar"' not in bancada.cliente.get(ROTA).text


@pytest.mark.parametrize("acao", ["rejeitar", "refazer", "adiar"])
def test_decisao_sobre_versao_antiga_e_recusada(acao):
    bancada = Bancada()

    resposta = bancada.com_motivo(acao, "motivo", versao_id="71")

    assert resposta.status_code == 409
    nada_mudou(bancada)


def test_refazer_grava_o_pedido_e_entrega_ao_encaixe_sem_mudar_a_vaga():
    bancada = Bancada()

    resposta = bancada.com_motivo("refazer", "mais foco em APIs")

    assert resposta.status_code == 200
    [registro] = bancada.ficticias.auditoria
    assert registro["acao"] == "pedir_refacao"
    [pedido] = bancada.refacoes
    assert (pedido.vaga_id, pedido.versao_id, pedido.motivo) == (
        VAGA,
        bancada.versao_atual(),
        "mais foco em APIs",
    )
    assert bancada.estado() == "aguardando_aprovacao"


def test_refazer_respeita_o_limite_de_refacoes():
    bancada = Bancada()
    for numero in range(REFACOES_MAX):
        assert bancada.com_motivo("refazer", f"pedido {numero}").status_code == 200

    resposta = bancada.com_motivo("refazer", "mais um")

    assert resposta.status_code == 409
    assert len(bancada.refacoes) == REFACOES_MAX


def test_refacoes_ja_gravadas_no_disco_contam_no_limite():
    bancada = Bancada(dados_da_vaga(refacoes=REFACOES_MAX))

    assert bancada.com_motivo("refazer", "mais um").status_code == 409
    assert f'hx-post="{ROTA}/refazer"' not in bancada.cliente.get(ROTA).text
    nada_mudou(bancada)


def test_refazer_repetido_nao_gasta_o_limite():
    bancada = Bancada()

    primeira = bancada.com_motivo("refazer", "encurtar")
    segunda = bancada.com_motivo("refazer", "encurtar")

    assert (primeira.status_code, segunda.status_code) == (200, 409)
    assert len(bancada.refacoes) == 1


def test_dois_cliques_em_paralelo_no_refazer_iniciam_uma_refacao_so(monkeypatch):
    bancada = Bancada()
    antes_dos_cliques = bancada.ficticias.vaga(VAGA)
    monkeypatch.setattr(bancada.ficticias, "vaga", lambda vaga_id: antes_dos_cliques)
    campos = {"versao_id": str(antes_dos_cliques.versoes[-1].id), "motivo": "encurtar"}

    primeira = bancada.enviar("refazer", campos)
    segunda = bancada.enviar("refazer", campos)

    assert (primeira.status_code, segunda.status_code) == (200, 409)
    assert TEXTOS["erros"]["refacao_ja_pedida"] in segunda.text
    assert len(bancada.refacoes) == 1
    assert len(bancada.ficticias.auditoria) == 1


def test_falha_no_encaixe_de_refazer_mantem_o_pedido_gravado():
    def quebrar(pedido):
        raise RuntimeError("detalhe interno")

    bancada = Bancada(pedir_refacao=quebrar)

    resposta = bancada.com_motivo("refazer", "encurtar")

    assert resposta.status_code == 200
    assert TEXTOS["avisos"]["refacao_nao_iniciada"] in resposta.text
    assert "detalhe interno" not in resposta.text
    assert len(bancada.ficticias.auditoria) == 1


def test_adiar_so_registra_e_uma_vez_por_versao():
    bancada = Bancada()

    primeira = bancada.com_motivo("adiar", "")
    segunda = bancada.com_motivo("adiar", "")

    assert (primeira.status_code, segunda.status_code) == (200, 200)
    [registro] = bancada.ficticias.auditoria
    assert registro["acao"] == "adiar_vaga"
    assert bancada.estado() == "aguardando_aprovacao"
    assert TEXTOS["selo_adiada"] in bancada.cliente.get("/aprovacoes").text


def test_corpo_grande_demais_e_recusado():
    bancada = Bancada()
    tamanho = carregar("painel")["corpo_max_bytes"]

    resposta = bancada.com_motivo("rejeitar", "a" * tamanho)

    assert resposta.status_code == carregar("painel")["http"]["status_corpo_grande"]
    nada_mudou(bancada)


def test_pdf_so_sai_quando_o_arquivo_bate_com_a_versao():
    bancada = Bancada()
    rota = f"/pdf/aprovacao/{VAGA}/{bancada.versao_atual()}"

    servido = bancada.cliente.get(rota)

    assert servido.status_code == 200
    assert servido.headers["content-type"] == "application/pdf"
    assert servido.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert hashlib.sha256(servido.content).hexdigest() == bancada.hash_atual()
    assert bancada.cliente.get(f"/pdf/aprovacao/{VAGA}/71").status_code == 409
    assert bancada.cliente.get(f"/pdf/aprovacao/{VAGA}/999").status_code == 404
    bancada.ficticias.trocar_pdf(VAGA, b"%PDF-1.4 outro arquivo")
    assert bancada.cliente.get(rota).status_code == 409


def test_tela_mostra_os_dois_diffs_violacoes_tentativas_pdf_e_nome_do_agente():
    bancada = Bancada()

    pagina = bancada.cliente.get(ROTA).text

    for texto in ("da familia", "da vaga", "da v1", "da v2", "agente-ficticio"):
        assert texto in pagina
    assert f'src="/pdf/aprovacao/{VAGA}/{bancada.versao_atual()}"' in pagina
    assert f'name="hash_pdf" value="{bancada.hash_atual()}"' in pagina
    for acao in ("aprovar", "rejeitar", "refazer", "adiar"):
        assert f'hx-post="{ROTA}/{acao}"' in pagina


def test_lista_mostra_a_vaga_com_nota_versao_e_agente():
    pagina = Bancada().cliente.get("/aprovacoes").text

    assert f'href="{ROTA}"' in pagina
    assert "agente-ficticio" in pagina
    assert "86" in pagina


def test_fila_vazia_diz_o_que_acontece():
    pagina = Bancada(dados_da_vaga(estado="encerrada")).cliente.get("/aprovacoes").text

    assert TEXTOS["sem_vagas"] in pagina


def test_texto_externo_sai_escapado_na_lista_e_na_vaga():
    ataque = "<script>alert('x')</script>"
    bancada = Bancada(
        dados_da_vaga(
            titulo=ataque,
            empresa=ataque,
            fonte=ataque,
            justificativa=ataque,
            url="javascript:alert(1)",
            violacoes=[
                {"codigo": "V13", "regra": ataque, "nivel": "indicio", "trecho": ataque}
            ],
            diff_anterior={"linhas": [{"nome": ataque, "saiu": [ataque], "entrou": [ataque]}]},
            tentativas=[{"numero": 1, "aprovado": False, "bloqueios": [ataque]}],
        )
    )

    for rota in ("/aprovacoes", ROTA):
        pagina = bancada.cliente.get(rota).text
        assert "<script>alert" not in pagina
        assert 'href="javascript:' not in pagina


def test_painel_ficticio_de_arquivo_serve_a_fila_e_cada_vaga():
    ficticias = DecisoesFicticias.de_arquivo(Path("tests/fixtures/painel_ficticio.yaml"), AGORA)

    assert ficticias.listar()
    for vaga in ficticias.listar():
        assert ficticias.vaga(vaga.id).versoes


@pytest.mark.parametrize(
    "modulo", ["decisoes", "rotas_decisao", "telas_decisao", "decisoes_banco", "material_da_vaga"]
)
def test_decisao_no_painel_nao_alcanca_llm_gerador_nem_envio(modulo):
    arvore = ast.parse(Path(f"src/painel/{modulo}.py").read_text(encoding="utf-8"))
    importados = {
        no.module for no in ast.walk(arvore) if isinstance(no, ast.ImportFrom) and no.module
    }

    proibidos = ("src.llm", "src.gerador.laco", "src.gerador.gerar", "src.egress", "src.email")
    assert not [m for m in importados if m.startswith(proibidos)]
