from __future__ import annotations

import json
from pathlib import Path

import yaml

from src.conteudo.arquivo import ler_blocos, ler_inventario
from src.conteudo.configuracao import configuracao_conteudo
from src.conteudo.modelo import Blocos, Inventario
from src.gerador.avaliador import PedidoDeGeracao
from src.gerador.configuracao import ConfiguracaoGerador, configuracao_gerador
from src.gerador.erros import TravadoInvalido
from src.gerador.travado import Travado, carregar_travado
from src.mcp_pleito.erros import ErroDaFerramenta, Falha
from src.mcp_pleito.fonte import CurriculoGravado, Identidade, VagaLida
from src.validador.analise import Vaga
from src.validador.dados import carregar_banco, carregar_vocabulario


def identidade_do_travado(travado: Travado) -> Identidade:
    cabecalho = travado.cabecalho
    return Identidade(
        nome=cabecalho.nome,
        email=cabecalho.email,
        telefone=cabecalho.telefone,
        localizacoes=tuple(cabecalho.localizacao.values()),
    )


def curriculo_dos_registros(
    historico: dict, slots: dict, violacoes: list, diff: dict
) -> CurriculoGravado | None:
    versoes = historico.get("versoes") or []
    if not versoes:
        return None
    ultima = versoes[-1]
    tem_anterior = diff.get("tentativa_anterior") is not None
    return CurriculoGravado(
        versao=int(ultima["versao"]),
        total_de_versoes=len(versoes),
        familia=str(ultima.get("familia", "")),
        idioma=str(ultima.get("idioma", "")),
        criada_em=str(ultima.get("criada_em", "")),
        slots=slots,
        violacoes=violacoes,
        diferencas=diff.get("slots", {}) if tem_anterior else {},
    )


class ArquivosDoPleito:
    def __init__(self, pasta_dados: Path, json_max_bytes: int) -> None:
        self._dados = pasta_dados
        self._json_max_bytes = json_max_bytes
        self._gerador: ConfiguracaoGerador = configuracao_gerador()
        self._conteudo = configuracao_conteudo()

    def identidade(self) -> Identidade | None:
        try:
            travado = carregar_travado(self._dados, self._conteudo, self._gerador)
        except TravadoInvalido:
            return None
        return identidade_do_travado(travado)

    def conteudo(self) -> tuple[Blocos, Inventario] | None:
        try:
            blocos = ler_blocos(self._dados, self._conteudo)
            inventario = ler_inventario(self._dados, self._conteudo)
        except (OSError, ValueError, yaml.YAMLError):
            raise ErroDaFerramenta(Falha.DADOS_ILEGIVEIS) from None
        if blocos is None or inventario is None:
            return None
        return blocos, inventario

    def pedido(self, vaga: VagaLida, familia: str, idioma: str) -> PedidoDeGeracao:
        conteudo = self.conteudo()
        if conteudo is None:
            raise ErroDaFerramenta(Falha.CONTEUDO_AUSENTE)
        blocos, inventario = conteudo
        try:
            return PedidoDeGeracao(
                familia=familia,
                idioma=idioma,
                vaga=Vaga(empresa=vaga.empresa or "", descricao=vaga.descricao, titulo=vaga.titulo),
                blocos=blocos,
                inventario=inventario,
                travado=carregar_travado(self._dados, self._conteudo, self._gerador),
                banco=carregar_banco(self._dados),
                vocabulario=carregar_vocabulario(self._dados),
            )
        except TravadoInvalido:
            raise ErroDaFerramenta(Falha.CABECALHO_AUSENTE) from None
        except (OSError, ValueError, yaml.YAMLError):
            raise ErroDaFerramenta(Falha.DADOS_ILEGIVEIS) from None

    def _json(self, caminho: Path, tipo: type, vazio: object) -> object:
        if caminho.is_symlink() or not caminho.is_file():
            return vazio
        if caminho.stat().st_size > self._json_max_bytes:
            raise ValueError("arquivo maior que o limite")
        lido = json.loads(caminho.read_text(encoding="utf-8"))
        if not isinstance(lido, tipo):
            raise ValueError("arquivo fora do formato")
        return lido

    def _registros(self, pasta: Path) -> CurriculoGravado | None:
        laco = self._gerador.laco
        nomes = laco.arquivos
        historico = self._json(pasta / nomes.historico, dict, {})
        if not historico.get("versoes"):
            return None
        tentativas = pasta / laco.pasta_tentativas
        tentativa = tentativas / str(int(historico["versoes"][-1]["tentativa"]))
        if tentativas.is_symlink() or tentativa.is_symlink():
            raise ValueError("pasta de tentativa fora do lugar")
        return curriculo_dos_registros(
            historico,
            self._json(tentativa / nomes.slots, dict, {}),
            self._json(pasta / nomes.validacao, list, []),
            self._json(pasta / nomes.diff, dict, {}),
        )

    def curriculo(self, vaga_id: int) -> CurriculoGravado | None:
        pasta = self._dados / self._gerador.laco.pasta_vagas / str(int(vaga_id))
        if pasta.is_symlink() or not pasta.is_dir():
            return None
        try:
            return self._registros(pasta)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            raise ErroDaFerramenta(Falha.DADOS_ILEGIVEIS) from None
