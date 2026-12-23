from __future__ import annotations

import dataclasses
import hashlib
import hmac
import os
import signal
import stat
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from src.agendamento.configuracao import agendamento_do_config
from src.backup.__main__ import principal
from src.backup.arquivos import aplicar_retencao, nome_do_backup
from src.backup.chave import criar_chave
from src.backup.cifra import chave_do_selo, senha_da_cifra
from src.backup.configuracao import ErroBackup, configuracao_backup
from src.backup.gravacao import gerar_backup
from src.backup.restauracao import banco_restaurado
from src.config import RAIZ, carregar
from src.email.keychain import ErroKeychain, Keychain

CHAVE = "chave-ficticia-de-teste-0123456789"
OUTRA_CHAVE = "outra-chave-ficticia-9876543210"
LINHA = b"linha ficticia do banco de teste\n"
DESPEJO = LINHA * 4000
AGORA = datetime(2030, 3, 1, 8, 15, 0)

DOCKER_FALSO = """#!/bin/bash
estado="{estado}"
shift 6
programa="$1"
shift
printf '%s %s\\n' "$programa" "$*" >> "$estado/chamadas"
avisar() {{
  [ -e "$estado/sinal_$programa" ] || return 0
  kill -s "$(cat "$estado/sinal_$programa")" "$PPID"
  sleep 0.5
}}
codigo="$(cat "$estado/codigo_$programa" 2>/dev/null || echo 0)"
case "$programa" in
  pg_dump)
    if [ -p /dev/stdout ]; then echo pipe > "$estado/saida"; else echo outro > "$estado/saida"; fi
    cat "$estado/despejo" ;;
  createdb)
    nome="${{@: -1}}"
    [ -e "$estado/bancos/$nome" ] && exit 1
    : > "$estado/bancos/$nome"
    avisar ;;
  pg_restore)
    for argumento; do
      case "$argumento" in --dbname=*) nome="${{argumento#--dbname=}}" ;; esac
    done
    cat > "$estado/restaurado"
    avisar ;;
  psql) cat "$estado/linhas" ;;
  dropdb)
    nome="${{@: -1}}"
    avisar
    rm -f "$estado/bancos/$nome" ;;
esac
exit "$codigo"
"""


class KeychainFalso:
    def __init__(self, valor: str | None = CHAVE, erro: Exception | None = None):
        self.valor = valor
        self.erro = erro
        self.gravados: list[str] = []

    def executar(self, argumentos: list[str], entrada: str | None):
        if self.erro:
            return subprocess.CompletedProcess(argumentos, 51, "", "")
        if entrada is not None:
            assert argumentos[-1] == "-i"
            self.valor = entrada.rsplit('-w "', 1)[1].split('"')[0]
            self.gravados.append(self.valor)
            return subprocess.CompletedProcess(argumentos, 0, "", "")
        if self.valor is None:
            return subprocess.CompletedProcess(argumentos, 44, "", "")
        return subprocess.CompletedProcess(argumentos, 0, self.valor + "\n", "")

    @property
    def keychain(self) -> Keychain:
        return Keychain("/usr/bin/security", "teste-backup", "chave", self.executar)


@pytest.fixture
def estado(tmp_path) -> Path:
    pasta = tmp_path / "estado"
    (pasta / "bancos").mkdir(parents=True)
    (pasta / "despejo").write_bytes(DESPEJO)
    (pasta / "linhas").write_text("pleito.vaga|3\npleito.empresa|2\n", encoding="utf-8")
    return pasta


@pytest.fixture
def cfg(tmp_path, estado):
    docker = tmp_path / "docker"
    docker.write_text(DOCKER_FALSO.format(estado=estado), encoding="utf-8")
    docker.chmod(0o755)
    return dataclasses.replace(
        configuracao_backup(),
        diretorio=tmp_path / "backup",
        docker=str(docker),
        iteracoes=1000,
        retencao_dias=30,
    )


def chamadas(estado: Path) -> list[str]:
    registro = estado / "chamadas"
    if not registro.is_file():
        return []
    return [linha.split(" ", 1)[0] for linha in registro.read_text().splitlines()]


def antigo(cfg, dias: int, conteudo: bytes | None = None) -> Path:
    cfg.diretorio.mkdir(exist_ok=True)
    caminho = cfg.diretorio / nome_do_backup(cfg, AGORA - timedelta(days=dias))
    if conteudo is None:
        gerar_backup(cfg, CHAVE, AGORA - timedelta(days=dias))
    else:
        caminho.write_bytes(conteudo)
    return caminho


def nomes(cfg) -> set[str]:
    return {item.name for item in cfg.diretorio.iterdir()}


def test_backup_restaurado_devolve_os_mesmos_bytes(cfg, estado):
    arquivo = gerar_backup(cfg, CHAVE, AGORA)
    with banco_restaurado(cfg, arquivo, CHAVE) as nome:
        assert (estado / "bancos" / nome).exists()
    assert (estado / "restaurado").read_bytes() == DESPEJO
    assert list((estado / "bancos").iterdir()) == []


def test_arquivo_final_e_cifrado_com_permissao_restrita(cfg):
    arquivo = gerar_backup(cfg, CHAVE, AGORA)
    assert nomes(cfg) == {arquivo.name}
    assert arquivo.parent == cfg.diretorio
    assert LINHA.strip() not in arquivo.read_bytes()
    assert stat.S_IMODE(arquivo.stat().st_mode) == 0o600
    assert stat.S_IMODE(cfg.diretorio.stat().st_mode) == 0o700


def test_diretorio_aberto_e_fechado_antes_de_gravar(cfg):
    cfg.diretorio.mkdir(mode=0o755)
    cfg.diretorio.chmod(0o755)
    gerar_backup(cfg, CHAVE, AGORA)
    assert stat.S_IMODE(cfg.diretorio.stat().st_mode) == 0o700


def test_despejo_vai_por_pipe_para_o_openssl(cfg, estado):
    gerar_backup(cfg, CHAVE, AGORA)
    assert (estado / "saida").read_text().strip() == "pipe"


def test_arquivo_so_ganha_o_nome_final_depois_do_fsync(cfg, monkeypatch):
    ordem = []
    fsync, replace = os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: (ordem.append("fsync"), fsync(fd))[1])
    monkeypatch.setattr(os, "replace", lambda a, b: (ordem.append("replace"), replace(a, b))[1])
    gerar_backup(cfg, CHAVE, AGORA)
    assert ordem.index("fsync") < ordem.index("replace")


@pytest.mark.parametrize("falha", ["pg_dump", "openssl"])
def test_falha_no_backup_nao_deixa_arquivo_nem_apaga_os_antigos(cfg, estado, falha):
    velhos = {antigo(cfg, 90).name, antigo(cfg, 60).name}
    if falha == "pg_dump":
        (estado / "codigo_pg_dump").write_text("1")
    else:
        cfg = dataclasses.replace(cfg, openssl="/usr/bin/false")
    assert principal([], cfg, KeychainFalso().keychain, AGORA) != 0
    assert nomes(cfg) == velhos


def test_nome_repetido_nao_sobrescreve(cfg):
    primeiro = gerar_backup(cfg, CHAVE, AGORA)
    conteudo = primeiro.read_bytes()
    with pytest.raises(ErroBackup):
        gerar_backup(cfg, CHAVE, AGORA)
    assert primeiro.read_bytes() == conteudo


def _virar_byte(dados: bytes, posicao: int) -> bytes:
    alterado = bytearray(dados)
    alterado[posicao] ^= 0x01
    return bytes(alterado)


@pytest.mark.parametrize(
    "estrago",
    [
        lambda d: _virar_byte(d, 2),
        lambda d: _virar_byte(d, len(d) // 2),
        lambda d: _virar_byte(d, len(d) - 1),
        lambda d: d[:-1],
        lambda d: d[: len(d) // 2],
        lambda d: d[:20],
        lambda d: b"",
        lambda d: d + b"x",
    ],
    ids=["cabecalho", "meio", "selo", "um_byte_a_menos", "metade", "curto", "vazio", "sobra"],
)
def test_arquivo_adulterado_ou_truncado_e_recusado_antes_de_decifrar(
    cfg, estado, estrago, monkeypatch
):
    arquivo = gerar_backup(cfg, CHAVE, AGORA)
    arquivo.write_bytes(estrago(arquivo.read_bytes()))
    (estado / "chamadas").unlink()
    processos = []
    original = subprocess.Popen

    def espiao(argumentos, *args, **kwargs):
        processos.append(argumentos)
        return original(argumentos, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", espiao)
    with pytest.raises(ErroBackup), banco_restaurado(cfg, arquivo, CHAVE):
        pytest.fail("restaurou arquivo estragado")
    assert processos == []
    assert chamadas(estado) == []


def test_chave_errada_e_recusada_antes_de_criar_banco(cfg, estado):
    arquivo = gerar_backup(cfg, CHAVE, AGORA)
    (estado / "chamadas").unlink()
    with pytest.raises(ErroBackup), banco_restaurado(cfg, arquivo, OUTRA_CHAVE):
        pytest.fail("restaurou com outra chave")
    assert chamadas(estado) == []


def test_chave_nunca_vai_para_argumento_ambiente_arquivo_ou_saida(
    cfg, estado, monkeypatch, capfd
):
    vistos = []
    original = subprocess.Popen

    def espiao(argumentos, *args, **kwargs):
        vistos.append(repr(argumentos))
        vistos.append(repr(kwargs.get("env")))
        return original(argumentos, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", espiao)
    falso = KeychainFalso().keychain
    assert principal([], cfg, falso, AGORA) == 0
    assert principal(["restaurar"], cfg, falso, AGORA) == 0
    (estado / "codigo_pg_restore").write_text("1")
    assert principal(["restaurar"], cfg, falso, AGORA) != 0
    saida = capfd.readouterr()
    derivadas = [linha for linha in vistos if "fd:" in linha]
    assert derivadas
    texto = "".join(vistos) + saida.out + saida.err + repr(dict(os.environ))
    for arquivo in [*cfg.diretorio.iterdir(), estado / "chamadas"]:
        texto += arquivo.read_bytes().decode("latin-1")
    assert CHAVE not in texto
    for segredo in _segredos_derivados(CHAVE):
        assert segredo not in texto


def _segredos_derivados(chave: str) -> list[str]:
    return [senha_da_cifra(chave), chave_do_selo(chave).hex()]


def test_selo_usa_chave_propria_diferente_da_cifra(cfg):
    dados = gerar_backup(cfg, CHAVE, AGORA).read_bytes()
    corpo, selo = dados[:-32], dados[-32:]
    cifra = senha_da_cifra(CHAVE)
    assert chave_do_selo(CHAVE).hex() != cifra
    assert hmac.new(chave_do_selo(CHAVE), corpo, hashlib.sha256).digest() == selo
    for outra in (CHAVE.encode(), cifra.encode(), bytes.fromhex(cifra)):
        assert hmac.new(outra, corpo, hashlib.sha256).digest() != selo


def test_sem_chave_o_backup_falha_e_nao_grava_nem_apaga(cfg, capsys):
    velho = antigo(cfg, 90)
    assert principal([], cfg, KeychainFalso(valor=None).keychain, AGORA) != 0
    assert "backup-chave" in capsys.readouterr().err
    assert nomes(cfg) == {velho.name}


def test_chave_nova_e_aleatoria_e_nao_aparece_na_saida(cfg, capsys):
    primeiro, segundo = KeychainFalso(valor=None), KeychainFalso(valor=None)
    assert principal(["criar-chave"], cfg, primeiro.keychain, AGORA) == 0
    criar_chave(cfg, segundo.keychain)
    assert len(primeiro.gravados[0]) >= 43
    assert primeiro.gravados != segundo.gravados
    saida = capsys.readouterr()
    assert primeiro.gravados[0] not in saida.out + saida.err


def test_criar_chave_recusa_sobrescrever(cfg):
    falso = KeychainFalso(valor=CHAVE)
    assert principal(["criar-chave"], cfg, falso.keychain, AGORA) != 0
    assert falso.gravados == []
    assert falso.valor == CHAVE


def test_criar_chave_nao_grava_se_o_keychain_falhar_na_leitura(cfg):
    falso = KeychainFalso(erro=ErroKeychain("travado"))
    assert principal(["criar-chave"], cfg, falso.keychain, AGORA) != 0
    assert falso.gravados == []


def test_criar_chave_recusa_quando_ja_existe_backup(cfg, capsys):
    antigo(cfg, 10)
    falso = KeychainFalso(valor=None)
    assert principal(["criar-chave"], cfg, falso.keychain, AGORA) != 0
    assert falso.gravados == []
    assert "gerenciador de senhas" in capsys.readouterr().err


def test_criar_chave_ignora_arquivo_que_nao_e_backup(cfg):
    cfg.diretorio.mkdir()
    (cfg.diretorio / "notas.txt").write_text("ficticio")
    falso = KeychainFalso(valor=None)
    assert principal(["criar-chave"], cfg, falso.keychain, AGORA) == 0
    assert len(falso.gravados) == 1


def test_retencao_apaga_os_mais_antigos_que_o_prazo(cfg):
    velho = antigo(cfg, 31)
    recente = antigo(cfg, 29)
    atual = antigo(cfg, 0)
    assert aplicar_retencao(cfg, CHAVE, AGORA) == [velho.name]
    assert nomes(cfg) == {recente.name, atual.name}


def test_retencao_so_apaga_o_nome_exato_dentro_do_diretorio(cfg, tmp_path):
    atual = antigo(cfg, 0)
    valido = atual.read_bytes()
    exato = nome_do_backup(cfg, AGORA - timedelta(days=90))
    intrusos = [
        exato + ".bak",
        "x" + exato,
        "." + exato + ".abcd.tmp",
        exato.upper(),
        "pleito-20299999-000000.dump.enc",
        "pleito-2029111-000000.dump.enc",
        "pleito-20290101.dump.enc",
        "notas.txt",
    ]
    for nome in intrusos:
        (cfg.diretorio / nome).write_bytes(valido)
    (cfg.diretorio / "sub").mkdir()
    dentro = cfg.diretorio / "sub" / exato
    dentro.write_bytes(valido)
    fora = tmp_path / exato
    fora.write_bytes(valido)
    assert aplicar_retencao(cfg, CHAVE, AGORA) == []
    assert nomes(cfg) == {atual.name, "sub", *intrusos}
    assert dentro.exists() and fora.exists()


def test_retencao_nao_segue_nem_apaga_symlink(cfg, tmp_path):
    valido = antigo(cfg, 0).read_bytes()
    alvo = tmp_path / "alvo-fora"
    alvo.write_bytes(valido)
    atalho = cfg.diretorio / nome_do_backup(cfg, AGORA - timedelta(days=90))
    atalho.symlink_to(alvo)
    assert aplicar_retencao(cfg, CHAVE, AGORA) == []
    assert atalho.is_symlink()
    assert alvo.read_bytes() == valido


def test_diretorio_que_e_symlink_e_recusado(cfg, tmp_path):
    real = tmp_path / "outro-lugar"
    real.mkdir()
    exato = real / nome_do_backup(cfg, AGORA - timedelta(days=90))
    exato.write_bytes(b"ficticio")
    cfg.diretorio.symlink_to(real)
    with pytest.raises(ErroBackup):
        aplicar_retencao(cfg, CHAVE, AGORA)
    with pytest.raises(ErroBackup):
        gerar_backup(cfg, CHAVE, AGORA)
    assert [item.name for item in real.iterdir()] == [exato.name]


def test_retencao_nunca_apaga_o_mais_recente_valido(cfg):
    mais_velho = antigo(cfg, 200)
    ultimo_bom = antigo(cfg, 100)
    estragado = antigo(cfg, 50, b"arquivo estragado")
    assert aplicar_retencao(cfg, CHAVE, AGORA) == [mais_velho.name]
    assert nomes(cfg) == {ultimo_bom.name, estragado.name}


def test_retencao_nao_apaga_vencido_de_outra_chave_nem_corrompido(cfg):
    de_outra = gerar_backup(cfg, OUTRA_CHAVE, AGORA - timedelta(days=300))
    corrompido = antigo(cfg, 200)
    corrompido.write_bytes(corrompido.read_bytes()[:-1])
    vencido = antigo(cfg, 100)
    atual = antigo(cfg, 0)
    assert aplicar_retencao(cfg, CHAVE, AGORA) == [vencido.name]
    assert nomes(cfg) == {de_outra.name, corrompido.name, atual.name}


def test_retencao_sem_nenhum_valido_nao_apaga_nada(cfg):
    primeiro = antigo(cfg, 200, b"estragado")
    segundo = antigo(cfg, 100, b"estragado")
    assert aplicar_retencao(cfg, CHAVE, AGORA) == []
    assert nomes(cfg) == {primeiro.name, segundo.name}


def test_retencao_negativa_guarda_tudo(cfg):
    velho = antigo(cfg, 400)
    atual = antigo(cfg, 0)
    assert aplicar_retencao(dataclasses.replace(cfg, retencao_dias=-1), CHAVE, AGORA) == []
    assert nomes(cfg) == {velho.name, atual.name}


def test_backup_bem_sucedido_aplica_a_retencao(cfg, capsys):
    velho = antigo(cfg, 90)
    assert principal([], cfg, KeychainFalso().keychain, AGORA) == 0
    assert nomes(cfg) == {nome_do_backup(cfg, AGORA)}
    assert velho.name not in nomes(cfg)
    assert nome_do_backup(cfg, AGORA) in capsys.readouterr().out


def test_retencao_e_diretorio_vem_do_config():
    cfg = configuracao_backup()
    assert cfg.retencao_dias == carregar("limites")["retencao_dias"]["backup"]
    assert cfg.diretorio == RAIZ / "dados/backup"
    proibidos = carregar("repositorio")["caminhos"]["segmentos_proibidos"]
    assert cfg.diretorio.relative_to(RAIZ).parts[0] in proibidos


@pytest.mark.parametrize(
    "nome",
    [
        "pleito",
        "postgres",
        "template1",
        "pleito_restauracao_",
        "pleito_restauracao_x",
        "pleito_restauracao_0123456789ab; --",
        "outro_0123456789ab",
    ],
)
def test_restauracao_recusa_banco_que_nao_seja_descartavel(cfg, estado, nome):
    arquivo = gerar_backup(cfg, CHAVE, AGORA)
    (estado / "chamadas").unlink()
    with pytest.raises(ErroBackup), banco_restaurado(cfg, arquivo, CHAVE, nome):
        pytest.fail("aceitou banco proibido")
    assert chamadas(estado) == []


@pytest.mark.parametrize("prefixo", ["", "plei", "pleito"])
def test_banco_real_e_recusado_mesmo_com_prefixo_mal_configurado(cfg, estado, prefixo):
    cfg = dataclasses.replace(cfg, prefixo_descartavel=prefixo)
    arquivo = gerar_backup(cfg, CHAVE, AGORA)
    (estado / "chamadas").unlink()
    with pytest.raises(ErroBackup), banco_restaurado(cfg, arquivo, CHAVE, "pleito"):
        pytest.fail("aceitou o banco real")
    assert chamadas(estado) == []


def test_restauracao_nao_apaga_banco_que_nao_criou(cfg, estado):
    arquivo = gerar_backup(cfg, CHAVE, AGORA)
    nome = "pleito_restauracao_0123456789ab"
    (estado / "bancos" / nome).write_text("de outra pessoa")
    with pytest.raises(ErroBackup), banco_restaurado(cfg, arquivo, CHAVE, nome):
        pytest.fail("usou banco que ja existia")
    assert "dropdb" not in chamadas(estado)
    assert (estado / "bancos" / nome).read_text() == "de outra pessoa"


def test_falha_do_pg_restore_apaga_o_banco_criado(cfg, estado):
    arquivo = gerar_backup(cfg, CHAVE, AGORA)
    (estado / "codigo_pg_restore").write_text("1")
    with pytest.raises(ErroBackup), banco_restaurado(cfg, arquivo, CHAVE):
        pytest.fail("seguiu depois de falha")
    assert chamadas(estado)[-1] == "dropdb"
    assert list((estado / "bancos").iterdir()) == []


def test_comando_restaurar_usa_o_ultimo_backup_integro_e_mostra_as_linhas(cfg, capsys):
    bom = antigo(cfg, 2)
    antigo(cfg, 1, b"estragado")
    assert principal(["restaurar"], cfg, KeychainFalso().keychain, AGORA) == 0
    saida = capsys.readouterr().out
    assert bom.name in saida
    assert "pleito.vaga: 3" in saida


def test_textos_dizem_o_limite_do_backup_e_do_teste(cfg, capsys):
    falso = KeychainFalso().keychain
    assert principal([], cfg, falso, AGORA) == 0
    assert "só neste Mac" in capsys.readouterr().out
    assert principal(["restaurar"], cfg, falso, AGORA) == 0
    assert f"O banco {cfg.banco} não foi tocado" in capsys.readouterr().out


@pytest.fixture
def sentinelas():
    recebidos: list[int] = []
    anteriores = {
        sinal: signal.signal(sinal, lambda numero, _quadro: recebidos.append(numero))
        for sinal in (signal.SIGTERM, signal.SIGHUP)
    }
    yield {sinal: signal.getsignal(sinal) for sinal in anteriores}
    for sinal, anterior in anteriores.items():
        signal.signal(sinal, anterior)


def tratadores() -> dict:
    return {sinal: signal.getsignal(sinal) for sinal in (signal.SIGTERM, signal.SIGHUP)}


@pytest.mark.parametrize("sinal", [signal.SIGTERM, signal.SIGHUP], ids=["term", "hup"])
def test_sinal_com_o_banco_restaurado_apaga_o_banco(cfg, estado, sentinelas, sinal):
    arquivo = gerar_backup(cfg, CHAVE, AGORA)
    with pytest.raises(ErroBackup), banco_restaurado(cfg, arquivo, CHAVE):
        signal.raise_signal(sinal)
        pytest.fail("seguiu depois do sinal")
    assert list((estado / "bancos").iterdir()) == []
    assert tratadores() == sentinelas


@pytest.mark.parametrize("programa", ["createdb", "pg_restore", "dropdb"])
@pytest.mark.parametrize("sinal", ["TERM", "HUP"])
def test_sinal_em_qualquer_etapa_nao_deixa_banco_para_tras(
    cfg, estado, sentinelas, programa, sinal
):
    arquivo = gerar_backup(cfg, CHAVE, AGORA)
    (estado / f"sinal_{programa}").write_text(sinal)
    with pytest.raises(ErroBackup), banco_restaurado(cfg, arquivo, CHAVE):
        pass
    assert list((estado / "bancos").iterdir()) == []
    assert tratadores() == sentinelas


def test_restauracao_sem_sinal_devolve_os_tratadores(cfg, sentinelas):
    arquivo = gerar_backup(cfg, CHAVE, AGORA)
    with banco_restaurado(cfg, arquivo, CHAVE):
        assert tratadores() != sentinelas
    assert tratadores() == sentinelas


def test_comando_restaurar_sem_tabelas_falha(cfg, estado):
    gerar_backup(cfg, CHAVE, AGORA)
    (estado / "linhas").write_text("")
    assert principal(["restaurar"], cfg, KeychainFalso().keychain, AGORA) != 0


def test_comando_restaurar_sem_backup_falha(cfg, capsys):
    assert principal(["restaurar"], cfg, KeychainFalso().keychain, AGORA) != 0
    assert "make backup" in capsys.readouterr().err


def test_comando_restaurar_recusa_o_banco_pleito(cfg, estado):
    gerar_backup(cfg, CHAVE, AGORA)
    (estado / "chamadas").unlink()
    falso = KeychainFalso().keychain
    assert principal(["restaurar", "--banco", "pleito"], cfg, falso, AGORA) != 0
    assert chamadas(estado) == []


def test_backup_roda_depois_do_resumo_e_antes_do_monitor():
    rotinas = agendamento_do_config().rotinas
    ordem = [rotina.nome for rotina in rotinas]
    por_nome = {rotina.nome: rotina for rotina in rotinas}
    assert ordem.index("resumo") < ordem.index("backup") < ordem.index("monitor")
    assert ordem[-1] == "monitor"
    assert por_nome["resumo"].horario < por_nome["backup"].horario < por_nome["monitor"].horario
    assert por_nome["backup"].comando == ("/usr/bin/make", "backup")
