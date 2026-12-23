from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from src.backup.arquivos import aplicar_retencao, mais_recente_integro
from src.backup.chave import criar_chave, keychain_do_backup, ler_chave
from src.backup.configuracao import ConfiguracaoBackup, ErroBackup, configuracao_backup
from src.backup.gravacao import gerar_backup
from src.backup.restauracao import banco_restaurado, contar_linhas
from src.email.keychain import Keychain


def _gerar(cfg: ConfiguracaoBackup, chave: str, agora: datetime) -> None:
    arquivo = gerar_backup(cfg, chave, agora)
    print(cfg.texto("gravado", arquivo=cfg.relativo(arquivo)))
    print(cfg.texto("apagados", total=len(aplicar_retencao(cfg, chave, agora))))


def _restaurar(
    cfg: ConfiguracaoBackup, chave: str, arquivo: Path | None, banco: str | None
) -> None:
    arquivo = arquivo or mais_recente_integro(cfg, chave)
    if arquivo is None:
        raise ErroBackup(cfg.texto("sem_backup", caminho=cfg.relativo(cfg.diretorio)))
    with banco_restaurado(cfg, arquivo, chave, banco) as nome:
        tabelas = contar_linhas(cfg, nome)
    if not tabelas:
        raise ErroBackup(cfg.texto("sem_tabelas", arquivo=arquivo.name))
    for tabela, total in tabelas:
        print(cfg.texto("linha", tabela=tabela, total=total))
    print(cfg.texto("restaurado", arquivo=arquivo.name, real=cfg.banco))


def principal(
    argumentos: list[str],
    cfg: ConfiguracaoBackup | None = None,
    keychain: Keychain | None = None,
    agora: datetime | None = None,
) -> int:
    cfg = cfg or configuracao_backup()
    leitor = argparse.ArgumentParser(
        prog="python -m src.backup", description=cfg.texto("descricao")
    )
    leitor.add_argument(
        "acao", nargs="?", default="gerar", choices=("gerar", "restaurar", "criar-chave")
    )
    leitor.add_argument("--arquivo", type=Path)
    leitor.add_argument("--banco")
    opcoes = leitor.parse_args(argumentos)
    keychain = keychain or keychain_do_backup(cfg)
    try:
        if opcoes.acao == "criar-chave":
            criar_chave(cfg, keychain)
            print(cfg.texto("chave_criada"))
        elif opcoes.acao == "restaurar":
            _restaurar(cfg, ler_chave(cfg, keychain), opcoes.arquivo, opcoes.banco)
        else:
            _gerar(cfg, ler_chave(cfg, keychain), agora or datetime.now())
    except ErroBackup as erro:
        print(erro, file=sys.stderr)
        return 1
    except OSError as erro:
        print(cfg.texto("sistema", erro=erro), file=sys.stderr)
        return 1
    return 0


def main() -> None:
    raise SystemExit(principal(sys.argv[1:]))


if __name__ == "__main__":
    main()
