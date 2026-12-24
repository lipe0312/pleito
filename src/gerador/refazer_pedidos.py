from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from psycopg import Connection

from src.config import ambiente, carregar
from src.db.conexao import conectar
from src.db.flags import SistemaDesativado, exigir_sistema_ativo
from src.db.pedidos_refacao import (
    ACAO_ATENDIDA,
    ACAO_RECUSADA,
    FilaNoBanco,
    PedidoPendente,
    SituacaoDaVaga,
)
from src.gerador.__main__ import montar_pedido, pasta_da_vaga
from src.gerador.configuracao import configuracao_gerador
from src.gerador.laco import Estado, RefacaoRecusada, ResultadoDoLaco, refazer
from src.gerador.pendencia import VagaInexistente, carregar_vaga, inserir_pendencia
from src.gerador.servico import BancoDaVaga
from src.llm.roteador import Roteador
from src.validador.analise import Vaga

AGUARDANDO = "aguardando_aprovacao"


class Fila(Protocol):
    def pendentes(self) -> list[PedidoPendente]: ...

    def reservar(self, pedido: PedidoPendente) -> bool: ...

    def liberar(self, pedido: PedidoPendente) -> None: ...

    def situacao(self, pedido: PedidoPendente) -> SituacaoDaVaga | None: ...

    def encerrar(self, pedido: PedidoPendente, acao: str, detalhe: dict) -> None: ...


@dataclass(frozen=True, slots=True)
class Desfecho:
    acao: str | None
    detalhe: dict
    aviso: str


Gerar = Callable[[PedidoPendente, SituacaoDaVaga], Desfecho]


def _recusado(motivo: str) -> Desfecho:
    return Desfecho(ACAO_RECUSADA, {"motivo": motivo}, f"recusado: {motivo}")


def _sem_sentido(pedido: PedidoPendente, situacao: SituacaoDaVaga | None) -> str | None:
    if situacao is None:
        return "a vaga ou o curriculo dela nao existe mais"
    if situacao.descartada:
        return "a vaga foi descartada"
    if situacao.estado != AGUARDANDO or situacao.aprovada:
        return "a vaga nao aguarda mais decisao"
    if situacao.ultima_versao_id != pedido.versao_id:
        return "ja existe uma versao mais nova que a do pedido"
    return None


def _desfecho_do_laco(resultado: ResultadoDoLaco) -> Desfecho:
    if resultado.estado is Estado.ADIADO and not resultado.tentativas:
        aviso = f"modelo indisponivel ({resultado.interrompido}): o pedido continua na fila"
        return Desfecho(None, {}, aviso)
    if resultado.estado is Estado.ADIADO:
        return _recusado(f"geracao interrompida por {resultado.interrompido}")
    if resultado.versao is None:
        return _recusado("nenhuma tentativa passou no validador")
    if resultado.versao.repetida:
        return _recusado("a geracao saiu igual a versao atual")
    detalhe = {"versao_id": resultado.versao.id, "numero": resultado.versao.numero}
    return Desfecho(ACAO_ATENDIDA, detalhe, f"atendido: versao {resultado.versao.numero}")


def gerar_pelo_laco(
    pasta_dados: Path,
    carregar_a_vaga: Callable[[int], Vaga],
    criar_roteador: Callable[[], Roteador],
    registrar_pendencia: Callable[[int, str, str, str], None],
    abrir_banco: Callable[[], Connection],
) -> Gerar:
    def gerar(pedido: PedidoPendente, situacao: SituacaoDaVaga) -> Desfecho:
        config = configuracao_gerador()
        prefixo = f"{config.laco.pasta_vagas}/{pedido.vaga_id}"

        def pendencia(categoria: str, detalhe: str, link: str) -> None:
            registrar_pendencia(pedido.vaga_id, categoria, detalhe, f"{prefixo}/{link}")

        try:
            entrada = montar_pedido(
                pasta_dados,
                lambda: carregar_a_vaga(pedido.vaga_id),
                situacao.familia,
                situacao.idioma,
                config,
            )
            if entrada is None:
                return Desfecho(
                    None, {}, "blocos ou inventario ausentes: o pedido continua na fila"
                )
            resultado = refazer(
                entrada,
                pasta_da_vaga(pasta_dados, pedido.vaga_id, config),
                criar_roteador(),
                pedido.motivo,
                config=config,
                registrar_pendencia=pendencia,
                banco=BancoDaVaga(pedido.vaga_id, abrir_banco),
            )
        except (RefacaoRecusada, VagaInexistente) as erro:
            return _recusado(str(erro))
        return _desfecho_do_laco(resultado)

    return gerar


def _atender(fila: Fila, pedido: PedidoPendente, gerar: Gerar) -> str:
    situacao = fila.situacao(pedido)
    impedimento = _sem_sentido(pedido, situacao)
    desfecho = _recusado(impedimento) if impedimento else gerar(pedido, situacao)
    if desfecho.acao is not None:
        fila.encerrar(pedido, desfecho.acao, desfecho.detalhe)
    return desfecho.aviso


def refazer_pedidos(
    fila: Fila,
    gerar: Gerar,
    verificar_ativo: Callable[[], None],
    avisar: Callable[[str], None],
) -> int:
    try:
        verificar_ativo()
    except SistemaDesativado:
        avisar("sistema desativado: os pedidos continuam na fila")
        return 0
    pedidos = fila.pendentes()
    if not pedidos:
        avisar("nenhum pedido de nova versao na fila")
    codigo = 0
    for pedido in pedidos:
        if not fila.reservar(pedido):
            continue
        try:
            avisar(f"vaga {pedido.vaga_id}: {_atender(fila, pedido, gerar)}")
        except Exception as erro:
            codigo = 1
            avisar(
                f"vaga {pedido.vaga_id}: falhou ({type(erro).__name__}), "
                "o pedido continua na fila"
            )
        finally:
            fila.liberar(pedido)
    return codigo


def main() -> None:
    def abrir() -> Connection:
        return conectar("app")

    fila = FilaNoBanco(abrir, carregar("painel")["aprovacao"]["ator"])
    gerar = gerar_pelo_laco(ambiente().dados, carregar_vaga, Roteador, inserir_pendencia, abrir)
    raise SystemExit(refazer_pedidos(fila, gerar, exigir_sistema_ativo, print))


if __name__ == "__main__":
    main()
