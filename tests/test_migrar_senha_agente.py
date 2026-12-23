from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

DOCKER_FALSO = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$REGISTRO_ARGUMENTOS"
cat >> "$REGISTRO_ENTRADA"
"""
SENHA = "senha-ficticia_123"
REVOGACAO = "ALTER ROLE pleito_agente_login WITH NOLOGIN PASSWORD NULL;"


@pytest.fixture
def migrar(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "bin").mkdir()
    (tmp_path / "db/migrations").mkdir(parents=True)
    (tmp_path / "db/policies").mkdir()
    (tmp_path / "db/migrations/0000_controle.sql").write_text("SELECT 0;\n")
    (tmp_path / "db/policies/0001_ficticia.sql").write_text("SELECT 1;\n")
    shutil.copy(Path("scripts/migrar.sh"), tmp_path / "scripts/migrar.sh")
    docker = tmp_path / "bin/docker"
    docker.write_text(DOCKER_FALSO)
    docker.chmod(0o755)
    (tmp_path / "argumentos").touch()
    (tmp_path / "entrada").touch()

    def executar(senha_agente: str | None):
        linhas = ["POSTGRES_USER=dono", "POSTGRES_DB=pleito", "POSTGRES_APP_PASSWORD=ficticia"]
        if senha_agente is not None:
            linhas.append(f"POSTGRES_AGENT_PASSWORD='{senha_agente}'")
        (tmp_path / ".env").write_text("\n".join(linhas) + "\n")
        ambiente = {k: v for k, v in os.environ.items() if not k.startswith("POSTGRES_")}
        ambiente |= {
            "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
            "REGISTRO_ARGUMENTOS": str(tmp_path / "argumentos"),
            "REGISTRO_ENTRADA": str(tmp_path / "entrada"),
        }
        resultado = subprocess.run(
            ["/bin/bash", "scripts/migrar.sh"],
            cwd=tmp_path,
            env=ambiente,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return (
            resultado,
            (tmp_path / "argumentos").read_text(),
            (tmp_path / "entrada").read_text(),
        )

    return executar


@pytest.mark.parametrize("senha", (None, ""))
def test_migrar_sem_a_senha_do_agente_revoga_o_login_e_apaga_a_senha(migrar, senha):
    resultado, _, entrada = migrar(senha)
    assert resultado.returncode == 0, resultado.stderr
    assert "SELECT 1;" in entrada
    assert REVOGACAO in entrada
    assert "WITH LOGIN" not in entrada


def test_migrar_liga_o_login_do_agente_sem_expor_a_senha_em_argumento(migrar):
    resultado, argumentos, entrada = migrar(SENHA)
    assert resultado.returncode == 0, resultado.stderr
    assert f"ALTER ROLE pleito_agente_login WITH LOGIN PASSWORD '{SENHA}';" in entrada
    assert REVOGACAO not in entrada
    assert SENHA not in argumentos
    assert SENHA not in resultado.stdout + resultado.stderr


def test_migrar_recusa_senha_do_agente_com_caractere_de_sql(migrar):
    resultado, _, entrada = migrar('x"; DROP ROLE pleito_app; --')
    assert resultado.returncode != 0
    assert "DROP ROLE" not in entrada
