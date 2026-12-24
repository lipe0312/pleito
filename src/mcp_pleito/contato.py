from __future__ import annotations

import re
from collections.abc import Iterable, Iterator

from pydantic import ValidationError

from src.conteudo.modelo import Blocos, Inventario
from src.gerador.configuracao import ConfiguracaoGerador
from src.gerador.esquema import esquema_dos_slots
from src.gerador.slots import redacao_para_slot
from src.mcp_pleito.configuracao import ConfiguracaoAgente
from src.mcp_pleito.privacidade import texto_visivel, textos_de
from src.validador.configuracao import ConfiguracaoValidador

CONTATO_NO_TEXTO = "contato_no_texto"
PEDACO = re.compile(r"[/?#]")
PONTA = ".,;:-"


def _compilar(padroes: Iterable[re.Pattern[str]]) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(padrao.pattern, re.IGNORECASE) for padrao in padroes)


def _textos_aprovados(
    blocos: Blocos, inventario: Inventario, campos: Iterable[str]
) -> Iterator[str]:
    campos = tuple(campos)
    for item in inventario.techs:
        yield item.tech
        yield from (ancora.ref for ancora in item.ancoras)
    for bloco in blocos.blocos:
        redacoes = [*bloco.redacao.values()] if bloco.redacao else []
        redacoes += [texto for bullet in bloco.bullets for texto in bullet.redacao.values()]
        redacoes += [texto for campo in campos for texto in bloco.imutavel.get(campo, {}).values()]
        for redacao in redacoes:
            yield redacao_para_slot(redacao)["texto"]


class DetectorDeContato:
    def __init__(
        self,
        config: ConfiguracaoAgente,
        validador: ConfiguracaoValidador,
        blocos: Blocos,
        inventario: Inventario,
    ) -> None:
        mascaras, regras = config.mascaras, config.proposta.contato
        self._invisiveis = mascaras.invisiveis
        self._ponto_parecido = regras.ponto_parecido
        self._certos = _compilar([*mascaras.email, *mascaras.perfil, *mascaras.url])
        self._ambiguos = _compilar(
            [
                *mascaras.telefone,
                *mascaras.url_sem_esquema,
                regras.dominio,
                *regras.disfarces,
                *regras.perfis,
            ]
        )
        self._legitimos = _compilar(regras.legitimos)
        nomes = [item.tech for item in inventario.techs]
        nomes += [*validador.tecnologias_conhecidas, *validador.dicionario_tecnologias]
        self._techs = {nome.casefold() for nome in nomes}
        self._aprovados = {
            achado
            for texto in _textos_aprovados(blocos, inventario, config.blocos.campos_dos_fatos)
            for achado in self._achados((*self._certos, *self._ambiguos), texto)
        }

    def _achados(self, padroes: Iterable[re.Pattern[str]], texto: str) -> Iterator[str]:
        visivel = self._ponto_parecido.sub(".", texto_visivel(texto, self._invisiveis))
        for padrao in padroes:
            for achado in padrao.finditer(visivel):
                yield achado.group().strip(PONTA).casefold()

    def _legitimo(self, pedaco: str) -> bool:
        return pedaco in self._techs or any(p.fullmatch(pedaco) for p in self._legitimos)

    def _tem_contato(self, texto: str) -> bool:
        certos = set(self._achados(self._certos, texto)) - self._aprovados
        if not all(map(self._legitimo, certos)):
            return True
        ambiguos = set(self._achados(self._ambiguos, texto)) - self._aprovados
        return not all(
            self._legitimo(achado) or all(map(self._legitimo, PEDACO.split(achado)))
            for achado in ambiguos
        )

    def slots_com_contato(self, slots: object, gerador: ConfiguracaoGerador) -> tuple[str, ...]:
        try:
            conferidos = esquema_dos_slots(gerador).model_validate(slots).model_dump()
        except ValidationError:
            return ()
        return tuple(
            nome
            for nome in gerador.slots
            if any(self._tem_contato(texto) for texto in textos_de(conferidos[nome]))
        )
