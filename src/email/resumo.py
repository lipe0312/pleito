from __future__ import annotations

import argparse
import base64
import os
import re
import sys
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import getaddresses
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import psycopg

from src.coletor.alertas_coleta import configuracao_coleta, contagem_por_tipo
from src.config import carregar
from src.db.conexao import ConfiguracaoBancoInvalida
from src.email.configuracao import ConfiguracaoGmail, configuracao_gmail
from src.email.gmail import ClienteGmail
from src.email.keychain import Keychain
from src.email.oauth import ClienteOAuth
from src.email.rotulos import RotuloAusente
from src.painel.links import dominio_do_link
from src.painel.repositorio import (
    RepositorioBanco,
    RepositorioLeitura,
    VagaDoDia,
    VagasDoDia,
    intervalo_do_dia,
)

PADRAO_DE_URL = re.compile(r"://|www\.", re.IGNORECASE)
PADRAO_DESTINO = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
QUEBRAS = ("\r", "\n")
CABECALHOS_DE_DESTINATARIO = ("Cc", "Bcc", "Resent-To", "Resent-Cc", "Resent-Bcc")


class DestinoRecusado(ValueError):
    pass


class CabecalhoRecusado(ValueError):
    pass


class RotuloNaoAplicado(RuntimeError):
    def __init__(self, mensagem: str, identificador: str) -> None:
        super().__init__(mensagem)
        self.identificador = identificador


@dataclass(frozen=True, slots=True)
class ConfiguracaoResumo:
    variavel_destino: str
    rotulo: str
    assunto: str
    corpo_nenhuma: str
    corpo_uma: str
    corpo_varias: str
    comando: Mapping[str, str]
    erros: Mapping[str, str]
    vagas_no_resumo: int
    janela_emails_horas: int
    texto_max_chars: int
    textos: Mapping[str, str]
    tipos_de_email: Mapping[str, str]
    assuntos: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class DiaDoResumo:
    vagas: VagasDoDia | None
    emails: Mapping[str, int] | None


def _exigir_cabecalho(valor: str, erro: str) -> str:
    if not valor.strip() or any(quebra in valor for quebra in QUEBRAS):
        raise CabecalhoRecusado(erro)
    return valor


def _rotulo_configurado(chave: str, erro: str) -> str:
    outros = carregar("rotulos").get("outros", {})
    if chave not in outros:
        raise RotuloAusente(erro.format(chave=chave))
    return outros[chave]


def configuracao_resumo(dados: dict | None = None) -> ConfiguracaoResumo:
    bruto = dados if dados is not None else carregar("resumo")
    corpo = bruto["corpo"]
    erros = dict(bruto["erros"])
    return ConfiguracaoResumo(
        variavel_destino=bruto["variavel_destino"],
        rotulo=_rotulo_configurado(bruto["rotulo"], erros["rotulo_sem_chave"]),
        assunto=_exigir_cabecalho(bruto["assunto"], erros["assunto"]),
        corpo_nenhuma=corpo["nenhuma"],
        corpo_uma=corpo["uma"],
        corpo_varias=corpo["varias"],
        comando=dict(bruto["comando"]),
        erros=erros,
        vagas_no_resumo=int(bruto["vagas_no_resumo"]),
        janela_emails_horas=int(bruto["janela_emails_horas"]),
        texto_max_chars=int(bruto["texto_max_chars"]),
        textos=dict(corpo),
        tipos_de_email=dict(bruto["tipos_de_email"]),
        assuntos={
            chave: _exigir_cabecalho(valor, erros["assunto"])
            for chave, valor in bruto["assunto_do_dia"].items()
        },
    )


def destino_do_ambiente(variaveis: Mapping[str, str], cfg: ConfiguracaoResumo) -> str:
    destino = variaveis.get(cfg.variavel_destino, "")
    if not PADRAO_DESTINO.fullmatch(destino):
        raise DestinoRecusado(cfg.erros["destino_invalido"].format(variavel=cfg.variavel_destino))
    return destino


def corpo_do_dia(prontas: int, cfg: ConfiguracaoResumo) -> str:
    if prontas < 0:
        raise ValueError(cfg.erros["contagem"])
    if prontas == 0:
        return cfg.corpo_nenhuma
    if prontas == 1:
        return cfg.corpo_uma
    return cfg.corpo_varias.format(total=prontas)


def _sem_link(palavra: str) -> str:
    if not PADRAO_DE_URL.search(palavra):
        return palavra
    return palavra.replace("://", "[:]//").replace(".", "[.]")


def _linha_unica(texto: str, maximo: int) -> str:
    visivel = "".join(
        " " if unicodedata.category(caractere).startswith("C") else caractere
        for caractere in texto
    )
    return " ".join(_sem_link(palavra) for palavra in visivel.split())[:maximo]


def _item_de_vaga(posicao: int, vaga: VagaDoDia, cfg: ConfiguracaoResumo) -> str:
    painel = carregar("painel")
    textos = cfg.textos
    maximo = cfg.texto_max_chars
    valido = dominio_do_link(vaga.url, painel["link_de_vaga"]["esquemas"]) is not None
    item = textos["item"].format(
        posicao=posicao,
        titulo=_linha_unica(vaga.titulo, maximo),
        empresa=_linha_unica(vaga.empresa or textos["sem_empresa"], maximo),
        nota=textos["nota" if vaga.pontuada else "pre_nota"].format(nota=vaga.nota),
        fonte=_linha_unica(vaga.fonte, maximo),
        link=vaga.url if valido else textos["link_recusado"],
    )
    if not vaga.alertas:
        return item
    rotulos = painel["alertas_da_vaga"]
    alertas = ", ".join(
        rotulos[codigo]["rotulo"] if codigo in rotulos else _linha_unica(codigo, maximo)
        for codigo in vaga.alertas
    )
    return f"{item}\n{textos['alertas'].format(alertas=alertas)}"


def _bloco_de_vagas(do_dia: VagasDoDia | None, cfg: ConfiguracaoResumo) -> list[str]:
    if do_dia is None:
        return [cfg.textos["falha_vagas"]]
    blocos = [corpo_do_dia(do_dia.total, cfg)]
    mostradas = do_dia.vagas[: cfg.vagas_no_resumo]
    blocos.extend(_item_de_vaga(posicao, vaga, cfg) for posicao, vaga in enumerate(mostradas, 1))
    if any(not vaga.pontuada for vaga in mostradas):
        blocos.append(cfg.textos["aviso_pre_nota"])
    de_fora = do_dia.total - len(mostradas)
    if de_fora > 0:
        chave = "mais_uma" if de_fora == 1 else "mais"
        blocos.append(cfg.textos[chave].format(total=de_fora))
    return blocos


def _bloco_de_emails(emails: Mapping[str, int] | None, cfg: ConfiguracaoResumo) -> str:
    horas = cfg.janela_emails_horas
    if emails is None:
        return cfg.textos["falha_emails"]
    if not emails:
        return cfg.textos["sem_emails"].format(horas=horas)
    linhas = [cfg.textos["emails"].format(horas=horas)]
    linhas.extend(
        cfg.textos["emails_tipo"].format(
            tipo=cfg.tipos_de_email.get(tipo, _linha_unica(tipo, cfg.texto_max_chars)),
            total=total,
        )
        for tipo, total in sorted(emails.items(), key=lambda item: (-item[1], item[0]))
    )
    return "\n".join(linhas)


def texto_do_resumo(dia: DiaDoResumo, cfg: ConfiguracaoResumo) -> str:
    blocos = [*_bloco_de_vagas(dia.vagas, cfg), _bloco_de_emails(dia.emails, cfg)]
    return "\n\n".join(blocos)


def ler_dia(
    cfg: ConfiguracaoResumo,
    agora: datetime | None = None,
    repositorio: RepositorioLeitura | None = None,
    registro: Path | None = None,
) -> DiaDoResumo:
    agora = agora or datetime.now(ZoneInfo(carregar("painel")["fuso"]))
    repositorio = repositorio if repositorio is not None else RepositorioBanco("app")
    try:
        vagas = repositorio.vagas_do_dia(*intervalo_do_dia(agora), cfg.vagas_no_resumo)
    except (psycopg.Error, ConfiguracaoBancoInvalida):
        vagas = None
    try:
        emails = contagem_por_tipo(
            registro or configuracao_coleta().caminho_registro,
            agora - timedelta(hours=cfg.janela_emails_horas),
        )
    except (OSError, ValueError):
        emails = None
    return DiaDoResumo(vagas, emails)


def assunto_do_dia(dia: DiaDoResumo, cfg: ConfiguracaoResumo) -> str:
    if dia.vagas is None:
        chave, total = "falha", None
    else:
        total = dia.vagas.total
        chave = {0: "nenhuma", 1: "uma"}.get(total, "varias")
    return cfg.assuntos[chave].format(assunto=cfg.assunto, total=total)


def exigir_so_o_destino(mensagem: EmailMessage, destino: str, cfg: ConfiguracaoResumo) -> None:
    variavel = cfg.variavel_destino
    if any(mensagem.get_all(nome) for nome in CABECALHOS_DE_DESTINATARIO):
        raise DestinoRecusado(cfg.erros["destino_extra"].format(variavel=variavel))
    valores = mensagem.get_all("To") or []
    enderecos = getaddresses([str(valor) for valor in valores])
    if len(valores) != 1 or len(enderecos) != 1:
        raise DestinoRecusado(cfg.erros["destino_unico"])
    if enderecos[0][1].lower() != destino.lower():
        raise DestinoRecusado(cfg.erros["destino_diferente"].format(variavel=variavel))


def montar(
    variaveis: Mapping[str, str], cfg: ConfiguracaoResumo, dia: DiaDoResumo
) -> EmailMessage:
    destino = destino_do_ambiente(variaveis, cfg)
    mensagem = EmailMessage(policy=policy.SMTP)
    mensagem["To"] = destino
    mensagem["Subject"] = assunto_do_dia(dia, cfg)
    mensagem.set_content(texto_do_resumo(dia, cfg))
    exigir_so_o_destino(mensagem, destino, cfg)
    return mensagem


def _serializar_conferido(mensagem: EmailMessage, destino: str, cfg: ConfiguracaoResumo) -> str:
    exigir_so_o_destino(mensagem, destino, cfg)
    bruto = mensagem.as_bytes(policy=policy.SMTP)
    exigir_so_o_destino(BytesParser(policy=policy.default).parsebytes(bruto), destino, cfg)
    return base64.urlsafe_b64encode(bruto).decode("ascii")


class ClienteResumo(ClienteGmail):
    def __init__(
        self,
        cfg: ConfiguracaoGmail,
        chave,
        http: httpx.Client,
        variaveis: Mapping[str, str],
        resumo: ConfiguracaoResumo,
        cliente_oauth: ClienteOAuth | None = None,
    ) -> None:
        super().__init__(cfg, chave, http, cliente_oauth)
        self._variaveis = variaveis
        self._resumo = resumo

    def enviar_resumo(self, mensagem: EmailMessage) -> str:
        destino = destino_do_ambiente(self._variaveis, self._resumo)
        bruto = _serializar_conferido(mensagem, destino, self._resumo)
        rotulo = self._id_do_rotulo(self._resumo.rotulo)
        identificador = self._requisitar("POST", "messages/send", json={"raw": bruto})["id"]
        try:
            self.rotular(identificador, [rotulo], [])
        except (httpx.HTTPError, ValueError) as erro:
            texto = self._resumo.erros["rotulo_nao_aplicado"].format(
                id=identificador, rotulo=self._resumo.rotulo
            )
            raise RotuloNaoAplicado(texto, identificador) from erro
        return identificador

    def _id_do_rotulo(self, nome: str) -> str:
        for rotulo in self.rotulos():
            if rotulo["name"] == nome:
                return rotulo["id"]
        raise RotuloAusente(self._resumo.erros["rotulo_ausente"].format(nome=nome))


def _cliente_real(variaveis: Mapping[str, str], http: httpx.Client) -> ClienteResumo:
    cfg = configuracao_gmail()
    chave = Keychain(cfg.keychain_binario, cfg.keychain_servico, cfg.keychain_conta)
    return ClienteResumo(cfg, chave, http, variaveis, configuracao_resumo())


def _leitor(cfg: ConfiguracaoResumo) -> argparse.ArgumentParser:
    leitor = argparse.ArgumentParser(description=cfg.comando["descricao"])
    leitor.add_argument("--enviar", action="store_true")
    return leitor


def _recusar(cfg: ConfiguracaoResumo, erro: Exception, codigo: int) -> int:
    print(cfg.comando["recusado"].format(erro=erro), file=sys.stderr)
    return codigo


def executar(
    argumentos: list[str],
    variaveis: Mapping[str, str],
    criar_cliente: Callable[[Mapping[str, str], httpx.Client], ClienteResumo] = _cliente_real,
    ler: Callable[[ConfiguracaoResumo], DiaDoResumo] = ler_dia,
) -> int:
    cfg = configuracao_resumo()
    opcoes = _leitor(cfg).parse_args(argumentos)
    try:
        destino_do_ambiente(variaveis, cfg)
        dia = ler(cfg)
        mensagem = montar(variaveis, cfg, dia)
    except (DestinoRecusado, CabecalhoRecusado) as erro:
        return _recusar(cfg, erro, 2)
    codigo_de_saida = 4 if dia.vagas is None else 0
    if not opcoes.enviar:
        print(cfg.comando["simulacao"].format(variavel=cfg.variavel_destino, rotulo=cfg.rotulo))
        print(cfg.comando["assunto"].format(assunto=mensagem["Subject"]))
        print(mensagem.get_content().strip())
        return codigo_de_saida
    try:
        with httpx.Client() as http:
            identificador = criar_cliente(variaveis, http).enviar_resumo(mensagem)
    except (DestinoRecusado, RotuloAusente) as erro:
        return _recusar(cfg, erro, 2)
    except RotuloNaoAplicado as erro:
        print(erro, file=sys.stderr)
        return 3
    print(cfg.comando["enviado"].format(rotulo=cfg.rotulo, id=identificador))
    return codigo_de_saida


def montar_aviso(
    variaveis: Mapping[str, str],
    cfg: ConfiguracaoResumo,
    assunto: str,
    texto: str,
    erro_assunto: str,
) -> EmailMessage:
    destino = destino_do_ambiente(variaveis, cfg)
    mensagem = EmailMessage(policy=policy.SMTP)
    mensagem["To"] = destino
    mensagem["Subject"] = _exigir_cabecalho(assunto, erro_assunto)
    mensagem.set_content(texto)
    exigir_so_o_destino(mensagem, destino, cfg)
    return mensagem


def enviar_aviso(
    mensagem: EmailMessage,
    variaveis: Mapping[str, str],
    criar_cliente: Callable[[Mapping[str, str], httpx.Client], ClienteResumo] | None = None,
    ao_pedir: Callable[[httpx.Request], None] | None = None,
) -> str:
    with httpx.Client(event_hooks={"request": [ao_pedir] if ao_pedir else []}) as http:
        return (criar_cliente or _cliente_real)(variaveis, http).enviar_resumo(mensagem)


def main() -> None:
    raise SystemExit(executar(sys.argv[1:], os.environ))


if __name__ == "__main__":
    main()
