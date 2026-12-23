from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

import httpx

from src.calendar.configuracao import ConfiguracaoCalendar
from src.calendar.trava import RequisicaoRecusada, cliente_travado
from src.email.keychain import ErroKeychain, Keychain, TokenAusente, ValorRecusado
from src.email.oauth import ClienteInvalido, ClienteOAuth, ler_cliente, renovar

SEM_ACESSO = frozenset({httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN})


class Estado(StrEnum):
    CRIADO = "criado"
    JA_EXISTIA = "ja_existia"
    INCERTO = "incerto"
    NAO_CRIADO = "nao_criado"


@dataclass(frozen=True, slots=True)
class Resultado:
    estado: Estado
    motivo: str = ""


def _nao_criado(motivo: str) -> Resultado:
    return Resultado(Estado.NAO_CRIADO, motivo)


def chave_do_calendar(cfg: ConfiguracaoCalendar) -> Keychain:
    return Keychain(cfg.keychain_binario, cfg.keychain_servico, cfg.keychain_conta)


def _acesso(cfg: ConfiguracaoCalendar, chave, cliente: ClienteOAuth, http: httpx.Client) -> str:
    refresh_token = chave.ler()
    tokens = renovar(cfg, cliente, refresh_token, http)
    novo = tokens.get("refresh_token")
    if novo and novo != refresh_token:
        chave.gravar(novo)
    return tokens["access_token"]


def _por_limite_de_uso(resposta: httpx.Response, cfg: ConfiguracaoCalendar) -> bool:
    if resposta.status_code == httpx.codes.TOO_MANY_REQUESTS:
        return True
    if resposta.status_code != httpx.codes.FORBIDDEN:
        return False
    try:
        erros = resposta.json()["error"]["errors"]
        return any(erro["reason"] in cfg.motivos_de_limite for erro in erros)
    except (ValueError, KeyError, TypeError):
        return False


def _ler_resposta(
    resposta: httpx.Response, esperado: str, cfg: ConfiguracaoCalendar
) -> Resultado:
    if resposta.status_code == httpx.codes.CONFLICT:
        return Resultado(Estado.JA_EXISTIA)
    if _por_limite_de_uso(resposta, cfg):
        return _nao_criado("limite_de_uso")
    if resposta.status_code in SEM_ACESSO:
        return _nao_criado("sem_acesso")
    if resposta.is_client_error:
        return _nao_criado("recusado")
    if not resposta.is_success:
        return Resultado(Estado.INCERTO)
    try:
        corpo = resposta.json()
    except ValueError:
        return Resultado(Estado.INCERTO)
    criado = isinstance(corpo, dict) and corpo.get("id") == esperado
    return Resultado(Estado.CRIADO if criado else Estado.INCERTO)


def criar_evento(
    corpo: Mapping[str, object],
    cfg: ConfiguracaoCalendar,
    chave=None,
    cliente: ClienteOAuth | None = None,
) -> Resultado:
    chave = chave or chave_do_calendar(cfg)
    with cliente_travado(cfg) as http:
        try:
            acesso = _acesso(cfg, chave, cliente or ler_cliente(cfg.caminho_cliente), http)
        except (TokenAusente, ErroKeychain, ValorRecusado):
            return _nao_criado("sem_autorizacao")
        except httpx.HTTPStatusError as erro:
            codigo = erro.response.status_code
            recusado = erro.response.is_client_error and codigo != httpx.codes.TOO_MANY_REQUESTS
            return _nao_criado("sem_autorizacao" if recusado else "token_indisponivel")
        except ClienteInvalido:
            return _nao_criado("sem_autorizacao")
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            return _nao_criado("token_indisponivel")
        except OSError:
            return _nao_criado("sem_autorizacao")
        try:
            resposta = http.post(
                cfg.url_eventos,
                params={"sendUpdates": "none"},
                json=dict(corpo),
                headers={"Authorization": f"Bearer {acesso}"},
            )
        except RequisicaoRecusada:
            return _nao_criado("trava")
        except httpx.HTTPError:
            return Resultado(Estado.INCERTO)
    return _ler_resposta(resposta, str(corpo["id"]), cfg)
