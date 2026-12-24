from __future__ import annotations

import hashlib
import json

from apoio_painel_curriculos import (
    ARQUIVOS,
    GERADOR,
    PDF_BYTES,
    SLOTS_BASE,
    gravar_json,
    gravar_versao,
    pasta_da_familia,
    pasta_da_vaga,
    violacao,
)

from src.painel.decisoes import Versao
from src.painel.material_da_vaga import MaterialEmArquivos

PDF_ANTIGO = b"%PDF-1.4\n% versao antiga\n"


def slots(texto: str) -> dict:
    return SLOTS_BASE | {"sobre": {"texto": texto, "techs": ["Python"]}}


def versao(numero: int, pdf: bytes) -> Versao:
    return Versao(
        id=70 + numero,
        numero=numero,
        familia="backend_arquitetura",
        idioma="pt",
        origem="gerada",
        agente=None,
        hash_pdf=hashlib.sha256(pdf).digest(),
        validacao={},
    )


def vaga_com_duas_publicacoes(dados):
    pasta = pasta_da_vaga(dados, "7")
    gravar_versao(pasta, slots=slots("sobre da v2"), custos=("0.0100", "0.0200"))
    gravar_json(
        pasta / GERADOR.laco.pasta_tentativas / "1" / ARQUIVOS.slots, slots("sobre da v1")
    )
    historico = {
        "versoes": [
            {
                "versao": numero,
                "tentativa": numero,
                "familia": "backend_arquitetura",
                "idioma": "pt",
                "pdf_sha256": hashlib.sha256(pdf).hexdigest(),
            }
            for numero, pdf in ((1, PDF_ANTIGO), (2, PDF_BYTES))
        ],
        "refacoes": [{"motivo": "a"}],
    }
    gravar_json(pasta / ARQUIVOS.historico, historico)
    gravar_versao(pasta_da_familia(dados, "backend_pt"), slots=slots("sobre da familia"))
    return pasta


def textos(comparacao) -> tuple[str, str]:
    return (
        " ".join(t for linha in comparacao.linhas for t in linha.saiu),
        " ".join(t for linha in comparacao.linhas for t in linha.entrou),
    )


def test_compara_com_a_familia_e_com_a_versao_anterior_pelo_hash(tmp_path):
    vaga_com_duas_publicacoes(tmp_path)

    material = MaterialEmArquivos(tmp_path).ler(7, versao(2, PDF_BYTES), versao(1, PDF_ANTIGO))

    saiu, entrou = textos(material.diff_familia)
    assert "sobre da familia" in saiu and "sobre da v2" in entrou
    saiu, entrou = textos(material.diff_anterior)
    assert "sobre da v1" in saiu and "sobre da v2" in entrou
    assert material.pdf_sha256 == hashlib.sha256(PDF_BYTES).hexdigest()
    assert [t.numero for t in material.tentativas] == [1, 2]
    assert material.violacoes == ()
    assert MaterialEmArquivos(tmp_path).refacoes(7) == 1


def test_versao_que_nao_esta_no_historico_nao_ganha_diff_de_outra(tmp_path):
    vaga_com_duas_publicacoes(tmp_path)

    material = MaterialEmArquivos(tmp_path).ler(
        7, versao(3, b"desconhecido"), versao(2, PDF_BYTES)
    )

    assert material.diff_familia is None
    assert material.diff_anterior is None


def test_violacoes_e_regras_das_tentativas_vem_dos_arquivos(tmp_path):
    pasta = pasta_da_vaga(tmp_path, "7")
    gravar_versao(pasta, violacoes=[violacao("bloqueia")])
    gravar_json(
        pasta / GERADOR.laco.pasta_tentativas / "1" / ARQUIVOS.meta,
        {"custo_usd": "0.02", "regras": {"aprovado": False, "bloqueios": ["V10"]}},
    )

    material = MaterialEmArquivos(tmp_path).ler(7, versao(1, PDF_BYTES), None)

    assert [v.nivel for v in material.violacoes] == ["bloqueia"]
    [tentativa] = material.tentativas
    assert (tentativa.aprovado, tentativa.bloqueios) == (False, ("V10",))


def test_pdf_que_e_link_simbolico_nao_e_lido(tmp_path):
    pasta = pasta_da_vaga(tmp_path, "7")
    gravar_versao(pasta, pdf=False)
    fora = tmp_path / "fora.pdf"
    fora.write_bytes(PDF_BYTES)
    (pasta / f"{GERADOR.compilacao.nome_arquivo}.pdf").symlink_to(fora)

    assert MaterialEmArquivos(tmp_path).pdf_da_vaga(7) is None
    assert MaterialEmArquivos(tmp_path).ler(7, versao(1, PDF_BYTES), None).pdf_sha256 is None


def test_vaga_sem_pasta_devolve_material_vazio(tmp_path):
    material = MaterialEmArquivos(tmp_path).ler(7, versao(1, PDF_BYTES), None)

    assert (material.pdf_sha256, material.violacoes, material.tentativas) == (None, None, ())
    assert json.dumps(MaterialEmArquivos(tmp_path).refacoes(7)) == "0"
