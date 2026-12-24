from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass

from pydantic import ValidationError

from src.conteudo.modelo import Estrito
from src.gerador.configuracao import configuracao_gerador
from src.mcp_pleito.configuracao import ConfiguracaoAgente
from src.mcp_pleito.contexto import Contexto
from src.mcp_pleito.erros import ErroDaFerramenta, Falha
from src.mcp_pleito.ferramentas import Assunto, Ferramenta, ferramentas_do_pleito
from src.mcp_pleito.fonte import FonteDeDados
from src.mcp_pleito.privacidade import Mascara
from src.padroes.configuracao import configuracao_padroes

registro = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Resposta:
    texto: str
    erro: bool


def _em_json(dados: object) -> str:
    return json.dumps(dados, ensure_ascii=False)


class Atendente:
    def __init__(self, config: ConfiguracaoAgente, fonte: FonteDeDados) -> None:
        self.config = config
        self._contexto = Contexto(config, configuracao_padroes(), configuracao_gerador(), fonte)
        self.ferramentas = ferramentas_do_pleito(self._contexto)

    def _ferramenta(self, nome: str) -> Ferramenta:
        ferramenta = self.ferramentas.get(nome)
        if ferramenta is None:
            raise ErroDaFerramenta(Falha.FERRAMENTA_DESCONHECIDA)
        return ferramenta

    def _entrada(self, ferramenta: Ferramenta, argumentos: Mapping[str, object]) -> Estrito:
        try:
            return ferramenta.entrada.model_validate(dict(argumentos))
        except ValidationError:
            raise ErroDaFerramenta(Falha.ENTRADA_INVALIDA) from None

    def _mascara(self, assunto: Assunto) -> Mascara:
        identidade = None
        if assunto is not Assunto.REGRAS:
            identidade = self._contexto.fonte.identidade()
        if identidade is None and assunto is Assunto.CURRICULO:
            raise ErroDaFerramenta(Falha.CABECALHO_AUSENTE)
        return Mascara(
            self.config,
            self._contexto.padroes.marcacao,
            identidade,
            texto_de_vaga=assunto is Assunto.VAGA,
        )

    def _responder(self, nome: str, argumentos: Mapping[str, object]) -> str:
        ferramenta = self._ferramenta(nome)
        entrada = self._entrada(ferramenta, argumentos)
        mascara = self._mascara(ferramenta.assunto)
        dados = mascara.varrer(ferramenta.executar(self._contexto, mascara, entrada))
        texto = _em_json({**dados, "cortado": mascara.cortou})
        if len(texto) > self.config.limites.resposta_max_chars:
            raise ErroDaFerramenta(Falha.RESPOSTA_GRANDE)
        return texto

    def _recusar(self, falha: Falha) -> Resposta:
        return Resposta(_em_json({"erro": falha.value, "mensagem": self.config.erros[falha]}), True)

    def atender(self, nome: str, argumentos: Mapping[str, object] | None) -> Resposta:
        conhecida = nome if nome in self.ferramentas else Falha.FERRAMENTA_DESCONHECIDA.value
        try:
            texto = self._responder(nome, argumentos or {})
        except ErroDaFerramenta as erro:
            registro.info("ferramenta=%s falha=%s", conhecida, erro.falha.value)
            return self._recusar(erro.falha)
        except Exception as erro:
            registro.error("ferramenta=%s excecao=%s", conhecida, type(erro).__name__)
            return self._recusar(Falha.FALHA_INTERNA)
        registro.info("ferramenta=%s ok", conhecida)
        return Resposta(texto, False)
