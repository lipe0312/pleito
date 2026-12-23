from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from src.gerador.avaliador import (
    Avaliacao,
    Avaliador,
    Compilador,
    PassoDeCorte,
    PedidoDeGeracao,
    ResultadoPasso,
)
from src.gerador.compilar import compilar
from src.gerador.configuracao import ConfiguracaoGerador, configuracao_gerador
from src.gerador.erros import RespostaDescartada, SlotInvalido
from src.gerador.escape import texto_limpo
from src.gerador.gerar import ModoGeracao, MotivoSemIa, pedir_slots, versao_do_prompt
from src.gerador.registro import (
    agora,
    gravar_historico,
    gravar_tentativa,
    ler_historico,
    ler_json,
    reservar_tentativa,
)
from src.gerador.retorno import (
    codigo_da_violacao,
    retorno_de_descarte,
    retorno_de_melhoria,
    retorno_de_refacao,
    retorno_de_violacoes,
)
from src.gerador.selecao import slots_sem_ia
from src.gerador.servico import (
    BancoDaVaga,
    VersaoCriada,
    autor_da_geracao,
    historico_travado,
    publicar_avaliacao,
)
from src.llm.orcamento import OrcamentoEsgotado
from src.llm.roteador import ModeloIndisponivel, Roteador
from src.padroes.configuracao import ConfiguracaoPadroes, configuracao_padroes
from src.padroes.prompt import montar_prompt
from src.validador.configuracao import ConfiguracaoValidador, configuracao_validador
from src.validador.resultado import Resultado

__all__ = [
    "Estado",
    "Origem",
    "PassoDeCorte",
    "PedidoDeGeracao",
    "RefacaoRecusada",
    "ResultadoDoLaco",
    "ResultadoPasso",
    "Tentativa",
    "executar_laco",
    "refazer",
]

RegistrarPendencia = Callable[[str, str, str], None]


class Estado(StrEnum):
    APROVADO = "aprovado"
    CURRICULO_INVALIDO = "curriculo_invalido"
    ADIADO = "adiado"


class Origem(StrEnum):
    INICIAL = "inicial"
    VIOLACOES = "violacoes"
    DESCARTE = "descarte"
    MELHORIA = "melhoria"
    REFACAO = "refacao"


class RefacaoRecusada(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Tentativa:
    numero: int
    origem: Origem
    modo: ModoGeracao
    pasta: Path
    avaliacao: Avaliacao

    @property
    def resultado(self) -> Resultado | None:
        return self.avaliacao.resultado

    @property
    def slots(self) -> dict | None:
        return self.avaliacao.slots

    @property
    def nota(self) -> float | None:
        return self.avaliacao.nota

    @property
    def fracos(self) -> tuple[str, ...]:
        return self.avaliacao.fracos

    @property
    def corte(self) -> tuple[PassoDeCorte, ...]:
        return self.avaliacao.corte

    @property
    def descartada(self) -> str:
        return self.avaliacao.descartada


@dataclass(frozen=True, slots=True)
class ResultadoDoLaco:
    estado: Estado
    tentativas: tuple[Tentativa, ...]
    escolhida: int | None = None
    melhor: int | None = None
    interrompido: str = ""
    versao: VersaoCriada | None = None


@dataclass(slots=True)
class _Geracao:
    modo: ModoGeracao
    slots: dict | None = None
    motivo_sem_ia: MotivoSemIa | None = None
    prompt_versao: str = ""
    prompt_sha256: str = ""
    medida: dict = field(default_factory=dict)
    descartada: str = ""


@contextmanager
def _medindo(roteador: Roteador) -> Iterator[dict]:
    medida: dict = {}
    reservar, finalizar = roteador.reservar, roteador.finalizar

    def reservar_medindo(**dados):
        uso = reservar(**dados)
        medida.update(modelo=dados["modelo"], tier=dados["tier"])
        medida["custo_maximo_usd"] = str(dados["custo_maximo_usd"])
        return uso

    def finalizar_medindo(uso_id, entrada, saida, custo, status):
        medida.update(custo_usd=str(custo), tokens_entrada=entrada, tokens_saida=saida)
        return finalizar(uso_id, entrada, saida, custo, status)

    roteador.reservar, roteador.finalizar = reservar_medindo, finalizar_medindo
    try:
        yield medida
    finally:
        roteador.reservar, roteador.finalizar = reservar, finalizar


class _Laco:
    def __init__(
        self,
        pedido: PedidoDeGeracao,
        pasta: Path,
        roteador: Roteador | None,
        config: ConfiguracaoGerador,
        padroes: ConfiguracaoPadroes,
        validador: ConfiguracaoValidador,
        compilador: Compilador,
        registrar_pendencia: RegistrarPendencia | None,
        motivo: str,
        banco: BancoDaVaga | None,
    ) -> None:
        self.pedido = pedido
        self.pasta = pasta
        self.roteador = roteador
        self.config = config
        self.padroes = padroes
        self.registrar_pendencia = registrar_pendencia
        self.motivo = motivo
        self.banco = banco
        self.avaliador = Avaliador(pedido, config, padroes, validador, compilador)

    def rodar(self) -> ResultadoDoLaco:
        tentativas: list[Tentativa] = []
        origem = Origem.REFACAO if self.motivo else Origem.INICIAL
        retorno = ""
        melhoria_usada = False
        interrompido = ""
        for _ in range(self.config.laco.tentativas_max):
            try:
                geracao = self._gerar(retorno, primeira=not tentativas)
            except (OrcamentoEsgotado, ModeloIndisponivel) as erro:
                interrompido = type(erro).__name__
                break
            tentativa = self._processar(origem, geracao)
            tentativas.append(tentativa)
            if tentativa.modo is ModoGeracao.SEM_IA:
                break
            if tentativa.descartada:
                origem = Origem.DESCARTE
                retorno = retorno_de_descarte(tentativa.descartada, self.config, self.padroes)
                continue
            if not tentativa.resultado.aprovado:
                origem = Origem.VIOLACOES
                retorno = retorno_de_violacoes(
                    tentativa.resultado.bloqueios, self.config, self.padroes
                )
                continue
            if tentativa.nota < self.config.laco.nota_minima and not melhoria_usada:
                melhoria_usada = True
                origem = Origem.MELHORIA
                retorno = retorno_de_melhoria(list(tentativa.fracos), self.config, self.padroes)
                continue
            break
        return self._concluir(tuple(tentativas), interrompido)

    def _prompt(self, retorno: str) -> tuple[int, str]:
        prompt = montar_prompt(
            self.padroes,
            self.pedido.idioma,
            self.pedido.familia,
            self.pedido.texto_da_vaga,
            self.pedido.blocos,
            self.pedido.inventario,
        )
        partes = [prompt.texto]
        if self.motivo:
            partes.append(retorno_de_refacao(self.motivo, self.config, self.padroes))
        if retorno:
            partes.append(retorno)
        return prompt.versao, "\n\n".join(partes)

    def _sem_ia(self, motivo: MotivoSemIa) -> _Geracao:
        slots, _ = slots_sem_ia(
            self.pedido.familia,
            self.pedido.idioma,
            self.pedido.texto_da_vaga,
            self.pedido.blocos,
            self.pedido.inventario,
            self.config,
            self.padroes,
        )
        return _Geracao(modo=ModoGeracao.SEM_IA, slots=slots, motivo_sem_ia=motivo)

    def _gerar(self, retorno: str, primeira: bool) -> _Geracao:
        pode_cair_sem_ia = primeira and not self.motivo
        if self.roteador is None:
            if pode_cair_sem_ia:
                return self._sem_ia(MotivoSemIa.SEM_ROTEADOR)
            raise ModeloIndisponivel("sem roteador")
        versao, texto = self._prompt(retorno)
        versao_completa = versao_do_prompt(versao, texto)
        geracao = _Geracao(modo=ModoGeracao.IA, prompt_versao=versao_completa)
        geracao.prompt_sha256 = hashlib.sha256(texto.encode("utf-8")).hexdigest()
        with _medindo(self.roteador) as medida:
            geracao.medida = medida
            try:
                geracao.slots, _ = pedir_slots(
                    self.roteador,
                    texto,
                    versao_completa,
                    self.pedido.blocos,
                    self.pedido.inventario,
                    self.config,
                )
            except RespostaDescartada as erro:
                geracao.descartada = str(erro) or type(erro).__name__
            except ModeloIndisponivel:
                if not pode_cair_sem_ia:
                    raise
                return self._sem_ia(MotivoSemIa.MODELO_INDISPONIVEL)
            except OrcamentoEsgotado:
                if not pode_cair_sem_ia:
                    raise
                return self._sem_ia(MotivoSemIa.SEM_ORCAMENTO)
        return geracao

    def _processar(self, origem: Origem, geracao: _Geracao) -> Tentativa:
        numero, pasta = reservar_tentativa(self.pasta, self.config)
        avaliacao = self._avaliar(geracao, pasta)
        gravar_tentativa(pasta, numero, avaliacao, self._meta(origem, geracao), self.config)
        return Tentativa(numero, origem, geracao.modo, pasta, avaliacao)

    def _avaliar(self, geracao: _Geracao, pasta: Path) -> Avaliacao:
        if geracao.descartada:
            return Avaliacao(descartada=geracao.descartada)
        try:
            fonte = self.avaliador.montar_fonte(geracao.slots)
        except SlotInvalido as erro:
            return Avaliacao(slots=geracao.slots, descartada=str(erro))
        return self.avaliador.avaliar(fonte, pasta)

    def _meta(self, origem: Origem, geracao: _Geracao) -> dict:
        return {
            "origem": str(origem),
            "modo": str(geracao.modo),
            "motivo_sem_ia": str(geracao.motivo_sem_ia) if geracao.motivo_sem_ia else None,
            "motivo": self.motivo or None,
            "familia": self.pedido.familia,
            "idioma": self.pedido.idioma,
            "modelo": geracao.medida.get("modelo"),
            "tier": geracao.medida.get("tier"),
            "prompt_versao": geracao.prompt_versao or None,
            "prompt_sha256": geracao.prompt_sha256 or None,
            "custo_usd": geracao.medida.get("custo_usd", "0"),
            "custo_maximo_usd": geracao.medida.get("custo_maximo_usd"),
            "tokens_entrada": geracao.medida.get("tokens_entrada"),
            "tokens_saida": geracao.medida.get("tokens_saida"),
        }

    def _concluir(self, tentativas: tuple[Tentativa, ...], interrompido: str) -> ResultadoDoLaco:
        aprovadas = [t for t in tentativas if t.avaliacao.aprovada]
        if aprovadas:
            escolhida = max(aprovadas, key=lambda t: (t.nota or 0, -t.numero))
            meta = ler_json(escolhida.pasta / self.config.laco.arquivos.meta)
            versao = publicar_avaliacao(
                self.pedido,
                self.pasta,
                self.banco,
                escolhida.numero,
                escolhida.avaliacao,
                autor_da_geracao(meta, refacao=bool(self.motivo)),
                motivo=self.motivo,
                config=self.config,
            )
            return ResultadoDoLaco(
                Estado.APROVADO,
                tentativas,
                escolhida.numero,
                escolhida.numero,
                interrompido,
                versao,
            )
        melhor = min(
            tentativas,
            key=lambda t: (len(t.resultado.bloqueios) if t.resultado else float("inf"), t.numero),
            default=None,
        )
        numero = melhor.numero if melhor else None
        if interrompido:
            return ResultadoDoLaco(Estado.ADIADO, tentativas, None, numero, interrompido)
        if self.registrar_pendencia is not None:
            self.registrar_pendencia(*self._pendencia(tentativas, melhor))
        return ResultadoDoLaco(Estado.CURRICULO_INVALIDO, tentativas, None, numero)

    def _pendencia(
        self, tentativas: tuple[Tentativa, ...], melhor: Tentativa | None
    ) -> tuple[str, str, str]:
        codigos = []
        if melhor is not None and melhor.resultado is not None:
            codigos = list(dict.fromkeys(codigo_da_violacao(v) for v in melhor.resultado.bloqueios))
        elif melhor is not None:
            codigos = [Origem.DESCARTE.value]
        detalhe = f"{len(tentativas)} tentativas; violacoes da melhor: {', '.join(codigos)}"
        link = f"{self.config.laco.pasta_tentativas}/{melhor.numero}" if melhor is not None else ""
        return self.config.laco.categoria_pendencia, detalhe, link


def executar_laco(
    pedido: PedidoDeGeracao,
    pasta: Path,
    roteador: Roteador | None,
    *,
    motivo: str = "",
    config: ConfiguracaoGerador | None = None,
    padroes: ConfiguracaoPadroes | None = None,
    validador: ConfiguracaoValidador | None = None,
    compilador: Compilador = compilar,
    registrar_pendencia: RegistrarPendencia | None = None,
    banco: BancoDaVaga | None = None,
) -> ResultadoDoLaco:
    return _Laco(
        pedido,
        pasta,
        roteador,
        config or configuracao_gerador(),
        padroes or configuracao_padroes(),
        validador or configuracao_validador(),
        compilador,
        registrar_pendencia,
        motivo,
        banco,
    ).rodar()


def refazer(
    pedido: PedidoDeGeracao,
    pasta: Path,
    roteador: Roteador | None,
    motivo: str,
    *,
    config: ConfiguracaoGerador | None = None,
    padroes: ConfiguracaoPadroes | None = None,
    validador: ConfiguracaoValidador | None = None,
    compilador: Compilador = compilar,
    registrar_pendencia: RegistrarPendencia | None = None,
    banco: BancoDaVaga | None = None,
) -> ResultadoDoLaco:
    config = config or configuracao_gerador()
    with historico_travado(banco):
        historico = ler_historico(pasta, config)
        if not historico["versoes"]:
            raise RefacaoRecusada("sem versao anterior para refazer")
        if len(historico["refacoes"]) >= config.laco.refacoes_max:
            raise RefacaoRecusada(f"limite de {config.laco.refacoes_max} refacoes atingido")
        try:
            limpo = texto_limpo(motivo, config.laco.motivo_max_chars, "motivo")
        except SlotInvalido as erro:
            raise RefacaoRecusada(str(erro)) from erro
        pedida = {"motivo": limpo, "pedida_em": agora()}
        historico["refacoes"].append(pedida)
        gravar_historico(pasta, historico, config)
    resultado = executar_laco(
        pedido,
        pasta,
        roteador,
        motivo=limpo,
        config=config,
        padroes=padroes,
        validador=validador,
        compilador=compilador,
        registrar_pendencia=registrar_pendencia,
        banco=banco,
    )
    if resultado.estado is Estado.ADIADO and not resultado.tentativas:
        with historico_travado(banco):
            historico = ler_historico(pasta, config)
            if pedida in historico["refacoes"]:
                historico["refacoes"].remove(pedida)
            gravar_historico(pasta, historico, config)
    return resultado
