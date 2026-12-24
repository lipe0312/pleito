from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from src.config import carregar
from src.mcp_pleito.configuracao import configuracao_agente, fontes_escondidas
from src.mcp_pleito.erros import Falha, FerramentaNaoPermitida
from src.mcp_pleito.ferramentas import FERRAMENTAS_PERMITIDAS, Ferramenta, registrar
from tests.apoio_mcp import (
    CHAMADAS,
    MODOS,
    atendente_ficticio,
    conferir_primeira_chamada,
    configuracao_sem_alertas,
    conversar,
    dados_ficticios,
    falhar,
    responder,
)

LEITURA = {"listar_vagas", "ler_vaga", "ler_blocos", "ler_padroes", "ler_curriculo"}
ESCRITA = {"propor_curriculo"}
LISTA_ESPERADA = LEITURA | ESCRITA


@pytest.fixture
def atendente():
    return atendente_ficticio()


@pytest.mark.parametrize("modo", MODOS)
def test_cliente_lista_e_chama_cada_ferramenta(atendente, modo):
    async def roteiro(cliente):
        ferramentas = (await cliente.list_tools()).tools
        respostas = {
            f.name: await cliente.call_tool(f.name, CHAMADAS[f.name][0]) for f in ferramentas
        }
        return ferramentas, respostas

    ferramentas, respostas = conversar(atendente, roteiro, modo)
    assert {f.name for f in ferramentas} == LISTA_ESPERADA
    for nome, resposta in respostas.items():
        conferir_primeira_chamada(nome, resposta)


def test_so_propor_curriculo_escreve_e_toda_ferramenta_fecha_a_entrada(atendente):
    async def roteiro(cliente):
        return (await cliente.list_tools()).tools

    for ferramenta in conversar(atendente, roteiro):
        assert ferramenta.annotations.read_only_hint is (ferramenta.name in LEITURA)
        assert ferramenta.annotations.destructive_hint is False
        assert ferramenta.input_schema["additionalProperties"] is False
        assert ferramenta.description and ferramenta.title
        for campo in ferramenta.input_schema["properties"].values():
            assert campo["description"]


def test_servidor_so_oferece_ferramentas(atendente):
    async def roteiro(cliente):
        return cliente.server_capabilities

    capacidades = conversar(atendente, roteiro)
    assert capacidades.tools is not None
    assert capacidades.resources is None
    assert capacidades.prompts is None


def test_lista_de_ferramentas_e_fechada(atendente):
    assert set(FERRAMENTAS_PERMITIDAS) == LISTA_ESPERADA
    assert set(atendente.ferramentas) == LISTA_ESPERADA
    assert set(configuracao_agente().ferramentas) == LISTA_ESPERADA


@pytest.mark.parametrize("nome", ["aprovar", "enviar_candidatura", "ler_email", "rodar_sql"])
def test_registro_recusa_nome_fora_da_lista(atendente, nome):
    modelo = atendente.ferramentas["ler_padroes"]
    with pytest.raises(FerramentaNaoPermitida):
        registrar([Ferramenta(nome, modelo.entrada, modelo.executar)])


def test_registro_recusa_nome_repetido(atendente):
    modelo = atendente.ferramentas["ler_padroes"]
    with pytest.raises(FerramentaNaoPermitida):
        registrar([modelo, modelo])


@pytest.mark.parametrize(
    ("nome", "argumentos"),
    [
        ("listar_vagas", {"dias": 0}),
        ("listar_vagas", {"dias": "7"}),
        ("listar_vagas", {"dias": True}),
        ("listar_vagas", {"nota_minima": 101}),
        ("listar_vagas", {"sql": "SELECT 1"}),
        ("ler_vaga", {}),
        ("ler_vaga", {"vaga_id": "../../.env"}),
        ("ler_vaga", {"vaga_id": -1}),
        ("ler_vaga", {"vaga_id": 2**63}),
        ("ler_blocos", {"idioma": "fr"}),
        ("ler_padroes", {"arquivo": "/etc/passwd"}),
        ("ler_curriculo", {"vaga_id": "301/../.."}),
    ],
)
def test_entrada_fora_do_schema_e_recusada_sem_detalhe(atendente, nome, argumentos):
    recusa = falhar(atendente, nome, argumentos)
    assert recusa == {
        "erro": "entrada_invalida",
        "mensagem": configuracao_agente().erros[Falha.ENTRADA_INVALIDA],
    }


@pytest.mark.parametrize("modo", MODOS)
def test_ferramenta_desconhecida_nao_ecoa_o_nome(atendente, modo):
    async def roteiro(cliente):
        return await cliente.call_tool("apagar_tudo_agora", {"x": "segredo_do_cliente"})

    resposta = conversar(atendente, roteiro, modo)
    assert resposta.is_error
    assert json.loads(resposta.content[0].text)["erro"] == "ferramenta_desconhecida"
    assert "apagar_tudo_agora" not in resposta.content[0].text


def test_excecao_inesperada_vira_erro_curto_e_log_sem_conteudo(atendente, monkeypatch, caplog):
    def explodir(*_):
        raise RuntimeError("zuleika.ficticia@exemplo.invalid em /Users/zuleika/.env")

    monkeypatch.setattr(atendente._contexto.fonte, "vagas", explodir)
    with caplog.at_level("DEBUG"):
        recusa = falhar(atendente, "listar_vagas")
    assert recusa["erro"] == "falha_interna"
    assert "zuleika" not in json.dumps(recusa)
    assert "RuntimeError" in caplog.text
    assert "zuleika" not in caplog.text


def test_log_nao_leva_texto_de_vaga_nem_nome_inventado_pelo_cliente(atendente, caplog):
    with caplog.at_level("DEBUG"):
        responder(atendente, "ler_vaga", {"vaga_id": 303})
        falhar(atendente, "nome\ninventado")
    assert "Python" not in caplog.text
    assert "inventado" not in caplog.text
    assert "ferramenta=ler_vaga ok" in caplog.text


def test_lista_vagas_boas_da_maior_para_a_menor_nota_com_motivo_e_link(atendente):
    resposta = responder(atendente, "listar_vagas")
    assert [vaga["vaga_id"] for vaga in resposta["vagas"]] == [301, 302, 303]
    assert resposta["total"] == 3
    primeira, segunda, _ = resposta["vagas"]
    assert primeira["nota"] == 88
    assert "Cobre Python e SQL" in primeira["motivo"]
    assert primeira["alertas"] == ["exige_visto"]
    assert primeira["fonte"] == "Greenhouse"
    assert primeira["link"] == "https://vagas.casa-de-dados.example/jobs/4012345678"
    assert segunda["tipo_de_nota"] == "pre_nota"
    assert segunda["motivo"] == configuracao_agente().textos.motivo_pre_nota


def test_corte_padrao_e_o_da_vaga_boa(atendente):
    corte = carregar("limites")["llm"]["pre_nota_minima_para_forte"]
    assert responder(atendente, "listar_vagas")["nota_minima"] == corte


def test_semana_sem_vaga_boa_diz_isso(atendente):
    resposta = responder(atendente, "listar_vagas", {"nota_minima": 100})
    assert resposta["vagas"] == []
    assert "100" in resposta["mensagem"]


def test_servidor_aplica_o_limite_mesmo_que_o_cliente_peca_mais():
    dados = dados_ficticios()
    modelo = dados["vagas"][0]
    dados["vagas"] = [{**modelo, "id": 1000 + n, "dias_atras": n} for n in range(60)]
    limites = configuracao_agente().limites
    pedido = {"dias": 10**30, "limite": 10**30, "nota_minima": 0}
    resposta = responder(atendente_ficticio(dados), "listar_vagas", pedido)
    assert resposta["dias"] == limites.dias_max
    assert len(resposta["vagas"]) == limites.vagas_max
    assert resposta["total"] == limites.dias_max + 1


def test_servidor_corta_a_lista_mesmo_que_a_fonte_devolva_mais(atendente, monkeypatch):
    fonte = atendente._contexto.fonte
    todas = fonte.vagas
    monkeypatch.setattr(
        fonte, "vagas", lambda filtro: todas(type(filtro)(filtro.dias, 99, filtro.nota_minima))
    )
    assert len(responder(atendente, "listar_vagas", {"limite": 1})["vagas"]) == 1


def test_vaga_fora_da_janela_ou_de_etapa_de_candidatura_nao_sai():
    dados = dados_ficticios()
    dados["vagas"][0]["dias_atras"] = configuracao_agente().limites.dias_max + 1
    atendente = atendente_ficticio(dados)
    assert falhar(atendente, "ler_vaga", {"vaga_id": 301})["erro"] == "vaga_inexistente"
    assert falhar(atendente, "ler_vaga", {"vaga_id": 305})["erro"] == "vaga_inexistente"


def test_estado_que_nasce_de_email_fica_fora_da_config():
    mapa = carregar("eventos_email")
    vindos_de_email = set(re.findall(r"[a-z_]+", json.dumps(mapa, default=str)))
    visiveis = set(configuracao_agente().vagas.estados_visiveis)
    assert not visiveis & {"entrevista", "teste", "oferta", "encerrada", "rejeitada_pela_empresa"}
    assert {"entrevista", "teste"} <= vindos_de_email


def test_vaga_de_alerta_sai_so_com_os_campos_da_vaga(atendente):
    vaga = responder(atendente, "ler_vaga", {"vaga_id": 302})
    assert set(vaga) == {
        "aviso",
        "vaga_id",
        "titulo",
        "empresa",
        "local",
        "pais",
        "senioridade",
        "modelo",
        "nota",
        "tipo_de_nota",
        "motivo",
        "alertas",
        "fonte",
        "link",
        "coletada_em",
        "descricao",
        "mensagem",
        "cortado",
    }
    assert vaga["descricao"] is None
    assert vaga["link"] == "https://www.linkedin.com/jobs/view/4099999999"


def test_blocos_saem_sem_link_e_sem_comando_latex(atendente):
    resposta = responder(atendente, "ler_blocos")
    projeto = next(b for b in resposta["blocos"] if b["id"] == "proj_api_exemplo")
    assert projeto["fatos"] == {"nome": "API de Pedidos", "descricao": "API REST com testes"}
    assert projeto["bullets"][0]["redacao"]["techs"] == ["Python"]
    experiencia = next(b for b in resposta["blocos"] if b["id"] == "exp_empresa_exemplo")
    assert experiencia["fatos"]["periodo"] == "01/2025 -- 12/2025"
    assert "\\tech" not in json.dumps(resposta)
    assert resposta["inventario"] == ["Python", "PostgreSQL"]
    assert resposta["disciplinas"] == []
    assert responder(atendente, "ler_blocos", {"idioma": "en"})["blocos"][1]["fatos"]["cargo"] == (
        "Data Intern"
    )


def test_padroes_trazem_regras_e_formato_dos_slots(atendente):
    resposta = responder(atendente, "ler_padroes")
    padroes = carregar("padroes_curriculo")
    assert resposta["regras"]["bullet"] == padroes["bullet"]
    assert resposta["regras"]["foco_sobre"] == padroes["foco_sobre"]
    assert resposta["familias"] == list(padroes["foco_sobre"])
    assert set(resposta["formato_dos_slots"]["properties"]) == set(carregar("gerador")["slots"])
    assert resposta["cortado"] is False
    assert "contato removido" not in json.dumps(resposta)


def test_curriculo_traz_versao_slots_mudanca_e_regras(atendente):
    resposta = responder(atendente, "ler_curriculo", {"vaga_id": 301})
    assert (resposta["versao"], resposta["total_de_versoes"]) == (2, 2)
    assert set(resposta["slots"]) == {"sobre", "projetos"}
    assert set(resposta["slots"]["sobre"]) == {"texto", "techs"}
    assert [mudanca["slot"] for mudanca in resposta["mudou"]] == ["sobre"]
    por_regra = {violacao["regra"]: violacao for violacao in resposta["violacoes"]}
    assert set(por_regra["cabecalho"]) == {"codigo", "regra", "nivel", "explicacao"}
    assert set(por_regra["compilacao"]) == {"codigo", "regra", "nivel", "explicacao"}
    assert por_regra["pontuacao"]["trecho"] == "Construí a API em Python"


def test_primeira_versao_nao_repete_os_slots_como_mudanca():
    dados = dados_ficticios()
    dados["curriculos"][301]["diff"]["tentativa_anterior"] = None
    resposta = responder(atendente_ficticio(dados), "ler_curriculo", {"vaga_id": 301})
    assert resposta["mudou"] == []


def test_resposta_grande_demais_e_recusada():
    dados = dados_ficticios()
    dados["vagas"][0]["descricao"] = "palavra " * 1000
    atendente = atendente_ficticio(dados)
    limites = atendente.config.limites.model_copy(update={"resposta_max_chars": 500})
    atendente.config = atendente.config.model_copy(update={"limites": limites})
    assert falhar(atendente, "ler_vaga", {"vaga_id": 301})["erro"] == "resposta_grande"


def test_toda_falha_tem_mensagem_curta():
    erros = configuracao_agente().erros
    assert set(erros) == set(Falha)
    assert "POSTGRES_AGENT_PASSWORD" in erros[Falha.BANCO_SEM_ACESSO]
    assert "make migrar" in erros[Falha.BANCO_SEM_ACESSO]


@pytest.mark.parametrize(
    ("falha", "passos"),
    [
        (Falha.VAGA_FECHADA, ["Escolha outra em listar_vagas"]),
        (Falha.LIMITE_DA_VAGA, ["só nesta vaga", "avise o Filipe na conversa"]),
        (Falha.CONTEUDO_AUSENTE, ["Não proponha", "avise o Filipe", "make conteudo"]),
        (Falha.MODO_FICTICIO, ["servidor de teste", "Não tente de novo"]),
        (Falha.FALHA_INTERNA, ["Avise o Filipe", "vaga_id"]),
    ],
)
def test_mensagem_de_falha_diz_o_proximo_passo(falha, passos):
    mensagem = configuracao_agente().erros[falha]
    assert [passo for passo in passos if passo not in mensagem] == []


def test_guia_de_conferencia_segue_a_ordem_e_so_cita_comando_que_existe():
    raiz = Path(__file__).resolve().parents[1]
    texto = (raiz / "docs/agentes-mcp.md").read_text(encoding="utf-8")
    secao = texto.split("## Quando o servidor não responde\n")[1].split("\n## ")[0]
    assert re.findall(r"^(\d)\. `(\w+)`", secao, re.MULTILINE) == [
        ("1", "conteudo_ausente"),
        ("2", "banco_sem_acesso"),
        ("3", "banco_indisponivel"),
        ("4", "cabecalho_ausente"),
        ("5", "compilador_ausente"),
    ]
    alvos = set(re.findall(r"^([\w-]+):", (raiz / "Makefile").read_text("utf-8"), re.MULTILINE))
    citados = set(re.findall(r"`make ([\w-]+)", secao))
    assert {"conteudo", "migrar", "banco", "banco-status"} <= citados <= alvos


def test_config_recusa_falha_sem_mensagem_e_componente_diferente():
    bruto = carregar("agente")
    sem_mensagem = {**bruto, "erros": {"entrada_invalida": "x"}}
    with pytest.raises(ValueError, match="falha sem mensagem"):
        configuracao_agente(sem_mensagem)
    with pytest.raises(ValueError, match="componente"):
        configuracao_agente({**bruto, "banco": {"componente": "app"}})


def test_valor_de_tipo_inesperado_nao_e_serializado(atendente, monkeypatch):
    modelo = atendente.ferramentas["ler_padroes"]
    trocada = Ferramenta(
        modelo.nome, modelo.entrada, lambda *_: {"custo": Decimal("1")}, modelo.assunto
    )
    monkeypatch.setitem(atendente.ferramentas, "ler_padroes", trocada)
    assert falhar(atendente, "ler_padroes")["erro"] == "falha_interna"


@pytest.mark.parametrize("vaga_id", [305, 306, 999])
def test_curriculo_gravado_de_vaga_escondida_nao_sai(atendente, vaga_id):
    assert vaga_id == 999 or vaga_id in dados_ficticios()["curriculos"]
    ferramentas = ("ler_vaga", "ler_curriculo")
    recusas = [falhar(atendente, nome, {"vaga_id": vaga_id}) for nome in ferramentas]
    assert recusas[0] == recusas[1]
    assert recusas[0]["erro"] == "vaga_inexistente"


def test_curriculo_de_vaga_fora_da_janela_nao_sai():
    dados = dados_ficticios()
    dados["vagas"][0]["dias_atras"] = configuracao_agente().limites.dias_max + 1
    recusa = falhar(atendente_ficticio(dados), "ler_curriculo", {"vaga_id": 301})
    assert recusa["erro"] == "vaga_inexistente"


def test_vaga_descartada_nao_aparece_na_lista(atendente):
    tudo = responder(atendente, "listar_vagas", {"dias": 30, "limite": 20, "nota_minima": 0})
    assert {vaga["vaga_id"] for vaga in tudo["vagas"]} == {301, 302, 303, 304}


def test_vaga_de_alerta_de_email_vem_por_padrao(atendente):
    assert configuracao_agente().vagas.incluir_alertas_de_email is True
    assert responder(atendente, "ler_vaga", {"vaga_id": 302})["vaga_id"] == 302
    assert responder(atendente, "ler_curriculo", {"vaga_id": 302})["vaga_id"] == 302


def test_chave_desligada_tira_a_vaga_de_alerta_de_toda_ferramenta():
    atendente = atendente_ficticio(config=configuracao_sem_alertas())
    tudo = responder(atendente, "listar_vagas", {"dias": 30, "limite": 20, "nota_minima": 0})
    assert {vaga["vaga_id"] for vaga in tudo["vagas"]} == {301, 303, 304}
    assert tudo["total"] == 3
    com_vaga_id = [
        nome for nome, f in atendente.ferramentas.items() if "vaga_id" in f.entrada.model_fields
    ]
    assert set(com_vaga_id) == {"ler_vaga", "ler_curriculo", "propor_curriculo"}
    for nome in com_vaga_id:
        pedido = {**CHAMADAS[nome][0], "vaga_id": 302}
        assert falhar(atendente, nome, pedido)["erro"] == "vaga_inexistente"


def test_toda_plataforma_de_alerta_e_coberta_pela_chave():
    plataformas = carregar("alertas")["plataformas"].values()
    assert set(fontes_escondidas(configuracao_sem_alertas())) == {p["fonte"] for p in plataformas}
    assert "linkedin_alertas" in fontes_escondidas(configuracao_sem_alertas())
    assert fontes_escondidas(configuracao_agente()) == []


@pytest.mark.parametrize(
    ("documento", "frase"),
    [
        (
            "docs/privacidade.md",
            "os blocos aprovados e os currículos gerados para as vagas abertas, aprovados ou não",
        ),
        (
            "docs/privacidade.md",
            "the approved blocks and the résumés generated for open jobs, approved or not",
        ),
        ("docs/agentes-mcp.md", "currículos gerados para as vagas abertas, aprovados ou não"),
    ],
)
def test_documento_diz_que_curriculo_nao_aprovado_vai_ao_agente(documento, frase):
    texto = (Path(__file__).resolve().parents[1] / documento).read_text(encoding="utf-8")
    assert frase in " ".join(texto.split())


def test_descricao_da_ferramenta_diz_que_o_curriculo_pode_nao_estar_aprovado():
    assert "aprovada ou não" in configuracao_agente().ferramentas["ler_curriculo"].descricao
