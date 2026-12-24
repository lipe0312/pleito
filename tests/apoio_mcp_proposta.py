from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import yaml
from apoio_laco import BLOCOS, EMPRESA, FAMILIA, INVENTARIO, TRAVADO, compilador_falso, validos
from apoio_servico import BancoFalso, ConexaoFalsa

from src.conteudo.configuracao import configuracao_conteudo
from src.gerador.configuracao import configuracao_gerador
from src.mcp_pleito import fonte_real
from src.mcp_pleito.atendimento import Atendente
from src.mcp_pleito.configuracao import ConfiguracaoAgente, configuracao_agente
from src.mcp_pleito.fonte_real import FonteReal

VAGA_ID = 41
DESCRICAO = "Vaga ficticia de backend. Python, PostgreSQL e Docker Compose."


class BancoDoAgente(BancoFalso):
    def __init__(self, falha_em: str = "") -> None:
        super().__init__(falha_em)
        self.ligado = True
        self.estado = "triada"
        self.titulo = "Pessoa desenvolvedora backend"
        self.empresa = EMPRESA
        self.descricao = DESCRICAO
        self.componentes: list[str] = []
        self.conexoes: list[ConexaoDoAgente] = []
        self.pendencias: list[tuple] = []
        self.erro_no_insert: Exception | None = None
        self.erro_na_pendencia: Exception | None = None
        self.ao_abrir: Callable[[int], None] = lambda numero: None

    def conectar(self, componente: str) -> ConexaoDoAgente:
        self.componentes.append(componente)
        self.abertas += 1
        self.ao_abrir(self.abertas)
        self.conexoes.append(ConexaoDoAgente(self))
        return self.conexoes[-1]

    def trava_ficou_livre(self) -> bool:
        com_trava = [conexao for conexao in self.conexoes if conexao.pegou_a_trava]
        fechadas = all(conexao.fechada for conexao in com_trava)
        return bool(com_trava) and fechadas and not self.trava.locked()

    def linha_da_vaga(self, estados: list[str]) -> tuple | None:
        if self.estado not in estados:
            return None
        coletada = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
        url = "https://empresa.example/41"
        return (
            VAGA_ID,
            self.titulo,
            self.empresa,
            "Recife, PE",
            "BR",
            "junior",
            "remoto",
            88,
            self.estado,
            "Greenhouse",
            url,
            coletada,
            self.descricao,
        )


class ConexaoDoAgente(ConexaoFalsa):
    read_only = None
    pegou_a_trava = False
    fechada = False

    def execute(self, comando: str, parametros: object = ()) -> None:
        if "INSERT" in comando and self.banco.erro_no_insert is not None:
            raise self.banco.erro_no_insert
        if "pg_advisory_lock" in comando:
            self.pegou_a_trava = True
            if self.travada:
                return
        if "flag_sistema" in comando:
            self.banco.comandos.append(comando)
            self.linha = (self.banco.ligado,)
        elif "abrir_pendencia" in comando:
            if self.banco.erro_na_pendencia is not None:
                raise self.banco.erro_na_pendencia
            self.banco.pendencias.append(parametros)
        elif "motivo_da_nota" in comando:
            self.linha = None
        elif "FROM pleito.vaga" in comando:
            self.banco.comandos.append(comando)
            self.linha = self.banco.linha_da_vaga(parametros["estados"])
        else:
            super().execute(comando, parametros)

    def fetchall(self) -> list:
        return []

    def close(self) -> None:
        super().close()
        self.fechada = True

    def rollback(self) -> None:
        self.pendentes = []


def gravar_conteudo(pasta: Path, blocos=BLOCOS, inventario=INVENTARIO, travado=TRAVADO) -> None:
    conteudo = configuracao_conteudo()
    destino = pasta / conteudo.subpasta
    destino.mkdir(parents=True, exist_ok=True)
    arquivos = {
        conteudo.arquivo_blocos: blocos,
        conteudo.arquivo_inventario: inventario,
        configuracao_gerador().travado.arquivo: travado,
    }
    for nome, modelo in arquivos.items():
        texto = yaml.safe_dump(modelo.model_dump(mode="json"), allow_unicode=True)
        (destino / nome).write_text(texto, encoding="utf-8")


def regras_trocadas(**trocas) -> ConfiguracaoAgente:
    config = configuracao_agente()
    return config.model_copy(update={"proposta": config.proposta.model_copy(update=trocas)})


def atendente_real(
    monkeypatch, pasta: Path, banco: BancoDoAgente, compilador=None, config=None
) -> Atendente:
    monkeypatch.setattr(fonte_real, "conectar", banco.conectar)
    config = config or configuracao_agente()
    return Atendente(config, FonteReal(config, pasta, compilador or compilador_falso()))


def pedido_de_proposta(slots: object = None, **trocas) -> dict:
    return {
        "vaga_id": VAGA_ID,
        "familia": FAMILIA,
        "idioma": "pt",
        "slots": validos() if slots is None else slots,
        **trocas,
    }


def arquivos_de(pasta: Path) -> list[str]:
    return sorted(str(c.relative_to(pasta)) for c in pasta.rglob("*") if c.is_file())


def recusa_do_gatilho() -> psycopg.Error:
    return psycopg.errors.CheckViolation("versao do agente recusada: a vaga ja tem aprovacao")
