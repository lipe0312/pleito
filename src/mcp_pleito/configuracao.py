from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from src.config import carregar
from src.conteudo.modelo import Estrito, Identificador
from src.mcp_pleito.erros import Falha
from src.padroes.configuracao import Marcacao, configuracao_padroes
from src.validador.resultado import Regra

Texto = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]
NomeDeArquivo = Annotated[str, StringConstraints(pattern=r"^[a-z_]+\.[a-z]+$")]
EstadoAberto = Literal["triada", "pontuada", "variante_gerada", "aguardando_aprovacao"]
Padroes = Annotated[list[re.Pattern[str]], Field(min_length=1)]


class Servidor(Estrito):
    nome: Identificador
    versao: Texto
    nivel_do_log: Literal["DEBUG", "INFO", "WARNING", "ERROR"]
    instrucoes: Texto


class Banco(Estrito):
    componente: Literal["agente"]


class Limites(Estrito):
    dias_padrao: int = Field(gt=0)
    dias_max: int = Field(gt=0)
    vagas_padrao: int = Field(gt=0)
    vagas_max: int = Field(gt=0)
    titulo_max_chars: int = Field(gt=0)
    campo_max_chars: int = Field(gt=0)
    motivo_max_chars: int = Field(gt=0)
    descricao_max_chars: int = Field(gt=0)
    link_max_chars: int = Field(gt=0)
    texto_max_chars: int = Field(gt=0)
    lista_max: int = Field(gt=0)
    json_max_bytes: int = Field(gt=0)
    resposta_max_chars: int = Field(gt=0)

    @model_validator(mode="after")
    def _padrao_cabe_no_maximo(self) -> Limites:
        if self.dias_padrao > self.dias_max or self.vagas_padrao > self.vagas_max:
            raise ValueError("limite padrao maior que o maximo")
        return self


class Link(Estrito):
    esquemas: list[Literal["https", "http"]] = Field(min_length=1)
    padrao: re.Pattern[str]
    parametro_de_id: re.Pattern[str]
    identificador: re.Pattern[str]
    decodificacoes_max: int = Field(gt=0)


class Vagas(Estrito):
    estados_visiveis: list[Identificador] = Field(min_length=1)
    estados_com_pre_nota: list[Identificador]
    incluir_alertas_de_email: bool
    padrao_pais: re.Pattern[str]
    link: Link


class BlocosVisiveis(Estrito):
    campos_dos_fatos: list[Identificador]


class PadroesVisiveis(Estrito):
    secoes: list[Identificador] = Field(min_length=1)


class Curriculo(Estrito):
    campos_dos_slots: list[Identificador] = Field(min_length=1)
    regras_com_trecho: list[Regra]


class ContatoNaProposta(Estrito):
    dominio: re.Pattern[str]
    ponto_parecido: re.Pattern[str]
    disfarces: Padroes
    perfis: Padroes
    legitimos: Padroes


class RegrasDaProposta(Estrito):
    agente: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{1,39}$")]
    modelo: Texto
    prompt_versao: Texto
    estados: list[EstadoAberto] = Field(min_length=1)
    tentativas_por_vaga: int = Field(gt=0)
    janela_da_vaga_dias: int = Field(gt=0)
    propostas_por_rodada: int = Field(gt=0)
    rodada_horas: int = Field(gt=0)
    pasta: Identificador
    arquivo: NomeDeArquivo
    trava: NomeDeArquivo
    regras_com_trecho: list[Regra]
    contato: ContatoNaProposta
    explicacoes: dict[Texto, Texto]
    orientacao_padrao: Texto
    orientacoes: dict[Texto, Texto]


class Mascaras(Estrito):
    neutro: Texto
    invisiveis: re.Pattern[str]
    marca: re.Pattern[str]
    email: Padroes
    perfil: Padroes
    telefone: Padroes
    endereco: Padroes
    caminho: Padroes
    url: Padroes
    url_sem_esquema: Padroes


class TextosDaResposta(Estrito):
    aviso: Texto
    sem_vagas: Texto
    motivo_pre_nota: Texto
    motivo_ausente: Texto
    sem_descricao: Texto
    aviso_da_recusa: Texto
    versao_gravada: Texto
    versao_repetida: Texto
    base_do_diff: Texto


class DescricaoDaFerramenta(Estrito):
    titulo: Texto
    descricao: Texto
    parametros: dict[Identificador, Texto]


class ConfiguracaoAgente(Estrito):
    servidor: Servidor
    banco: Banco
    limites: Limites
    vagas: Vagas
    blocos: BlocosVisiveis
    padroes: PadroesVisiveis
    curriculo: Curriculo
    proposta: RegrasDaProposta
    mascaras: Mascaras
    textos: TextosDaResposta
    erros: dict[Falha, Texto]
    ferramentas: dict[Identificador, DescricaoDaFerramenta]

    @model_validator(mode="after")
    def _toda_falha_tem_mensagem(self) -> ConfiguracaoAgente:
        faltando = set(Falha) - set(self.erros)
        if faltando:
            raise ValueError(f"falha sem mensagem: {sorted(faltando)}")
        return self

    @model_validator(mode="after")
    def _so_propoe_para_vaga_visivel(self) -> ConfiguracaoAgente:
        escondidos = set(self.proposta.estados) - set(self.vagas.estados_visiveis)
        if escondidos:
            raise ValueError(f"proposta aceita em estado que o agente nao ve: {sorted(escondidos)}")
        return self

    def exigir_marca_reconhecida(self, marcacao: Marcacao) -> None:
        padrao = re.compile(self.mascaras.marca.pattern, re.IGNORECASE)
        if not padrao.search(marcacao.abre) or not padrao.search(marcacao.fecha):
            raise ValueError("mascaras.marca nao reconhece a marcacao de texto nao confiavel")
        if padrao.search(marcacao.neutro):
            raise ValueError("mascaras.marca reconhece o texto neutro")


def fontes_escondidas(config: ConfiguracaoAgente) -> list[str]:
    if config.vagas.incluir_alertas_de_email:
        return []
    plataformas = carregar("alertas")["plataformas"].values()
    return sorted({plataforma["fonte"] for plataforma in plataformas})


def configuracao_agente(dados: dict | None = None) -> ConfiguracaoAgente:
    config = ConfiguracaoAgente.model_validate(dados if dados is not None else carregar("agente"))
    config.exigir_marca_reconhecida(configuracao_padroes().marcacao)
    return config
