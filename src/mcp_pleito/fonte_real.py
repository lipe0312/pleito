from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import TypeVar
from zoneinfo import ZoneInfo

import psycopg

from src.config import ambiente, carregar
from src.db.conexao import ConfiguracaoBancoInvalida, conectar
from src.db.versao_curriculo import Origem, travar_versoes_da_vaga
from src.gerador.avaliador import Compilador, PedidoDeGeracao
from src.gerador.compilar import MotorAusente, compilar
from src.gerador.registro import pasta_da_tentativa, violacoes_em_json
from src.gerador.selecao import slots_sem_ia
from src.gerador.servico import (
    Autor,
    BancoDaVaga,
    PropostaRecusada,
    VersaoCriada,
    propor_versao,
)
from src.mcp_pleito.arquivos import ArquivosDoPleito
from src.mcp_pleito.configuracao import ConfiguracaoAgente, fontes_escondidas
from src.mcp_pleito.consultas import (
    consultar_sistema_ativo,
    consultar_vaga,
    consultar_vagas,
    pedir_pendencia,
)
from src.mcp_pleito.contato import CONTATO_NO_TEXTO, DetectorDeContato
from src.mcp_pleito.cota import Cota, Reserva
from src.mcp_pleito.erros import ErroDaFerramenta, Falha
from src.mcp_pleito.fonte import (
    FiltroDeVagas,
    PropostaNegada,
    VagaLida,
    VagasLidas,
    VersaoProposta,
)
from src.padroes.configuracao import configuracao_padroes
from src.validador.configuracao import configuracao_validador
from src.validador.resultado import Resultado

T = TypeVar("T")
registro = logging.getLogger(__name__)


def _falha_do_banco(erro: psycopg.Error) -> Falha:
    recusa_da_vaga = isinstance(erro, psycopg.errors.CheckViolation)
    if recusa_da_vaga and not erro.diag.constraint_name:
        return Falha.VAGA_FECHADA
    return Falha.BANCO_INDISPONIVEL


class FonteReal(ArquivosDoPleito):
    def __init__(
        self,
        config: ConfiguracaoAgente,
        pasta_dados: Path | None = None,
        compilador: Compilador = compilar,
    ) -> None:
        super().__init__(pasta_dados or ambiente().dados, config.limites.json_max_bytes)
        self._componente = config.banco.componente
        self._estados = config.vagas.estados_visiveis
        self._dias_max = config.limites.dias_max
        self._escondidas = fontes_escondidas(config)
        self._fuso = ZoneInfo(carregar("painel")["fuso"])
        self._proposta = config.proposta
        self._config = config
        self._cota = Cota(self._dados, config.proposta)
        self._compilador = compilador

    def _dia_de(self, momento: datetime) -> date:
        return momento.astimezone(self._fuso).date()

    def _ler_banco(self, consulta: Callable[[psycopg.Connection], T]) -> T:
        try:
            with conectar(self._componente) as conexao:
                conexao.read_only = True
                return consulta(conexao)
        except ConfiguracaoBancoInvalida:
            raise ErroDaFerramenta(Falha.BANCO_SEM_ACESSO) from None
        except psycopg.Error:
            raise ErroDaFerramenta(Falha.BANCO_INDISPONIVEL) from None

    def vagas(self, filtro: FiltroDeVagas) -> VagasLidas:
        return self._ler_banco(
            lambda conexao: consultar_vagas(
                conexao, filtro, self._estados, self._escondidas, self._dia_de
            )
        )

    def vaga(self, vaga_id: int, dias: int) -> VagaLida | None:
        return self._ler_banco(
            lambda conexao: consultar_vaga(
                conexao, vaga_id, dias, self._estados, self._escondidas, self._dia_de
            )
        )

    def sistema_ativo(self) -> bool:
        return self._ler_banco(consultar_sistema_ativo)

    def _exigir_que_aceite_proposta(self, conexao: psycopg.Connection, vaga_id: int) -> None:
        if not consultar_sistema_ativo(conexao):
            raise ErroDaFerramenta(Falha.SISTEMA_DESATIVADO)
        aberta = consultar_vaga(
            conexao,
            vaga_id,
            self._dias_max,
            self._proposta.estados,
            self._escondidas,
            self._dia_de,
        )
        if aberta is None:
            raise ErroDaFerramenta(Falha.VAGA_FECHADA)

    def _abrir_para_gravar(self, vaga_id: int) -> psycopg.Connection:
        conexao = conectar(self._componente)
        try:
            travar_versoes_da_vaga(conexao, vaga_id)
            self._exigir_que_aceite_proposta(conexao, vaga_id)
            conexao.rollback()
        except BaseException:
            conexao.close()
            raise
        return conexao

    def _abrir_pendencia(self, vaga_id: int) -> None:
        try:
            with conectar(self._componente) as conexao:
                pedir_pendencia(conexao, vaga_id, self._proposta.agente)
        except (ConfiguracaoBancoInvalida, psycopg.Error) as erro:
            registro.warning("pendencia_nao_aberta excecao=%s", type(erro).__name__)

    def _reservar(self, vaga_id: int) -> Reserva:
        try:
            return self._cota.reservar(vaga_id)
        except ErroDaFerramenta as erro:
            if erro.falha is Falha.LIMITE_DA_VAGA:
                self._abrir_pendencia(vaga_id)
            raise

    def _base(self, pedido: PedidoDeGeracao) -> dict:
        try:
            base, _ = slots_sem_ia(
                pedido.familia,
                pedido.idioma,
                "",
                pedido.blocos,
                pedido.inventario,
                self._gerador,
                configuracao_padroes(),
            )
        except ValueError:
            raise ErroDaFerramenta(Falha.DADOS_ILEGIVEIS) from None
        return base

    def _pasta_da_vaga(self, vaga_id: int) -> Path:
        pasta = self._dados / self._gerador.laco.pasta_vagas / str(int(vaga_id))
        if pasta.is_symlink():
            raise ErroDaFerramenta(Falha.DADOS_ILEGIVEIS)
        return pasta

    def _pelo_servico(
        self, pedido: PedidoDeGeracao, vaga_id: int, slots: object, reserva: Reserva
    ) -> VersaoCriada | PropostaRecusada:
        autor = Autor(
            origem=Origem.AGENTE,
            modelo=self._proposta.modelo,
            prompt_versao=self._proposta.prompt_versao,
            agente=self._proposta.agente,
        )
        try:
            return propor_versao(
                pedido,
                self._pasta_da_vaga(vaga_id),
                BancoDaVaga(vaga_id, lambda: self._abrir_para_gravar(vaga_id)),
                slots,
                autor,
                config=self._gerador,
                compilador=self._compilador,
            )
        except MotorAusente:
            self._cota.devolver(reserva)
            raise ErroDaFerramenta(Falha.COMPILADOR_AUSENTE) from None
        except ConfiguracaoBancoInvalida:
            raise ErroDaFerramenta(Falha.BANCO_SEM_ACESSO) from None
        except psycopg.Error as erro:
            raise ErroDaFerramenta(_falha_do_banco(erro)) from None

    def _recusa_por_contato(
        self, pedido: PedidoDeGeracao, slots: object, reserva: Reserva
    ) -> PropostaNegada | None:
        detector = DetectorDeContato(
            self._config, configuracao_validador(), pedido.blocos, pedido.inventario
        )
        nomes = detector.slots_com_contato(slots, self._gerador)
        if not nomes:
            return None
        return PropostaNegada(
            codigos=(CONTATO_NO_TEXTO,),
            detalhe=", ".join(nomes),
            violacoes=[],
            tentativas_restantes=reserva.restantes,
        )

    def _gravados(self, vaga_id: int, tentativa: int) -> tuple[dict, float | None]:
        nomes = self._gerador.laco.arquivos
        pasta = pasta_da_tentativa(self._pasta_da_vaga(vaga_id), tentativa, self._gerador)
        try:
            slots = self._json(pasta / nomes.slots, dict, {})
            return slots, self._json(pasta / nomes.meta, dict, {}).get("nota")
        except (OSError, ValueError):
            raise ErroDaFerramenta(Falha.DADOS_ILEGIVEIS) from None

    def propor(
        self, vaga: VagaLida, familia: str, idioma: str, slots: object
    ) -> VersaoProposta | PropostaNegada:
        pedido = self.pedido(vaga, familia, idioma)
        base = self._base(pedido)
        reserva = self._reservar(vaga.id)
        com_contato = self._recusa_por_contato(pedido, slots, reserva)
        if com_contato is not None:
            return com_contato
        resultado = self._pelo_servico(pedido, vaga.id, slots, reserva)
        if isinstance(resultado, PropostaRecusada):
            return PropostaNegada(
                codigos=resultado.codigos,
                detalhe=resultado.detalhe,
                violacoes=violacoes_em_json(Resultado(resultado.violacoes)),
                tentativas_restantes=reserva.restantes,
            )
        finais, nota = self._gravados(vaga.id, resultado.tentativa)
        return VersaoProposta(
            numero=resultado.numero,
            repetida=resultado.repetida,
            nota=nota,
            slots=finais,
            base=base,
            tentativas_restantes=reserva.restantes,
        )
