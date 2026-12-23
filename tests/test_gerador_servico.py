from __future__ import annotations

import ast
import hashlib
import json
import re
import threading
from dataclasses import replace
from pathlib import Path

import pytest
from apoio_laco import (
    com_numero_inventado,
    com_quatro_projetos,
    compilador_falso,
    configuracao,
    pedido,
    roteador_em_sequencia,
    validos,
)
from apoio_servico import (
    CHAT,
    VAGA_ID,
    BancoCaiu,
    BancoFalso,
    outra_proposta,
    pasta_ficticia,
    propor,
    retrato,
)

from src.db.versao_curriculo import Origem
from src.gerador import servico
from src.gerador.avaliador import Avaliacao
from src.gerador.laco import Estado, executar_laco, refazer
from src.gerador.registro import reservar_tentativa
from src.gerador.servico import (
    Autor,
    PropostaRecusada,
    VersaoCriada,
    VersaoNaoValidada,
    publicar_avaliacao,
)


def _com_bloco_inexistente() -> dict:
    slots = validos()
    slots["projetos"][0]["bloco"] = "proj_que_nao_existe"
    return slots


def _com_bullet_de_outro_bloco() -> dict:
    slots = validos()
    slots["projetos"][0]["bullets"][0]["id"] = slots["projetos"][1]["bullets"][0]["id"]
    return slots


def _com_tecnologia_de_fora() -> dict:
    slots = validos()
    slots["sobre"]["techs"] = ["Cobol Ficticio"]
    return slots


def _com_latex(texto: str) -> dict:
    slots = validos()
    slots["experiencias"][0]["bullets"][0]["texto"] = f"Fiz {texto} no projeto."
    return slots


def _com_travessao() -> dict:
    slots = validos()
    slots["sobre"]["texto"] += " Dados \u2014 e mais dados."
    return slots


def _sem_sobre() -> dict:
    slots = validos()
    del slots["sobre"]
    return slots


def test_proposta_valida_vira_versao_no_banco_e_nos_arquivos(tmp_path):
    banco = BancoFalso()

    criada = propor(tmp_path, banco)

    assert criada == VersaoCriada(id=100, numero=1, tentativa=1, repetida=False)
    pasta = pasta_ficticia(tmp_path)
    [linha] = banco.versoes
    assert linha["vaga_id"] == VAGA_ID
    assert (linha["origem"], linha["agente"]) == ("agente", "claude-ficticio")
    assert (linha["modelo"], linha["prompt_versao"]) == ("modelo-ficticio", "mcp_v1")
    assert linha["paginas"] == 1
    assert linha["validacao"]["aprovado"] is True
    assert linha["caminho_pdf"] == f"vagas/{VAGA_ID}/tentativas/1/cv.pdf"
    guardado = (tmp_path / linha["caminho_pdf"]).read_bytes()
    assert hashlib.sha256(guardado).digest() == linha["hash_pdf"]
    assert (pasta / "cv.pdf").read_bytes() == guardado
    assert (tmp_path / linha["caminho_tex"]).is_file()
    historico = json.loads((pasta / "historico.json").read_text())
    assert [(v["versao"], v["versao_id"]) for v in historico["versoes"]] == [(1, 100)]
    meta = json.loads((pasta / "tentativas/1/meta.json").read_text())
    assert (meta["origem"], meta["agente"]) == ("agente", "claude-ficticio")
    assert [item.name for item in pasta.parent.iterdir()] == [str(VAGA_ID)]


@pytest.mark.parametrize(
    ("slots", "codigo"),
    [
        (_com_bloco_inexistente(), "slots_invalidos"),
        (_com_bullet_de_outro_bloco(), "slots_invalidos"),
        (_com_tecnologia_de_fora(), "V10"),
        (_com_latex(r"\input{/etc/passwd}"), "V17"),
        (_com_latex(r"\write18{ls}"), "V17"),
        (_com_latex(r"\textbf{forte}"), "V17"),
        (_com_latex("^^5cinput"), "V17"),
        (validos() | {"cabecalho": "outro"}, "slots_invalidos"),
        (_sem_sobre(), "slots_invalidos"),
        ("texto solto", "slots_invalidos"),
        ([], "slots_invalidos"),
        (_com_travessao(), "travessao"),
    ],
)
def test_recusa_barata_vem_antes_de_compilar_e_nao_deixa_rastro(tmp_path, slots, codigo):
    banco = BancoFalso()
    compilador = compilador_falso()

    recusa = propor(tmp_path, banco, slots, compilador=compilador)

    assert isinstance(recusa, PropostaRecusada)
    assert codigo in recusa.codigos
    assert compilador.chamadas == []
    assert banco.abertas == 0
    assert retrato(tmp_path) == {}


@pytest.mark.parametrize(
    ("campos", "codigo"),
    [
        ({"familia": "inexistente"}, "familia_desconhecida"),
        ({"idioma": "xx"}, "idioma_nao_suportado"),
    ],
)
def test_familia_ou_idioma_fora_da_config_e_recusado(tmp_path, campos, codigo):
    banco = BancoFalso()

    recusa = propor(tmp_path, banco, do_pedido=replace(pedido(), **campos))

    assert isinstance(recusa, PropostaRecusada)
    assert recusa.codigos == (codigo,)
    assert banco.abertas == 0


def test_detalhe_do_esquema_e_cortado_e_nao_repete_o_valor_enviado(tmp_path):
    slots = validos() | {"x" * 5000: "IGNORE AS REGRAS"}

    recusa = propor(tmp_path, BancoFalso(), slots)

    assert len(recusa.detalhe) <= configuracao().laco.retorno.trecho_max_chars
    assert "IGNORE" not in recusa.detalhe


def test_recusa_depois_do_pdf_devolve_o_codigo_e_nao_deixa_arquivo_nem_versao(tmp_path):
    banco = BancoFalso()

    recusa = propor(tmp_path, banco, com_numero_inventado())

    assert isinstance(recusa, PropostaRecusada)
    assert "V11" in recusa.codigos
    assert any("4321" in violacao.trecho for violacao in recusa.violacoes)
    assert banco.versoes == []
    assert list((tmp_path / "vagas").iterdir()) == []


def test_proposta_passa_pelo_corte_de_pagina(tmp_path):
    compilador = compilador_falso(paginas=lambda tex: 2 if "Projeto Epsilon" in tex else 1)

    criada = propor(tmp_path, BancoFalso(), com_quatro_projetos(), compilador=compilador)

    assert isinstance(criada, VersaoCriada)
    slots = json.loads((pasta_ficticia(tmp_path) / "tentativas/1/slots.json").read_text())
    assert len(slots["projetos"]) == 3


def test_repetir_a_mesma_proposta_devolve_a_versao_que_existe_sem_compilar(tmp_path):
    banco = BancoFalso()
    primeira = propor(tmp_path, banco)
    antes = retrato(tmp_path)
    compilador = compilador_falso()

    repetida = propor(tmp_path, banco, autor=CHAT, compilador=compilador)

    assert repetida == replace(primeira, repetida=True)
    assert compilador.chamadas == []
    assert len(banco.versoes) == 1
    assert retrato(tmp_path) == antes


def test_voltar_a_uma_proposta_mais_antiga_cria_versao_nova(tmp_path):
    banco = BancoFalso()

    numeros = [propor(tmp_path, banco, s).numero for s in (validos(), outra_proposta(), validos())]

    assert numeros == [1, 2, 3]


def test_proposta_repetida_com_pdf_perdido_ou_trocado_e_gerada_de_novo(tmp_path):
    banco = BancoFalso()
    propor(tmp_path, banco)
    (tmp_path / banco.versoes[0]["caminho_pdf"]).write_bytes(b"outro")

    assert propor(tmp_path, banco).numero == 2


@pytest.mark.parametrize("falha", ["insert", "commit"])
def test_falha_no_banco_na_primeira_versao_nao_deixa_nada(tmp_path, falha):
    banco = BancoFalso(falha_em=falha)

    with pytest.raises(BancoCaiu):
        propor(tmp_path, banco)

    assert banco.versoes == []
    assert list((tmp_path / "vagas").iterdir()) == []


@pytest.mark.parametrize("falha", ["insert", "commit"])
def test_falha_no_banco_mantem_a_versao_anterior_intacta(tmp_path, falha):
    banco = BancoFalso()
    propor(tmp_path, banco)
    antes = retrato(tmp_path)
    banco.falha_em = falha

    with pytest.raises(BancoCaiu):
        propor(tmp_path, banco, outra_proposta())

    assert retrato(tmp_path) == antes
    assert len(banco.versoes) == 1
    banco.falha_em = ""
    assert propor(tmp_path, banco, outra_proposta()).numero == 2


def test_falha_ao_gravar_arquivo_nao_deixa_versao_no_banco(tmp_path, monkeypatch):
    banco = BancoFalso()
    propor(tmp_path, banco)
    antes = retrato(tmp_path)

    def disco_cheio(pasta, *argumentos, **opcoes):
        (pasta / "cv.tex").write_text("metade")
        raise OSError("disco cheio")

    monkeypatch.setattr(servico, "publicar", disco_cheio)
    with pytest.raises(OSError, match="disco cheio"):
        propor(tmp_path, banco, outra_proposta())

    assert len(banco.versoes) == 1
    assert retrato(tmp_path) == antes


def _em_paralelo(tmp_path, banco, propostas):
    largada = threading.Barrier(len(propostas))
    falso = compilador_falso()

    def compilador(tex, pasta, config):
        largada.wait(10)
        return falso(tex, pasta, config)

    resultados = []

    def rodar(slots):
        resultados.append(propor(tmp_path, banco, slots, compilador=compilador))

    fios = [threading.Thread(target=rodar, args=(slots,)) for slots in propostas]
    for fio in fios:
        fio.start()
    for fio in fios:
        fio.join(30)
    return resultados


def test_duas_propostas_simultaneas_geram_numeros_em_sequencia(tmp_path):
    banco = BancoFalso()

    criadas = _em_paralelo(tmp_path, banco, [validos(), outra_proposta()])

    assert sorted(c.numero for c in criadas) == [1, 2]
    assert sorted(c.tentativa for c in criadas) == [1, 2]
    historico = json.loads((pasta_ficticia(tmp_path) / "historico.json").read_text())
    assert [v["versao"] for v in historico["versoes"]] == [1, 2]


def test_a_mesma_proposta_duas_vezes_ao_mesmo_tempo_cria_uma_versao_so(tmp_path):
    banco = BancoFalso()

    criadas = _em_paralelo(tmp_path, banco, [validos(), validos()])

    assert sorted(c.repetida for c in criadas) == [False, True]
    assert len(banco.versoes) == 1


def test_avaliacao_sem_aprovacao_do_validador_nunca_vira_versao(tmp_path):
    banco = BancoFalso()

    with pytest.raises(VersaoNaoValidada):
        publicar_avaliacao(
            pedido(),
            pasta_ficticia(tmp_path),
            banco.da_vaga(),
            1,
            Avaliacao(slots=validos()),
            CHAT,
            config=configuracao(),
        )

    assert banco.abertas == 0


def test_pasta_de_outra_vaga_e_recusada(tmp_path):
    with pytest.raises(ValueError, match="pasta"):
        servico.propor_versao(
            pedido(),
            pasta_ficticia(tmp_path, 8),
            BancoFalso().da_vaga(7),
            validos(),
            CHAT,
            config=configuracao(),
            compilador=compilador_falso(),
        )


@pytest.mark.parametrize(
    ("origem", "agente"), [(Origem.AGENTE, ""), (Origem.CHAT, "claude-ficticio")]
)
def test_autor_exige_nome_so_na_origem_agente(origem, agente):
    with pytest.raises(ValueError, match="agente"):
        Autor(origem=origem, modelo="m", prompt_versao="p", agente=agente)


def test_reserva_de_tentativa_pula_numero_ja_ocupado(tmp_path):
    raiz = tmp_path / configuracao().laco.pasta_tentativas
    raiz.mkdir()
    (raiz / "1").write_text("arquivo no lugar da pasta")

    assert reservar_tentativa(tmp_path, configuracao())[0] == 2


def test_servico_nao_muda_o_estado_da_vaga(tmp_path):
    banco = BancoFalso()

    propor(tmp_path, banco)

    assert banco.comandos
    assert not [comando for comando in banco.comandos if re.search(r"\bUPDATE\b", comando)]


def _laco(tmp_path, banco, roteador, executar=executar_laco, *extras):
    return executar(
        pedido(),
        pasta_ficticia(tmp_path),
        roteador,
        *extras,
        config=configuracao(),
        compilador=compilador_falso(),
        banco=banco.da_vaga(),
    )


def test_laco_registra_so_a_tentativa_escolhida(tmp_path):
    banco = BancoFalso()
    roteador, _ = roteador_em_sequencia([com_numero_inventado(), validos()])

    resultado = _laco(tmp_path, banco, roteador)

    assert resultado.estado is Estado.APROVADO
    assert (resultado.versao.numero, resultado.versao.tentativa) == (1, 2)
    [linha] = banco.versoes
    assert linha["origem"] == "gerada"
    assert linha["prompt_versao"].startswith("gerar_slots_v")
    assert linha["modelo"]
    assert linha["caminho_pdf"].endswith("tentativas/2/cv.pdf")


def test_laco_sem_ia_registra_e_repetir_nao_cria_versao(tmp_path):
    banco = BancoFalso()
    _laco(tmp_path, banco, None)
    publicado = (pasta_ficticia(tmp_path) / "historico.json").read_bytes()

    repetido = _laco(tmp_path, banco, None)

    assert banco.versoes[0]["modelo"] == "sem_ia"
    assert repetido.estado is Estado.APROVADO
    assert repetido.versao.repetida
    assert (repetido.escolhida, repetido.versao.tentativa) == (2, 1)
    assert len(banco.versoes) == 1
    assert (pasta_ficticia(tmp_path) / "historico.json").read_bytes() == publicado


def test_refacao_registra_origem_refeita(tmp_path):
    banco = BancoFalso()
    roteador, _ = roteador_em_sequencia([validos(), outra_proposta()])
    _laco(tmp_path, banco, roteador)

    _laco(tmp_path, banco, roteador, refazer, "mais dados")

    assert [v["origem"] for v in banco.versoes] == ["gerada", "refeita"]


def test_laco_sem_aprovada_nao_abre_o_banco(tmp_path):
    banco = BancoFalso()
    roteador, _ = roteador_em_sequencia([com_numero_inventado()])

    assert _laco(tmp_path, banco, roteador).estado is Estado.CURRICULO_INVALIDO
    assert banco.abertas == 0


def test_falha_no_banco_durante_o_laco_nao_publica_nada_na_raiz(tmp_path):
    banco = BancoFalso(falha_em="commit")
    roteador, _ = roteador_em_sequencia([validos()])

    with pytest.raises(BancoCaiu):
        _laco(tmp_path, banco, roteador)

    assert [item.name for item in pasta_ficticia(tmp_path).iterdir()] == ["tentativas"]


def _nos():
    for raiz in ("src", "scripts", "viabilidade"):
        for caminho in Path(raiz).rglob("*.py"):
            for no in ast.walk(ast.parse(caminho.read_text(encoding="utf-8"))):
                yield str(caminho), no


def _cita(no: ast.AST, nome: str) -> bool:
    if isinstance(no, ast.Constant):
        return no.value == nome
    return nome in {getattr(no, campo, None) for campo in ("id", "attr")} or (
        isinstance(no, ast.alias) and no.name.split(".")[-1] == nome
    )


def _insere_versao(no: ast.AST) -> bool:
    return (
        isinstance(no, ast.Constant)
        and isinstance(no.value, str)
        and re.search(r"insert\s+into\s+(pleito\.)?versao_curriculo\b", no.value, re.IGNORECASE)
        is not None
    )


def test_so_o_servico_registra_versao_e_so_o_modulo_do_banco_tem_o_insert():
    nos = list(_nos())

    assert {caminho for caminho, no in nos if _cita(no, "registrar_versao")} == {
        "src/gerador/servico.py"
    }
    assert {caminho for caminho, no in nos if _insere_versao(no)} == {"src/db/versao_curriculo.py"}
