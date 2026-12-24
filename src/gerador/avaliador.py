from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from src.conteudo.modelo import Blocos, Inventario
from src.gerador.compilar import CompilacaoFalhou, PaginasDemais
from src.gerador.configuracao import ConfiguracaoGerador, SlotEntradas, SlotTexto
from src.gerador.corte import PASSOS, Ajustes, Candidato, ContextoDoCorte, aplicar_ajustes
from src.gerador.renderizar import renderizar
from src.gerador.retorno import codigo_da_violacao
from src.gerador.selecao import techs_da_vaga
from src.gerador.travado import Travado
from src.padroes.configuracao import ConfiguracaoPadroes
from src.padroes.rubrica import CurriculoAvaliado, avaliar
from src.validador.analise import ContextoConteudo, Vaga
from src.validador.banco import BancoTecnologias
from src.validador.configuracao import ConfiguracaoValidador
from src.validador.resultado import Regra, Resultado
from src.validador.validar import validar_curriculo, validar_fonte
from src.validador.vocabulario import Vocabulario

Compilador = Callable[[str, Path, ConfiguracaoGerador], Path]


class ResultadoPasso(StrEnum):
    SEM_EFEITO = "sem_efeito"
    RECUSADO = "recusado"
    AINDA_ESTOURA = "ainda_estoura"
    RESOLVEU = "resolveu"


@dataclass(frozen=True, slots=True)
class PedidoDeGeracao:
    familia: str
    idioma: str
    vaga: Vaga
    blocos: Blocos
    inventario: Inventario
    travado: Travado
    banco: BancoTecnologias | None = None
    vocabulario: Vocabulario | None = None

    @property
    def texto_da_vaga(self) -> str:
        return "\n".join(parte for parte in (self.vaga.titulo, self.vaga.descricao) if parte)


@dataclass(frozen=True, slots=True)
class PassoDeCorte:
    passo: int
    nome: str
    resultado: ResultadoPasso
    regras: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Fonte:
    slots: dict
    tex: str
    resultado: Resultado
    proposta_sha256: str


@dataclass(frozen=True, slots=True)
class Avaliacao:
    slots: dict | None = None
    resultado: Resultado | None = None
    nota: float | None = None
    fracos: tuple[str, ...] = ()
    corte: tuple[PassoDeCorte, ...] = ()
    descartada: str = ""
    proposta_sha256: str = ""

    @property
    def aprovada(self) -> bool:
        return self.resultado is not None and self.resultado.aprovado


class Avaliador:
    def __init__(
        self,
        pedido: PedidoDeGeracao,
        config: ConfiguracaoGerador,
        padroes: ConfiguracaoPadroes,
        validador: ConfiguracaoValidador,
        compilador: Compilador,
    ) -> None:
        self.pedido = pedido
        self.config = config
        self.padroes = padroes
        self.validador = validador
        self.compilador = compilador
        self.techs_vaga = techs_da_vaga(pedido.texto_da_vaga, pedido.inventario)
        self.contexto = ContextoConteudo(
            blocos=pedido.blocos,
            vaga=pedido.vaga,
            padroes=padroes,
            travado=pedido.travado,
            idioma=pedido.idioma,
            banco=pedido.banco,
            vocabulario=pedido.vocabulario,
        )
        self.contexto_do_corte = ContextoDoCorte(
            idioma=pedido.idioma,
            blocos=pedido.blocos,
            techs_vaga=self.techs_vaga,
            config=config,
            validador=validador,
        )

    def montar_fonte(self, slots: dict) -> Fonte:
        tex = self._montar(Candidato(slots, Ajustes()))
        identidade = json.dumps([self.pedido.familia, self.pedido.idioma, tex])
        return Fonte(
            slots=slots,
            tex=tex,
            resultado=self._validar_fonte(tex),
            proposta_sha256=hashlib.sha256(identidade.encode("utf-8")).hexdigest(),
        )

    def avaliar(self, fonte: Fonte, pasta: Path) -> Avaliacao:
        arquivo = pasta / f"{self.config.compilacao.nome_arquivo}.tex"
        arquivo.write_text(fonte.tex, encoding="utf-8")
        candidato, tex, resultado = Candidato(fonte.slots, Ajustes()), fonte.tex, fonte.resultado
        corte: tuple[PassoDeCorte, ...] = ()
        if resultado.aprovado:
            resultado, estourou = self._compilado(tex, pasta)
            if estourou:
                candidato, tex, resultado, corte = self._cortar(candidato, tex, resultado, pasta)
            arquivo.write_text(tex, encoding="utf-8")
        nota, fracos = self._nota(candidato.slots) if resultado.aprovado else (None, ())
        return Avaliacao(
            slots=candidato.slots,
            resultado=resultado,
            nota=nota,
            fracos=fracos,
            corte=corte,
            proposta_sha256=fonte.proposta_sha256,
        )

    def _montar(self, candidato: Candidato) -> str:
        tex = renderizar(
            self.pedido.idioma,
            candidato.slots,
            self.pedido.travado,
            self.pedido.blocos,
            self.pedido.inventario,
            self.config,
        )
        return aplicar_ajustes(tex, candidato.ajustes, self.config)

    def _validar_fonte(self, tex: str) -> Resultado:
        return validar_fonte(tex, self.pedido.inventario, self.validador, banco=self.pedido.banco)

    def _compilado(self, tex: str, pasta: Path) -> tuple[Resultado, bool]:
        nome = self.config.compilacao.nome_arquivo
        try:
            pdf: Path | None = self.compilador(tex, pasta, self.config)
        except PaginasDemais:
            pdf = pasta / f"{nome}.pdf"
        except CompilacaoFalhou:
            pdf = None
        resultado = validar_curriculo(
            tex,
            self.pedido.inventario,
            self.validador,
            pdf,
            contexto=self.contexto,
            log=pasta / f"{nome}.log",
        )
        estourou = pdf is not None and Regra.PAGINAS in resultado.regras_bloqueadas
        return resultado, estourou

    def _cortar(
        self, candidato: Candidato, tex: str, resultado: Resultado, pasta: Path
    ) -> tuple[Candidato, str, Resultado, tuple[PassoDeCorte, ...]]:
        passos: list[PassoDeCorte] = []
        for indice, nome in enumerate(self.config.corte.ordem, 1):
            novo = PASSOS[nome](candidato, self.contexto_do_corte)
            tex_novo = self._montar(novo) if novo is not None else tex
            if novo is None or tex_novo == tex:
                passos.append(PassoDeCorte(indice, nome, ResultadoPasso.SEM_EFEITO))
                continue
            fonte = self._validar_fonte(tex_novo)
            if not fonte.aprovado:
                codigos = tuple(dict.fromkeys(codigo_da_violacao(v) for v in fonte.bloqueios))
                passos.append(PassoDeCorte(indice, nome, ResultadoPasso.RECUSADO, codigos))
                continue
            candidato, tex = novo, tex_novo
            resultado, estourou = self._compilado(tex, pasta)
            situacao = ResultadoPasso.AINDA_ESTOURA if estourou else ResultadoPasso.RESOLVEU
            passos.append(PassoDeCorte(indice, nome, situacao))
            if not estourou:
                break
        return candidato, tex, resultado, tuple(passos)

    def _nota(self, slots: dict) -> tuple[float, tuple[str, ...]]:
        sobre = next(n for n, d in self.config.slots.items() if isinstance(d, SlotTexto))
        bullets = [
            entrada["bullets"]
            for nome, declaracao in self.config.slots.items()
            if isinstance(declaracao, SlotEntradas)
            for entrada in slots[nome]
        ]
        curriculo = CurriculoAvaliado.model_validate(
            {"sobre": slots[sobre], "bullets_por_entrada": bullets}
        )
        nota = avaliar(
            self.padroes,
            curriculo,
            self.pedido.idioma,
            self.pedido.familia,
            sorted(self.techs_vaga),
            [item.tech for item in self.pedido.inventario.techs],
        )
        fracos = tuple(nome for nome, valor in nota.notas.items() if valor < 1)
        return nota.total, fracos
