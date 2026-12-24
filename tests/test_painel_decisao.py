from __future__ import annotations

import ast
import hashlib
from datetime import timedelta
from html import escape
from pathlib import Path

import pytest
from apoio_painel_decisao import ROTA, VAGA, Bancada, dados_da_vaga
from apoio_painel_telas import AGORA

from src.config import carregar
from src.gerador.configuracao import configuracao_gerador
from src.painel.decisoes import DecisaoDeVagaRecusada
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


def test_pedir_nova_versao_so_e_a_acao_principal_quando_nao_da_para_aprovar():
    bloqueio = [{"codigo": "V10", "regra": "tecnologia", "nivel": "bloqueia"}]
    botao = f'<button class="botao botao--primario" type="submit">{TEXTOS["refazer"]}</button>'
    assert botao not in Bancada(dados_da_vaga()).cliente.get(ROTA).text
    assert botao in Bancada(dados_da_vaga(violacoes=bloqueio)).cliente.get(ROTA).text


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
    assert TEXTOS["erros"]["ja_aprovada"].format(expira=vale_ate()) in segunda.text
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


def abertura_antiga(monkeypatch, bancada: Bancada) -> None:
    antes = bancada.ficticias.vaga(VAGA)
    monkeypatch.setattr(bancada.ficticias, "vaga", lambda vaga_id: antes)


@pytest.mark.parametrize("acao", ["refazer", "adiar"])
def test_aprovada_em_outra_aba_nao_aceita_pedido_da_tela_antiga(monkeypatch, acao):
    bancada = Bancada()
    campos = {"versao_id": str(bancada.versao_atual()), "motivo": "encurtar"}
    antes = bancada.ficticias.vaga(VAGA)
    assert bancada.aprovar().status_code == 200
    ler = bancada.ficticias.vaga
    leituras = [antes]
    monkeypatch.setattr(
        bancada.ficticias, "vaga", lambda i: leituras.pop() if leituras else ler(i)
    )

    resposta = bancada.enviar(acao, campos)

    assert resposta.status_code == 409
    assert "já está aprovada e vale até" in resposta.text
    assert [r["acao"] for r in bancada.ficticias.auditoria] == ["aprovar_vaga"]
    assert bancada.refacoes == []


def test_versao_nova_depois_da_leitura_nao_aceita_pedido(monkeypatch):
    bancada = Bancada()
    campos = {"versao_id": str(bancada.versao_atual()), "motivo": "encurtar"}
    abertura_antiga(monkeypatch, bancada)
    bancada.ficticias.nova_versao(VAGA, ["versao tres"])

    resposta = bancada.enviar("refazer", campos)

    assert resposta.status_code == 409
    assert TEXTOS["erros"]["versao_mudou"] in resposta.text
    nada_mudou(bancada)


def test_dois_motivos_diferentes_no_ultimo_pedido_gravam_um_so(monkeypatch):
    bancada = Bancada()
    for numero in range(REFACOES_MAX - 1):
        assert bancada.com_motivo("refazer", f"pedido {numero}").status_code == 200
    campos = {"versao_id": str(bancada.versao_atual())}
    abertura_antiga(monkeypatch, bancada)

    primeira = bancada.enviar("refazer", campos | {"motivo": "encurtar"})
    segunda = bancada.enviar("refazer", campos | {"motivo": "mais APIs"})

    assert (primeira.status_code, segunda.status_code) == (200, 409)
    assert len(bancada.refacoes) == REFACOES_MAX
    assert len(bancada.ficticias.auditoria) == REFACOES_MAX


def test_aprovacao_vencida_tem_saida_aprovar_de_novo_ou_rejeitar():
    bancada = Bancada(dados_da_vaga(estado="aprovada"))

    pagina = bancada.cliente.get(ROTA).text

    assert f'hx-post="{ROTA}/aprovar"' in pagina
    assert f'hx-post="{ROTA}/rejeitar"' in pagina
    assert f'hx-post="{ROTA}/refazer"' not in pagina
    assert bancada.com_motivo("rejeitar", "desisti").status_code == 200
    assert bancada.estado() == "rejeitada_pelo_filipe"


def test_vencida_com_pdf_trocado_ainda_pode_ser_rejeitada():
    bancada = Bancada(dados_da_vaga(estado="aprovada", pdf="ausente"))

    assert bancada.aprovar().status_code == 409
    assert bancada.com_motivo("rejeitar", "desisti").status_code == 200


def test_fila_mostra_possivel_golpe_e_com_bloqueio():
    limpa = Bancada().cliente.get("/aprovacoes").text
    bloqueio = [{"codigo": "V10", "regra": "tecnologia", "nivel": "bloqueia"}]

    por_arquivo = Bancada(dados_da_vaga(violacoes=bloqueio, alertas=["possivel_golpe"]))
    por_banco = Bancada(dados_da_vaga(validacao={"aprovado": False, "bloqueios": ["V10"]}))

    assert "Possível golpe" not in limpa and "Com bloqueio" not in limpa
    pagina = por_arquivo.cliente.get("/aprovacoes").text
    assert "Possível golpe" in pagina and "Com bloqueio" in pagina
    assert "Com bloqueio" in por_banco.cliente.get("/aprovacoes").text


def test_arquivo_ilegivel_de_uma_vaga_nao_derruba_a_fila(monkeypatch):
    bancada = Bancada()

    def quebrar(vaga_id):
        raise ValueError("json ruim")

    monkeypatch.setattr(bancada.ficticias, "violacoes_da_vaga", quebrar)

    resposta = bancada.cliente.get("/aprovacoes")

    assert resposta.status_code == 200
    assert f'href="{ROTA}"' in resposta.text


FOCO_NO_BLOCO = '<div id="decisao" class="decisoes" tabindex="-1" autofocus>'


@pytest.mark.parametrize(
    "acao, motivo", [("aprovar", ""), ("rejeitar", "m"), ("refazer", "m"), ("adiar", "")]
)
def test_o_foco_vai_para_o_resultado_depois_de_cada_acao(acao, motivo):
    bancada = Bancada()

    resposta = bancada.enviar(acao, bancada.campos_de_aprovacao(motivo=motivo))

    assert resposta.status_code == 200
    assert FOCO_NO_BLOCO in resposta.text


def test_o_foco_vai_para_o_aviso_de_recusa():
    bancada = Bancada()

    assert FOCO_NO_BLOCO in bancada.aprovar(versao_id="71").text


def test_a_tela_aberta_nao_rouba_o_foco():
    assert "autofocus" not in Bancada().cliente.get(ROTA).text


def formulario(texto: str, acao: str) -> str:
    return texto.split(f'hx-post="{ROTA}/{acao}"')[1].split("</form>")[0]


@pytest.mark.parametrize(
    "acao, mudancas, erro",
    [
        ("rejeitar", {"confirmo": ""}, "sem_confirmacao_rejeitar"),
        ("rejeitar", {"motivo": "a" * (MOTIVO_MAX + 1)}, "motivo_longo"),
        ("refazer", {"motivo": "a" * (MOTIVO_MAX + 1)}, "motivo_longo"),
    ],
)
def test_no_erro_o_motivo_volta_e_a_mensagem_fica_no_formulario(acao, mudancas, erro):
    bancada = Bancada()
    motivo = mudancas.get("motivo", 'salario "baixo" <b>')
    outros = {k: v for k, v in mudancas.items() if k != "motivo"}

    resposta = bancada.com_motivo(acao, motivo, **outros)

    assert resposta.status_code == 422
    trecho = formulario(resposta.text, acao)
    assert TEXTOS["erros"][erro].format(max=MOTIVO_MAX) in trecho
    assert f'value="{escape(motivo)}"' in trecho
    assert "autofocus" in trecho
    assert resposta.text.count('role="alert"') == 1
    nada_mudou(bancada)


def test_sem_confirmar_a_aprovacao_a_mensagem_fica_no_formulario_de_aprovar():
    trecho = formulario(Bancada().aprovar(confirmo="").text, "aprovar")

    assert TEXTOS["erros"]["sem_confirmacao"] in trecho
    assert "autofocus" in trecho


@pytest.mark.parametrize("confirmo", ["", "nao"])
def test_rejeitar_sem_confirmar_e_recusado_no_servidor(confirmo):
    bancada = Bancada()

    resposta = bancada.com_motivo("rejeitar", "salario", confirmo=confirmo)

    assert resposta.status_code == 422
    nada_mudou(bancada)


def test_formulario_de_rejeitar_tem_confirmacao_obrigatoria():
    trecho = formulario(Bancada().cliente.get(ROTA).text, "rejeitar")

    assert 'type="checkbox" name="confirmo" value="sim" required' in trecho


def vale_ate() -> str:
    prazo = AGORA + timedelta(hours=CONFIG["validade_horas"])
    return prazo.strftime(carregar("painel")["formato_data"])


def test_sucesso_e_tela_de_aprovada_dizem_ate_quando_vale():
    bancada = Bancada()

    sucesso = bancada.aprovar()

    assert f"Vale até {vale_ate()}" in sucesso.text
    assert f"vale até {vale_ate()}" in bancada.cliente.get(ROTA).text
    assert f"vale até {vale_ate()}" in bancada.aprovar().text


def test_adiada_aparece_na_pagina_da_vaga():
    bancada = Bancada()
    selo = f">{TEXTOS['selo_adiada']}<"
    assert selo not in bancada.cliente.get(ROTA).text

    bancada.com_motivo("adiar", "")

    assert selo in bancada.cliente.get(ROTA).text


def regra_css(seletor: str) -> str:
    css = Path("src/painel/static/painel.css").read_text(encoding="utf-8")
    return css.split(f"{seletor} {{", 1)[1].split("}", 1)[0]


def test_pdf_da_decisao_ocupa_55vh_para_o_diff_aparecer():
    pagina = Bancada().cliente.get(ROTA).text

    assert '<div class="decisao-pdf"><iframe' in pagina
    assert "height: 55vh;" in regra_css(".decisao-pdf .pdf")


def test_caixa_de_confirmacao_nao_encolhe_e_a_barra_aguenta_seis_itens():
    assert "flex: none;" in regra_css(".confirmacao input")
    css = Path("src/painel/static/painel.css").read_text(encoding="utf-8")
    estreito = css.split("@media (max-width: 600px)", 1)[1]
    assert "grid-template-columns: repeat(3, minmax(0, 1fr));" in estreito


@pytest.mark.parametrize(
    "chave, texto",
    [
        (
            "falha_dados",
            "Não consegui ler os arquivos em dados/, então nada foi registrado. "
            "Confira os arquivos e recarregue a página.",
        ),
        (
            "fora_da_fila",
            "Esta vaga não está mais esperando decisão. "
            "Volte para a fila para ver as que estão abertas.",
        ),
        (
            "refacoes_esgotadas",
            "Limite de {maximo} pedidos de nova versão atingido. "
            "Aprove, rejeite ou adie a vaga.",
        ),
        (
            "refacao_ja_pedida",
            "Você já pediu uma nova versão a partir desta. "
            "Aprove, rejeite ou adie a vaga enquanto isso.",
        ),
        (
            "ja_aprovada",
            "Esta versão já está aprovada e vale até {expira}. Nada foi enviado por esta tela.",
        ),
    ],
)
def test_textos_revisados(chave, texto):
    assert TEXTOS["erros"][chave] == texto


def test_textos_repetidos_fora_do_bloco_de_erros_sao_os_mesmos():
    assert TEXTOS["fora_da_fila"] == TEXTOS["erros"]["fora_da_fila"]
    assert TEXTOS["sem_refacoes"] == TEXTOS["erros"]["refacoes_esgotadas"]
    assert TEXTOS["ja_aprovada"] == TEXTOS["erros"]["ja_aprovada"]


def test_fora_da_fila_leva_de_volta_para_a_fila():
    bancada = Bancada(dados_da_vaga(estado="encerrada"))

    resposta = bancada.com_motivo("adiar", "")

    assert 'href="/aprovacoes"' in resposta.text


def test_limite_atingido_mantem_as_outras_saidas_na_tela(monkeypatch):
    bancada = Bancada(dados_da_vaga(refacoes=REFACOES_MAX))

    resposta = bancada.com_motivo("refazer", "mais um")

    assert resposta.status_code == 409
    texto = TEXTOS["erros"]["refacoes_esgotadas"].format(maximo=REFACOES_MAX)
    assert resposta.text.count(texto) == 1
    for acao in ("aprovar", "rejeitar", "adiar"):
        assert f'hx-post="{ROTA}/{acao}"' in resposta.text


def test_efeito_de_refazer_diz_quando_a_versao_nova_aparece():
    trecho = formulario(Bancada().cliente.get(ROTA).text, "refazer")

    assert "IA roda" not in trecho
    assert "A versão nova aparece aqui depois que você rodar make refazer-pedidos" in trecho


def test_recusa_por_aprovacao_que_ja_sumiu_nao_mostra_prazo_vazio(monkeypatch):
    bancada = Bancada()

    def recusar(*argumentos):
        raise DecisaoDeVagaRecusada("ja_aprovada")

    monkeypatch.setattr(bancada.ficticias, "aprovar", recusar)

    resposta = bancada.aprovar()

    assert resposta.status_code == 409
    assert TEXTOS["erros"]["estado_mudou"] in resposta.text
    assert "vale até" not in resposta.text


def test_nota_sem_pontuacao_final_aparece_como_pre_nota_na_fila_e_na_vaga():
    bancada = Bancada(dados_da_vaga(pontuada=False, justificativa=None, nota=64))
    aviso = carregar("painel")["textos"]["hoje"]["motivo_pre_nota"]

    fila = bancada.cliente.get("/aprovacoes").text
    pagina = bancada.cliente.get(ROTA).text

    assert '<span class="nota__tipo">pré-nota</span>' in fila
    assert 'class="nota nota--pre"' in fila
    assert "Pré-nota 64" in pagina
    assert "Nota 64" not in pagina
    assert aviso in pagina


def test_nota_final_continua_sendo_chamada_de_nota():
    bancada = Bancada()

    assert '<span class="nota__tipo">nota</span>' in bancada.cliente.get("/aprovacoes").text
    assert "Nota 86" in bancada.cliente.get(ROTA).text
