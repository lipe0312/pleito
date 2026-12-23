from __future__ import annotations

import hashlib
import shutil
import tempfile
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, closing, contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path

from psycopg import Connection
from pydantic import ValidationError
from pypdf import PdfReader

from src.db.versao_curriculo import (
    NovaVersao,
    Origem,
    RegistroVersao,
    registrar_versao,
    travar_versoes_da_vaga,
    ultima_versao,
)
from src.gerador.avaliador import Avaliacao, Avaliador, Compilador, Fonte, PedidoDeGeracao
from src.gerador.compilar import compilar
from src.gerador.configuracao import ConfiguracaoGerador, configuracao_gerador
from src.gerador.erros import IdiomaNaoSuportado, SlotInvalido, TechForaDoInventario
from src.gerador.esquema import esquema_dos_slots
from src.gerador.gerar import ModoGeracao
from src.gerador.registro import (
    arquivos_reversiveis,
    gravar_tentativa,
    ler_historico,
    pasta_da_tentativa,
    publicar,
    reservar_tentativa,
    resumo_das_regras,
)
from src.gerador.resposta import slots_da_resposta
from src.gerador.retorno import codigo_da_violacao
from src.padroes.configuracao import ConfiguracaoPadroes, configuracao_padroes
from src.validador.configuracao import ConfiguracaoValidador, configuracao_validador
from src.validador.resultado import CODIGOS, Regra, Violacao

SLOTS_INVALIDOS = "slots_invalidos"
FAMILIA_DESCONHECIDA = "familia_desconhecida"
IDIOMA_NAO_SUPORTADO = "idioma_nao_suportado"


class VersaoNaoValidada(ValueError):
    pass


class _Recusada(ValueError):
    def __init__(self, codigo: str, detalhe: str) -> None:
        super().__init__(detalhe)
        self.codigo = codigo


@dataclass(frozen=True, slots=True)
class Autor:
    origem: Origem
    modelo: str
    prompt_versao: str
    agente: str = ""

    def __post_init__(self) -> None:
        if (self.origem is Origem.AGENTE) != bool(self.agente):
            raise ValueError("nome do agente e obrigatorio na origem agente e proibido nas outras")


@dataclass(frozen=True, slots=True)
class BancoDaVaga:
    vaga_id: int
    abrir: Callable[[], Connection]


@dataclass(frozen=True, slots=True)
class VersaoCriada:
    id: int
    numero: int
    tentativa: int
    repetida: bool = False


@dataclass(frozen=True, slots=True)
class PropostaRecusada:
    codigos: tuple[str, ...]
    detalhe: str = ""
    violacoes: tuple[Violacao, ...] = ()


@dataclass(slots=True)
class _Reserva:
    numero: int
    commit_iniciado: bool = False


@contextmanager
def vaga_travada(banco: BancoDaVaga) -> Iterator[Connection]:
    with closing(banco.abrir()) as conexao:
        travar_versoes_da_vaga(conexao, banco.vaga_id)
        conexao.commit()
        yield conexao


def historico_travado(
    banco: BancoDaVaga | None,
) -> AbstractContextManager[Connection | None]:
    return nullcontext() if banco is None else vaga_travada(banco)


def _textos(valor: object) -> Iterator[str]:
    if isinstance(valor, str):
        yield valor
    elif isinstance(valor, dict):
        for filho in valor.values():
            yield from _textos(filho)
    elif isinstance(valor, list):
        for filho in valor:
            yield from _textos(filho)


def _conferir(pedido: PedidoDeGeracao, slots: object, config: ConfiguracaoGerador) -> dict:
    try:
        resposta = esquema_dos_slots(config).model_validate(slots)
    except ValidationError as erro:
        locais = [".".join(str(parte) for parte in item["loc"]) for item in erro.errors()]
        raise _Recusada(SLOTS_INVALIDOS, f"fora do esquema: {', '.join(locais)}") from erro
    textos = list(_textos(resposta.model_dump()))
    if any(marca in texto for marca in config.proposta.marcas_de_latex for texto in textos):
        raise _Recusada(CODIGOS[Regra.LATEX], "texto de slot nao aceita comando LaTeX")
    conferidos, _ = slots_da_resposta(resposta, pedido.blocos, pedido.inventario, config)
    return conferidos


def _fonte_da_proposta(avaliador: Avaliador, slots: object) -> Fonte | PropostaRecusada:
    pedido, config = avaliador.pedido, avaliador.config
    try:
        if pedido.familia not in avaliador.padroes.foco_sobre:
            raise _Recusada(FAMILIA_DESCONHECIDA, "familia fora de config/padroes_curriculo.yaml")
        fonte = avaliador.montar_fonte(_conferir(pedido, slots, config))
    except _Recusada as erro:
        codigo, detalhe = erro.codigo, str(erro)
    except IdiomaNaoSuportado as erro:
        codigo, detalhe = IDIOMA_NAO_SUPORTADO, str(erro)
    except TechForaDoInventario as erro:
        codigo, detalhe = CODIGOS[Regra.TECNOLOGIA], str(erro)
    except SlotInvalido as erro:
        codigo, detalhe = SLOTS_INVALIDOS, str(erro)
    else:
        return fonte if fonte.resultado.aprovado else _recusa(fonte.resultado.bloqueios)
    return PropostaRecusada((codigo,), detalhe[: config.laco.retorno.trecho_max_chars])


def _recusa(bloqueios: tuple[Violacao, ...]) -> PropostaRecusada:
    codigos = tuple(dict.fromkeys(codigo_da_violacao(v) for v in bloqueios))
    return PropostaRecusada(codigos=codigos, violacoes=bloqueios)


def _sha256(arquivo: Path) -> bytes:
    return hashlib.sha256(arquivo.read_bytes()).digest()


def _repetida(
    conexao: Connection,
    banco: BancoDaVaga,
    pasta: Path,
    proposta_sha256: str,
    config: ConfiguracaoGerador,
) -> VersaoCriada | None:
    ultima = ultima_versao(conexao, banco.vaga_id)
    if ultima is None or ultima.validacao.get("proposta_sha256") != proposta_sha256:
        return None
    tentativa = int(ultima.validacao["tentativa"])
    pdf = pasta_da_tentativa(pasta, tentativa, config) / f"{config.compilacao.nome_arquivo}.pdf"
    if not pdf.is_file() or _sha256(pdf) != ultima.hash_pdf:
        return None
    return VersaoCriada(ultima.id, ultima.numero, tentativa, repetida=True)


def _exigir_pasta_da_vaga(pasta: Path, banco: BancoDaVaga, config: ConfiguracaoGerador) -> None:
    if (pasta.parent.name, pasta.name) != (config.laco.pasta_vagas, str(banco.vaga_id)):
        raise ValueError("a pasta nao e a da vaga da versao")


def _publicar_na_raiz(
    pasta: Path,
    tentativa: int,
    versao: RegistroVersao | VersaoCriada,
    extras: dict,
    config: ConfiguracaoGerador,
) -> None:
    publicar(
        pasta,
        pasta_da_tentativa(pasta, tentativa, config),
        tentativa,
        extras | {"versao": versao.numero, "versao_id": versao.id},
        config,
    )


def _na_raiz(pasta: Path, versao: VersaoCriada, config: ConfiguracaoGerador) -> bool:
    publicadas = ler_historico(pasta, config)["versoes"]
    return any(publicada.get("versao_id") == versao.id for publicada in publicadas)


def _repetida_e_publicada(
    conexao: Connection,
    banco: BancoDaVaga,
    pasta: Path,
    proposta_sha256: str,
    extras: dict,
    config: ConfiguracaoGerador,
) -> VersaoCriada | None:
    repetida = _repetida(conexao, banco, pasta, proposta_sha256, config)
    if repetida is not None and not _na_raiz(pasta, repetida, config):
        with arquivos_reversiveis(pasta, config):
            _publicar_na_raiz(pasta, repetida.tentativa, repetida, extras, config)
    return repetida


def _gravar_versao(
    conexao: Connection,
    pedido: PedidoDeGeracao,
    pasta: Path,
    banco: BancoDaVaga,
    reserva: _Reserva,
    avaliacao: Avaliacao,
    autor: Autor,
    extras: dict,
    config: ConfiguracaoGerador,
) -> VersaoCriada:
    numero = reserva.numero
    origem = pasta_da_tentativa(pasta, numero, config)
    nome = config.compilacao.nome_arquivo
    pdf = origem / f"{nome}.pdf"
    relativa = origem.relative_to(pasta.parent.parent).as_posix()
    registro = registrar_versao(
        conexao,
        NovaVersao(
            vaga_id=banco.vaga_id,
            familia=pedido.familia,
            idioma=pedido.idioma,
            caminho_tex=f"{relativa}/{nome}.tex",
            caminho_pdf=f"{relativa}/{nome}.pdf",
            hash_pdf=_sha256(pdf),
            paginas=len(PdfReader(pdf).pages),
            prompt_versao=autor.prompt_versao,
            modelo=autor.modelo,
            origem=autor.origem,
            agente=autor.agente or None,
            validacao=resumo_das_regras(avaliacao.resultado)
            | {
                "nota": avaliacao.nota,
                "tentativa": numero,
                "proposta_sha256": avaliacao.proposta_sha256,
            },
        ),
    )
    with arquivos_reversiveis(pasta, config):
        _publicar_na_raiz(pasta, numero, registro, extras, config)
        reserva.commit_iniciado = True
        conexao.commit()
    return VersaoCriada(registro.id, registro.numero, numero)


def _extras(pedido: PedidoDeGeracao, motivo: str) -> dict:
    return {"familia": pedido.familia, "idioma": pedido.idioma, "motivo": motivo or None}


def publicar_avaliacao(
    pedido: PedidoDeGeracao,
    pasta: Path,
    banco: BancoDaVaga | None,
    numero: int,
    avaliacao: Avaliacao,
    autor: Autor,
    *,
    motivo: str = "",
    config: ConfiguracaoGerador,
) -> VersaoCriada | None:
    if not avaliacao.aprovada:
        raise VersaoNaoValidada("so avaliacao aprovada pelo validador vira versao")
    extras = _extras(pedido, motivo)
    if banco is None:
        publicar(pasta, pasta_da_tentativa(pasta, numero, config), numero, extras, config)
        return None
    _exigir_pasta_da_vaga(pasta, banco, config)
    with vaga_travada(banco) as conexao:
        repetida = _repetida_e_publicada(
            conexao, banco, pasta, avaliacao.proposta_sha256, extras, config
        )
        return repetida or _gravar_versao(
            conexao, pedido, pasta, banco, _Reserva(numero), avaliacao, autor, extras, config
        )


@contextmanager
def _tentativa_da_proposta(
    pasta: Path, temporaria: Path, config: ConfiguracaoGerador
) -> Iterator[_Reserva]:
    novas = [p for p in (pasta / config.laco.pasta_tentativas, pasta) if not p.exists()]
    numero, destino = reservar_tentativa(pasta, config)
    reserva = _Reserva(numero)
    try:
        shutil.copytree(temporaria, destino, dirs_exist_ok=True)
        yield reserva
    except BaseException:
        if not reserva.commit_iniciado:
            shutil.rmtree(destino, ignore_errors=True)
            for vazia in novas:
                if vazia.is_dir() and not any(vazia.iterdir()):
                    vazia.rmdir()
        raise


def propor_versao(
    pedido: PedidoDeGeracao,
    pasta: Path,
    banco: BancoDaVaga,
    slots: object,
    autor: Autor,
    *,
    config: ConfiguracaoGerador | None = None,
    padroes: ConfiguracaoPadroes | None = None,
    validador: ConfiguracaoValidador | None = None,
    compilador: Compilador = compilar,
) -> VersaoCriada | PropostaRecusada:
    config = config or configuracao_gerador()
    _exigir_pasta_da_vaga(pasta, banco, config)
    avaliador = Avaliador(
        pedido,
        config,
        padroes or configuracao_padroes(),
        validador or configuracao_validador(),
        compilador,
    )
    fonte = _fonte_da_proposta(avaliador, slots)
    if isinstance(fonte, PropostaRecusada):
        return fonte
    with closing(banco.abrir()) as conexao:
        repetida = _repetida(conexao, banco, pasta, fonte.proposta_sha256, config)
    if repetida is not None and _na_raiz(pasta, repetida, config):
        return repetida
    extras = _extras(pedido, "")
    pasta.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        dir=pasta.parent, prefix=config.proposta.prefixo_temporario
    ) as nome:
        temporaria = Path(nome)
        avaliacao = avaliador.avaliar(fonte, temporaria)
        if not avaliacao.aprovada:
            return _recusa(avaliacao.resultado.bloqueios)
        with vaga_travada(banco) as conexao:
            repetida = _repetida_e_publicada(
                conexao, banco, pasta, avaliacao.proposta_sha256, extras, config
            )
            if repetida is not None:
                return repetida
            with _tentativa_da_proposta(pasta, temporaria, config) as reserva:
                gravar_tentativa(
                    pasta_da_tentativa(pasta, reserva.numero, config),
                    reserva.numero,
                    avaliacao,
                    {
                        "origem": str(autor.origem),
                        "modo": str(ModoGeracao.IA),
                        "agente": autor.agente or None,
                        "familia": pedido.familia,
                        "idioma": pedido.idioma,
                        "modelo": autor.modelo,
                        "prompt_versao": autor.prompt_versao,
                    },
                    config,
                )
                return _gravar_versao(
                    conexao,
                    pedido,
                    pasta,
                    banco,
                    reserva,
                    avaliacao,
                    autor,
                    extras,
                    config,
                )


def autor_da_geracao(meta: dict, refacao: bool) -> Autor:
    modo = str(meta["modo"])
    return Autor(
        origem=Origem.REFEITA if refacao else Origem.GERADA,
        modelo=meta.get("modelo") or modo,
        prompt_versao=meta.get("prompt_versao") or modo,
    )
