from __future__ import annotations

import re
import unicodedata
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from apoio_gerador import travado_ficticio
from apoio_validador import (
    configuracao_com,
    contexto_com,
    gravar_pdf_das_entradas,
    inventario_rico,
    slots_ricos,
    tex_rico,
    vocabulario_ficticio,
)

from src.avaliacao import calibracao
from src.avaliacao.configuracao import configuracao_avaliacao
from src.avaliacao.conjunto import Lote, carregar_entradas, conteudo_ficticio
from src.config import RAIZ, carregar
from src.gerador.configuracao import configuracao_gerador
from src.gerador.renderizar import renderizar
from src.gerador.retorno import retorno_de_violacoes
from src.padroes.configuracao import configuracao_padroes
from src.padroes.prompt import montar_prompt
from src.validador.configuracao import configuracao_validador
from src.validador.resultado import CurriculoInvalido, Nivel, Regra
from src.validador.validar import exigir_fonte_valida, validar_curriculo, validar_fonte

ABERTURA_DO_SOBRE = {"pt": "Estudante de exemplo com", "en": "Example student with"}
FRASE_ANCORADA = "Construí uma API com \\tech{Python}."


def _com_no_sobre(frase: str, idioma: str = "pt") -> str:
    tex = tex_rico(idioma)
    marca = ABERTURA_DO_SOBRE[idioma]
    assert marca in tex
    return tex.replace(marca, f"{frase} {marca}", 1)


def _autoelogios(tex: str, **ajustes):
    resultado = validar_fonte(tex, inventario_rico(), **ajustes)
    return [v for v in resultado.violacoes if v.regra is Regra.AUTOELOGIO]


def _completo(tmp_path, tex: str, config=None, **contexto):
    pdf = gravar_pdf_das_entradas(tmp_path, tex)
    return validar_curriculo(tex, inventario_rico(), config, pdf, contexto=contexto_com(**contexto))


def _da_regra(resultado, regra: Regra):
    return [v for v in resultado.violacoes if v.regra is regra]


def _tex_dos_slots(ajuste) -> str:
    contexto = contexto_com()
    slots = slots_ricos(contexto.blocos, "pt")
    ajuste(slots)
    return renderizar("pt", slots, travado_ficticio(), contexto.blocos, inventario_rico())


def _no_sobre(slots, frase):
    slots["sobre"]["texto"] += f" {frase}"


def _nas_disciplinas(slots, frase):
    slots["disciplinas"] = [frase]


def _na_experiencia(slots, frase):
    slots["experiencias"][0]["bullets"][0]["texto"] += f" {frase}"


def _no_projeto(slots, frase):
    slots["projetos"][0]["bullets"][0]["texto"] += f" {frase}"


@pytest.mark.parametrize(
    "onde", [_no_sobre, _nas_disciplinas, _na_experiencia, _no_projeto], ids=lambda f: f.__name__
)
def test_autoelogio_em_qualquer_slot_bloqueia(onde):
    tex = _tex_dos_slots(lambda slots: onde(slots, "Sou muito estudioso."))

    resultado = validar_fonte(tex, inventario_rico())

    assert resultado.regras_bloqueadas == (Regra.AUTOELOGIO,)
    with pytest.raises(CurriculoInvalido):
        exigir_fonte_valida(tex, inventario_rico())


def test_violacao_tem_codigo_trecho_sugestao_e_evidencia():
    achado = _autoelogios(_com_no_sobre("Sou muito estudioso."))[0]

    assert achado.codigo == "V23"
    assert achado.nivel is Nivel.BLOQUEIA
    assert "Sou muito estudioso" in achado.trecho
    assert "estudioso" in achado.detalhe
    assert achado.sugestao
    assert achado.evidencia


@pytest.mark.parametrize(
    ("idioma", "frase"),
    [
        ("pt", "Sou muito estudioso."),
        ("pt", "Apaixonada por tecnologia."),
        ("pt", "Tenho muita vontade de aprender."),
        ("pt", "Profissional altamente proativo."),
        ("pt", "Desenvolvedora dedicada e curiosa."),
        ("pt", "Sou bastante comunicativo."),
        ("en", "I am very passionate about data."),
        ("en", "Proactive developer eager to learn."),
        ("en", "I'm a highly motivated team player."),
        ("en", "Passionate about data."),
    ],
)
def test_autoelogio_em_pt_e_en_bloqueia(idioma, frase):
    assert _autoelogios(_com_no_sobre(frase, idioma))


def test_frase_do_outro_idioma_tambem_bloqueia():
    assert _autoelogios(_com_no_sobre("Team player."))


@pytest.mark.parametrize(
    "frase",
    [
        "SOU MUITO ESTUDIOSO.",
        "PaIxAo PoR dados.",
        "Vontade  de    aprender.",
        "sou\nmuito\nestudioso.",
        unicodedata.normalize("NFD", "Sou dinâmico."),
        "Profissional DINAMICO.",
        "Profissional dinâmico.",
        "Sou~muito~proativo.",
        "Team-player.",
        "Self-motivated.",
        "\\textbf{estu}dioso.",
        "Sou muito estu{}dioso.",
    ],
)
def test_acento_caixa_e_espaco_nao_escondem_o_autoelogio(frase):
    assert _autoelogios(_com_no_sobre(frase))


@pytest.mark.parametrize(
    "frase",
    [
        "Escrevi um estudo de caso.",
        "Administrei um dedicated server.",
        "Configurei um servidor dedicado.",
        "Implementei monitoramento proativo.",
        "Set up proactive monitoring.",
        "Resolvi com programação dinâmica.",
        "Built dynamic pricing with test driven development.",
        "Adicionei carregamento dinâmico de módulos.",
        "Desenvolvedor focado em APIs.",
        "A refatoração foi motivada por um estudo.",
        "Criei um ambiente muito dinâmico de filas.",
        "Treinei um modelo de Machine Learning.",
        "Atuei com aprendizado de máquina.",
    ],
)
def test_termo_tecnico_nao_conta_como_autoelogio(frase):
    assert not _autoelogios(_com_no_sobre(frase))


def test_construiu_algo_com_tecnologia_do_inventario_passa():
    resultado = validar_fonte(_com_no_sobre(FRASE_ANCORADA), inventario_rico())

    assert resultado.aprovado


def test_verbos_e_termos_do_vocabulario_nao_viram_autoelogio(tmp_path):
    padroes = configuracao_padroes()
    verbos = padroes.verbos_abertura_aceitos["pt"]
    tecnicos = ["programação dinâmica", "monitoramento proativo"]
    termos = [*tecnicos, *padroes.termos_em_ingles_na_versao_pt]
    frase = " ".join(f"{verbo} {termo}." for verbo, termo in zip(verbos, termos, strict=False))
    frase = frase.replace("Machine Learning", "modelos")
    vocabulario = vocabulario_ficticio(pt={"verbos": verbos, "termos": termos})

    resultado = _completo(tmp_path, _com_no_sobre(frase), vocabulario=vocabulario)

    assert not _da_regra(resultado, Regra.AUTOELOGIO)


def test_vocabulario_nao_desculpa_o_autoelogio(tmp_path):
    vocabulario = vocabulario_ficticio(pt={"termos": ["muito estudioso"]})

    resultado = _completo(tmp_path, _com_no_sobre("Sou muito estudioso."), vocabulario=vocabulario)

    assert Regra.AUTOELOGIO in resultado.regras_bloqueadas


def test_validacao_completa_nao_duplica_o_achado(tmp_path):
    resultado = _completo(tmp_path, _com_no_sobre("Sou muito estudioso."))

    assert len(_da_regra(resultado, Regra.AUTOELOGIO)) == 1


def test_lista_de_autoelogio_vem_da_configuracao():
    bruto = deepcopy(carregar("padroes_curriculo"))
    bruto["autoelogio"]["expressoes"]["pt"] = ["ficticio de teste"]
    padroes = configuracao_padroes(bruto)

    assert _autoelogios(_com_no_sobre("Um elogio fictício de teste."), padroes=padroes)
    assert not _autoelogios(_com_no_sobre("Muito estudioso."), padroes=padroes)


def test_nivel_do_autoelogio_vem_da_configuracao():
    bruto = {r: n.value for r, n in configuracao_validador().niveis.items()}
    bruto[Regra.AUTOELOGIO] = "ok"

    resultado = validar_fonte(
        _com_no_sobre("Muito estudioso."), inventario_rico(), configuracao_com(niveis=bruto)
    )

    assert resultado.aprovado
    assert Regra.AUTOELOGIO in resultado.regras


def _frases_de_cada_combinacao(idioma: str) -> list[str]:
    lista = configuracao_padroes().autoelogio
    qualidades = lista.qualidades[idioma]
    pessoas = lista.pessoas[idioma]
    proprias = [
        f"{auto} {intensidade} {qualidade}"
        for auto in lista.autorreferencia[idioma]
        for intensidade in lista.intensificadores[idioma]
        for qualidade in qualidades
    ]
    juntas = [f"{p} {q}" for p in pessoas for q in qualidades]
    juntas += [f"{q} {p}" for p in pessoas for q in qualidades]
    juntas += [f"{q} {depois}" for q in qualidades for depois in lista.depois[idioma]]
    return [*lista.expressoes[idioma], *lista.pessoais[idioma], *proprias, *juntas]


@pytest.mark.parametrize("idioma", ["pt", "en"])
def test_todo_termo_configurado_e_pego(idioma):
    frases = _frases_de_cada_combinacao(idioma)

    perdidas = [f for f in frases if not _autoelogios(_com_no_sobre(f"{f}.", idioma))]

    assert frases
    assert not perdidas


RECUSADAS = [
    "Dedicated software engineer.",
    "Motivated computer science student.",
    "Desenvolvedor backend proativo.",
    "Proativo e dinâmico.",
    "Sou um dedicado desenvolvedor.",
    "Perfil profissional dinâmico.",
    "Proativo, dinâmico e organizado.",
    "Desenvolvedor backend, proativo e dinâmico.",
    "Proativo.",
    "Uma pessoa muito dedicada.",
    "Atualmente sou muito proativo.",
    "Curioso por natureza.",
    "Self-taught developer.",
    "A great team player.",
    "Dedicated student of computer science.",
    "Proactive engineer with a focus on APIs.",
    "Desenvolvedor backend, proativo.",
    "Dynamic, proactive.",
    "Atuo como desenvolvedor proativo na equipe.",
    "Motivated student and developer.",
    "Proativo e dinâmico no dia a dia.",
    "Diferencial: proativo e dinâmico.",
    "Self-taught in Python.",
    "Dedicated software engineer and tech lead.",
    "Estudante de Ciência da Computação dedicada e curiosa.",
    "Sou: proativo.",
    "Sou (muito) proativo.",
    "Busco contribuir como profissional dedicado.",
    "Quero crescer sendo um desenvolvedor proativo.",
    "Known as a team player.",
    "Backend developer and self-taught.",
]

LEGITIMAS = [
    "Built a dedicated developer portal.",
    "Built dedicated developer portal.",
    "Organized student hackathons.",
    "Generated dynamic individual reports.",
    "Criei o perfil do estudante, organizado por curso.",
    "Montei a página do profissional, organizada por especialidade.",
    "Built a self-taught model.",
    "Aggregated team player statistics.",
    "Organized student and developer hackathons.",
    "Modos de roteamento: estático, dinâmico.",
    "Perfil dinâmico do estudante com histórico.",
    "Desenvolvedor do painel dinâmico com filtros.",
    "Migrei o sistema, sendo um serviço dedicado por domínio.",
    "Sou desenvolvedor, com painel organizado por time.",
]

BULLETS_TECNICOS = {
    "pt": [
        "Provisionei um servidor dedicado para o ambiente de testes.",
        "Implementei roteamento dinâmico de mensagens entre filas.",
        "Organizei o repositório em módulos por domínio.",
        "Configurei monitoramento proativo com alertas de latência.",
        "Criei uma fila dedicada para o processamento de imagens.",
        "Carreguei módulos de forma dinâmica conforme o perfil do usuário.",
        "Dados do estudante organizados por curso e turno.",
        "Página dinâmica de perfil do profissional, organizada por área.",
        "Gerei relatórios dinâmicos individuais por estudante.",
        "Escrevi o guia do desenvolvedor, organizado por tarefa.",
        "Perfil do estudante organizado por curso.",
        "Refatorei o cadastro, motivado pelo estudante que relatou a falha.",
        "Organizado em camadas, o serviço separa domínio e transporte.",
    ],
    "en": [
        "Provisioned a dedicated server for the staging environment.",
        "Implemented dynamic routing between message queues.",
        "Organized the repository into domain modules.",
        "Set up proactive monitoring with latency alerts.",
        "Reserved a dedicated thread pool for each professional account.",
        "Rendered a dynamic profile page for each student.",
        "Dynamic student dashboard with filters.",
        "Organized records by course and student.",
        "Created a dedicated developer sandbox, organized by team.",
        "Motivated by student feedback, rewrote the search page.",
        "Organized and committed the developer guides.",
        "Organized onboarding for each developer.",
        "Dedicated, isolated queues for the billing service.",
        "Self-taught model training pipeline.",
    ],
}


@pytest.mark.parametrize("frase", RECUSADAS)
def test_autoelogio_comum_e_recusado_no_sobre_e_no_bullet(frase):
    bullet = tex_rico().replace("Mantive filas com \\tech{RabbitMQ}.", frase)
    assert bullet != tex_rico()

    assert _autoelogios(_com_no_sobre(frase))
    assert _autoelogios(bullet)


@pytest.mark.parametrize("frase", LEGITIMAS)
def test_frase_tecnica_legitima_passa_no_sobre_e_no_bullet(frase):
    bullet = tex_rico().replace("Mantive filas com \\tech{RabbitMQ}.", frase)

    assert not _autoelogios(_com_no_sobre(frase))
    assert not _autoelogios(bullet)


@pytest.mark.parametrize("idioma", ["pt", "en"])
def test_bullets_tecnicos_nao_sao_autoelogio(idioma):
    recusados = [f for f in BULLETS_TECNICOS[idioma] if _autoelogios(_com_no_sobre(f, idioma))]

    assert not recusados


def test_fim_de_um_item_sem_ponto_nao_se_junta_ao_comeco_do_outro():
    itens = "Tuned the query that was hard\n    \\item Working set cut in half"
    tex = tex_rico().replace("Mantive filas com \\tech{RabbitMQ}.", itens)

    assert "\\item Working" in tex
    assert _autoelogios(_com_no_sobre("The hard working set was cut."))
    assert not _autoelogios(tex)


def test_duas_frases_separadas_por_ponto_nao_se_juntam():
    frases = "Tuned the query that was hard. Working set cut in half."

    assert not _autoelogios(_com_no_sobre(frases))


def test_limite_de_palavras_no_meio_vem_da_configuracao():
    curto = configuracao_com(conteudo__autoelogio__palavras_no_meio_max=1)
    tex = _com_no_sobre("Motivated computer science student.")

    assert _autoelogios(tex)
    assert not _autoelogios(tex, config=curto)


def test_retorno_ao_laco_leva_codigo_descricao_e_trecho_marcado():
    achados = _autoelogios(_com_no_sobre("Sou muito estudioso."))
    padroes = configuracao_padroes()

    retorno = retorno_de_violacoes(tuple(achados), configuracao_gerador(), padroes)

    assert f"- V23: {configuracao_gerador().laco.retorno.regras['V23']}" in retorno
    assert padroes.marcacao.abre in retorno
    assert "estudioso" in retorno


def test_frase_do_sobre_sem_ancora_vira_indicio_com_trecho_e_motivo(tmp_path):
    frase = "Busco crescer na carreira e contribuir bastante."

    resultado = _completo(tmp_path, _com_no_sobre(frase))

    achados = _da_regra(resultado, Regra.SOBRE_SEM_ANCORA)
    assert resultado.aprovado
    assert [v.nivel for v in achados] == [Nivel.INDICIO]
    assert achados[0].codigo == "V24"
    assert "contribuir" in achados[0].trecho
    assert achados[0].detalhe
    assert achados[0].evidencia


@pytest.mark.parametrize(
    "frase",
    [
        "Gosto de \\tech{RabbitMQ}.",
        "Criei o Projeto Alfa.",
        "Trabalho com reconhecimento em bordas.",
        "Mantenho filas.",
        "Faço APIs.",
    ],
    ids=["tecnologia", "projeto", "dominio", "dominio_no_plural", "sigla"],
)
def test_frase_ancorada_nos_blocos_nao_vira_indicio(tmp_path, frase):
    resultado = _completo(tmp_path, _com_no_sobre(frase))

    assert not _da_regra(resultado, Regra.SOBRE_SEM_ANCORA)


@pytest.mark.parametrize("idioma", ["pt", "en"])
def test_curriculo_ficticio_nao_tem_frase_sem_ancora_nem_proporcao_baixa(tmp_path, idioma):
    resultado = _completo(tmp_path, tex_rico(idioma), idioma=idioma)

    assert not _da_regra(resultado, Regra.SOBRE_SEM_ANCORA)
    assert not _da_regra(resultado, Regra.PROPORCAO)


def test_verbo_de_abertura_e_palavra_generica_nao_ancoram(tmp_path):
    resultado = _completo(tmp_path, _com_no_sobre("Construí sistemas para a equipe."))

    assert _da_regra(resultado, Regra.SOBRE_SEM_ANCORA)


def test_o_proprio_sobre_dos_blocos_nao_serve_de_ancora(tmp_path):
    contexto = contexto_com()
    blocos = contexto.blocos.model_copy(
        update={
            "blocos": [
                b.model_copy(update={"redacao": {"pt": "Jardinagem.", "en": "Gardening."}})
                if b.tipo == "sobre"
                else b
                for b in contexto.blocos.blocos
            ]
        }
    )

    resultado = _completo(tmp_path, _com_no_sobre("Jardinagem."), blocos=blocos)

    assert _da_regra(resultado, Regra.SOBRE_SEM_ANCORA)


def test_sobre_grande_demais_vira_indicio_de_proporcao(tmp_path):
    tex = _com_no_sobre("Python e PostgreSQL em projetos. " * 40)

    resultado = _completo(tmp_path, tex)

    achados = _da_regra(resultado, Regra.PROPORCAO)
    assert [v.nivel for v in achados] == [Nivel.INDICIO]
    assert achados[0].codigo == "V25"
    assert re.search(r"\d+%", achados[0].detalhe)
    assert "Python" in achados[0].trecho
    assert achados[0].evidencia


def test_minimo_da_proporcao_vem_da_configuracao(tmp_path):
    bruto = deepcopy(carregar("padroes_curriculo"))
    bruto["proporcao_feito_minima"] = 0.99

    resultado = _completo(tmp_path, tex_rico(), padroes=configuracao_padroes(bruto))

    assert _da_regra(resultado, Regra.PROPORCAO)


@pytest.mark.parametrize("regra", [Regra.SOBRE_SEM_ANCORA, Regra.PROPORCAO])
def test_ancora_e_proporcao_nunca_bloqueiam_mesmo_se_a_configuracao_pedir(tmp_path, regra):
    niveis = {r: n.value for r, n in configuracao_validador().niveis.items()}
    niveis[regra] = "bloqueia"
    tex = _com_no_sobre("Busco contribuir bastante. " + "Python em projetos. " * 60)

    resultado = _completo(tmp_path, tex, configuracao_com(niveis=niveis))

    assert _da_regra(resultado, regra)
    assert regra not in resultado.regras_bloqueadas


def test_calibracao_do_conjunto_enxerga_a_regra_nova():
    avaliacao = configuracao_avaliacao()
    conteudo = conteudo_ficticio(avaliacao)
    blocos = conteudo.blocos.model_copy(
        update={
            "blocos": [
                b.model_copy(
                    update={
                        "redacao": {
                            i: f"Sou muito estudioso. {texto}" for i, texto in b.redacao.items()
                        }
                    }
                )
                if b.tipo == "sobre"
                else b
                for b in conteudo.blocos.blocos
            ]
        }
    )
    entradas = tuple(carregar_entradas(RAIZ / avaliacao.armadilhas.pasta))
    lote = Lote(replace(conteudo, blocos=blocos), entradas, False)

    relatorio = calibracao.calibrar(
        [lote], configuracao_validador(), datetime(2026, 12, 1, tzinfo=UTC)
    )

    assert relatorio["regras"]["autoelogio"]["falso_positivo"]["erros"] == len(entradas)


@pytest.mark.parametrize("idioma", ["pt", "en"])
def test_prompt_traz_a_regra_com_exemplos_e_o_minimo_da_proporcao(idioma):
    padroes = configuracao_padroes()
    contexto = contexto_com()

    prompt = montar_prompt(
        padroes,
        idioma,
        "backend_arquitetura",
        "Vaga ficticia.",
        contexto.blocos,
        inventario_rico(),
    )

    assert prompt.versao >= 2
    assert "## Autoelogio" in prompt.texto
    assert "Não entra" in prompt.texto
    assert "Entra" in prompt.texto
    assert f"{padroes.proporcao_feito_minima:.0%}" in prompt.texto
