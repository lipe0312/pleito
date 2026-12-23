from __future__ import annotations

import hashlib
from pathlib import Path

from src.painel.curriculos import (
    TIPO_VAGA,
    RepositorioArquivosCurriculos,
    VersaoPublicada,
    Violacao,
    diferenca_de_slots,
)
from src.painel.decisoes import Comparacao, Material, ResumoDeTentativa, Versao

SEM_MATERIAL = Material(None, None, None, None, ())


class MaterialEmArquivos(RepositorioArquivosCurriculos):
    def pdf_da_vaga(self, vaga_id: int) -> bytes | None:
        return self.pdf(TIPO_VAGA, str(vaga_id))

    def violacoes_da_vaga(self, vaga_id: int) -> tuple[Violacao, ...] | None:
        pasta = self._pasta_da_vaga(vaga_id)
        return None if pasta is None else self._violacoes(pasta)

    def refacoes(self, vaga_id: int) -> int:
        pasta = self._pasta_da_vaga(vaga_id)
        if pasta is None:
            return 0
        return len(self._historico(pasta).get("refacoes", []))

    def ler(self, vaga_id: int, atual: Versao, anterior: Versao | None) -> Material:
        pasta = self._pasta_da_vaga(vaga_id)
        if pasta is None:
            return SEM_MATERIAL
        pdf = self.pdf_da_vaga(vaga_id)
        sha = hashlib.sha256(pdf).hexdigest() if pdf is not None else None
        publicada = self._publicacao(pasta, atual)
        antes = self._publicacao(pasta, anterior) if anterior else None
        return Material(
            pdf_sha256=sha,
            violacoes=self._violacoes(pasta) if sha == atual.hash_pdf.hex() else None,
            diff_familia=self._contra_a_familia(pasta, publicada),
            diff_anterior=self._contra_a_anterior(pasta, antes, publicada, anterior),
            tentativas=tuple(self._resumo(t) for t in self._tentativas(pasta)),
        )

    def _pasta_da_vaga(self, vaga_id: int) -> Path | None:
        return self._pastas(TIPO_VAGA).get(str(vaga_id))

    def _historico(self, pasta: Path) -> dict:
        return self._objeto(pasta / self._gerador.laco.arquivos.historico)

    def _publicacao(self, pasta: Path, versao: Versao) -> VersaoPublicada | None:
        publicadas = self._versoes(pasta)
        brutas = self._historico(pasta).get("versoes", [])
        esperado = versao.hash_pdf.hex()
        return next(
            (
                publicada
                for publicada, bruta in zip(publicadas, brutas, strict=True)
                if bruta.get("pdf_sha256") == esperado
            ),
            None,
        )

    def _slots_de(self, pasta: Path, publicada: VersaoPublicada | None) -> dict:
        return self._slots(pasta, (publicada,)) if publicada else {}

    def _contra_a_familia(
        self, pasta: Path, publicada: VersaoPublicada | None
    ) -> Comparacao | None:
        slots = self._slots_de(pasta, publicada)
        base = self._base_da_familia((publicada,)) if slots else None
        if base is None:
            return None
        rotulo, slots_da_base = base
        return Comparacao(rotulo, diferenca_de_slots(slots_da_base, slots))

    def _contra_a_anterior(
        self,
        pasta: Path,
        antes: VersaoPublicada | None,
        depois: VersaoPublicada | None,
        anterior: Versao | None,
    ) -> Comparacao | None:
        slots_antes = self._slots_de(pasta, antes)
        slots_depois = self._slots_de(pasta, depois)
        if anterior is None or not slots_antes or not slots_depois:
            return None
        return Comparacao(f"v{anterior.numero}", diferenca_de_slots(slots_antes, slots_depois))

    def _resumo(self, tentativa: Path) -> ResumoDeTentativa:
        meta = self._objeto(tentativa / self._gerador.laco.arquivos.meta)
        regras = meta.get("regras")
        regras = regras if isinstance(regras, dict) else {}
        aprovado = regras.get("aprovado")
        return ResumoDeTentativa(
            numero=int(tentativa.name),
            aprovado=aprovado if isinstance(aprovado, bool) else None,
            bloqueios=tuple(str(codigo) for codigo in regras.get("bloqueios") or ()),
            custo_usd=str(meta.get("custo_usd", "0")),
        )
