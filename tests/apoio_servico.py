from __future__ import annotations

import threading
from pathlib import Path

from apoio_laco import compilador_falso, configuracao, pedido, validos

from src.db.versao_curriculo import Origem
from src.gerador.servico import Autor, BancoDaVaga, propor_versao

VAGA_ID = 7
AGENTE = Autor(
    origem=Origem.AGENTE, modelo="modelo-ficticio", prompt_versao="mcp_v1", agente="claude-ficticio"
)
CHAT = Autor(origem=Origem.CHAT, modelo="modelo-ficticio", prompt_versao="chat_v1")


class BancoCaiu(RuntimeError):
    pass


class BancoFalso:
    def __init__(self, falha_em: str = "") -> None:
        self.versoes: list[dict] = []
        self.comandos: list[str] = []
        self.falha_em = falha_em
        self.trava = threading.Lock()
        self.esperando = threading.Event()
        self.abertas = 0

    def abrir(self) -> ConexaoFalsa:
        self.abertas += 1
        return ConexaoFalsa(self)

    def da_vaga(self, vaga_id: int = VAGA_ID) -> BancoDaVaga:
        return BancoDaVaga(vaga_id=vaga_id, abrir=self.abrir)


class ConexaoFalsa:
    def __init__(self, banco: BancoFalso) -> None:
        self.banco = banco
        self.pendentes: list[dict] = []
        self.linha: tuple | None = None
        self.travada = False

    def cursor(self) -> ConexaoFalsa:
        return self

    def __enter__(self) -> ConexaoFalsa:
        return self

    def __exit__(self, *argumentos) -> bool:
        return False

    def execute(self, comando: str, parametros: tuple = ()) -> None:
        self.banco.comandos.append(comando)
        if "pg_advisory_lock" in comando:
            if not self.banco.trava.acquire(blocking=False):
                self.banco.esperando.set()
                assert self.banco.trava.acquire(timeout=10)
            self.travada = True
        elif "INSERT INTO versao_curriculo" in comando:
            assert self.travada
            if self.banco.falha_em == "insert":
                raise BancoCaiu("insert")
            self.pendentes.append(
                {
                    "id": 100 + len(self.banco.versoes),
                    "numero": len(self.banco.versoes) + 1,
                    "vaga_id": parametros[0],
                    "familia": parametros[1],
                    "idioma": parametros[2],
                    "caminho_tex": parametros[3],
                    "caminho_pdf": parametros[4],
                    "hash_pdf": parametros[5],
                    "paginas": parametros[6],
                    "validacao": parametros[8].obj,
                    "prompt_versao": parametros[9],
                    "modelo": parametros[10],
                    "origem": parametros[11],
                    "agente": parametros[12],
                }
            )
            self.linha = (self.pendentes[-1]["id"], self.pendentes[-1]["numero"])
        else:
            ultima = self.banco.versoes[-1] if self.banco.versoes else None
            campos = ("id", "numero", "hash_pdf", "validacao")
            self.linha = tuple(ultima[campo] for campo in campos) if ultima else None

    def fetchone(self) -> tuple | None:
        return self.linha

    def commit(self) -> None:
        if self.pendentes and self.banco.falha_em == "commit":
            raise BancoCaiu("commit")
        gravadas, self.pendentes = self.pendentes, []
        self.banco.versoes.extend(gravadas)
        if gravadas and self.banco.falha_em == "depois_do_commit":
            raise BancoCaiu("depois_do_commit")

    def close(self) -> None:
        self.pendentes = []
        if self.travada:
            self.travada = False
            self.banco.trava.release()


def pasta_ficticia(raiz: Path, vaga_id: int = VAGA_ID) -> Path:
    return raiz / configuracao().laco.pasta_vagas / str(vaga_id)


def outra_proposta() -> dict:
    slots = validos()
    slots["projetos"].reverse()
    return slots


def propor(raiz, banco, slots=None, autor=AGENTE, compilador=None, do_pedido=None):
    return propor_versao(
        do_pedido or pedido(),
        pasta_ficticia(raiz),
        banco.da_vaga(),
        validos() if slots is None else slots,
        autor,
        config=configuracao(),
        compilador=compilador or compilador_falso(),
    )


def retrato(raiz: Path) -> dict[str, bytes | None]:
    return {
        str(caminho.relative_to(raiz)): caminho.read_bytes() if caminho.is_file() else None
        for caminho in sorted(raiz.rglob("*"))
    }
