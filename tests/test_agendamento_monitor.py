from __future__ import annotations

import base64
import copy
import json
from dataclasses import replace
from datetime import datetime, timedelta
from email import policy
from email.parser import BytesParser

import httpx
import pytest
import respx

from src.agendamento.configuracao import Agendamento, Rotina, agendamento_do_config
from src.agendamento.executor import executar as executar_rotinas
from src.agendamento.monitor import configuracao_monitor, executar
from src.config import RAIZ, carregar
from src.email.configuracao import configuracao_gmail
from src.email.oauth import ClienteOAuth
from src.email.resumo import ClienteResumo, configuracao_resumo

DESTINO = "destino@exemplo.invalid"
OUTRO = "outro@exemplo.invalid"
ENVIAR = ["--enviar"]
CLIENTE = ClienteOAuth("id-ficticio.apps.exemplo", "segredo-ficticio")


class ChaveFalsa:
    def ler(self) -> str:
        return "refresh-ficticio"

    def gravar(self, valor: str) -> None:
        pass


def dia(hora: int, minuto: int, dias: int = 0) -> datetime:
    return datetime(2030, 1, 10, hora, minuto) + timedelta(days=dias)


def agendamento() -> Agendamento:
    return Agendamento(
        rotulo="teste.rotinas",
        tolerancia_min=10,
        timeout_min=20,
        interpretador="venv/py",
        retry_ao_acordar=True,
        rotinas=(
            Rotina("resumo", ("make", "resumo"), horario="07:45"),
            Rotina("monitor", ("make", "monitor"), horario="22:00"),
        ),
        socorro="monitor",
    )


def entrada(status: str, dias: int = 0, rotina: str = "resumo") -> dict:
    return {
        "rotina": rotina,
        "janela": dia(7, 45, dias).isoformat(),
        "em": dia(7, 46, dias).isoformat(),
        "status": status,
        "recuperada": False,
    }


@pytest.fixture
def monitor(tmp_path):
    return replace(
        configuracao_monitor(),
        registro=tmp_path / "execucoes.json",
        avisados=tmp_path / "avisos.json",
        rotinas=("resumo",),
    )


def gravar(monitor, *entradas: dict) -> None:
    monitor.registro.write_text(json.dumps(list(entradas)), encoding="utf-8")


def rodar(monitor, argumentos=ENVIAR, agora=None, destino_do_cliente=DESTINO) -> int:
    resumo = configuracao_resumo()

    def criar(variaveis, http):
        return ClienteResumo(
            configuracao_gmail(copy.deepcopy(carregar("emails"))),
            ChaveFalsa(),
            http,
            {resumo.variavel_destino: destino_do_cliente},
            resumo,
            CLIENTE,
        )

    return executar(
        argumentos,
        {resumo.variavel_destino: DESTINO},
        agora or dia(22, 0),
        criar,
        monitor,
        agendamento(),
    )


@pytest.fixture
def gmail():
    with respx.mock(assert_all_called=False) as rede:
        cfg = configuracao_gmail(copy.deepcopy(carregar("emails")))
        token = rede.post(cfg.url_token).mock(
            return_value=httpx.Response(200, json={"access_token": "acesso-1"})
        )
        rotulos = rede.get(f"{cfg.url_api}/labels").mock(
            return_value=httpx.Response(
                200, json={"labels": [{"id": "Label_77", "name": configuracao_resumo().rotulo}]}
            )
        )
        envio = rede.post(f"{cfg.url_api}/messages/send").mock(
            return_value=httpx.Response(200, json={"id": "enviada1"})
        )
        envio.rotulagem = rede.post(f"{cfg.url_api}/messages/enviada1/modify").mock(
            return_value=httpx.Response(200, json={"id": "enviada1"})
        )
        envio.token, envio.rotulos = token, rotulos
        yield envio


def mensagem(envio, indice: int = -1):
    bruto = json.loads(envio.calls[indice].request.content)["raw"]
    return BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(bruto))


def test_dia_normal_nao_gera_aviso(monitor, gmail):
    gravar(monitor, entrada("ok"))
    assert rodar(monitor) == 0
    assert gmail.call_count == 0


@pytest.mark.parametrize("status", ["perdida", "falha", "timeout"])
def test_janela_sem_resumo_gera_um_aviso_so_para_o_destino(monitor, gmail, status):
    gravar(monitor, entrada(status))
    assert rodar(monitor) == 0
    assert gmail.call_count == 1
    enviada = mensagem(gmail)
    assert enviada["To"] == DESTINO
    assert not enviada["Cc"] and not enviada["Bcc"]
    assert enviada["Subject"] == monitor.assunto_janela
    assert monitor.motivos[status] in enviada.get_content()
    assert "10/01 07:45" in enviada.get_content()


def test_janela_sem_nenhuma_entrada_gera_aviso(monitor, gmail):
    gravar(monitor, entrada("ok", dias=-1))
    rodar(monitor)
    assert gmail.call_count == 1
    assert monitor.motivos["sem_registro"] in mensagem(gmail).get_content()


def test_segunda_execucao_nao_manda_segundo_aviso(monitor, gmail):
    gravar(monitor, entrada("falha"))
    rodar(monitor)
    assert rodar(monitor, agora=dia(23, 0)) == 0
    assert gmail.call_count == 1


def test_janela_nova_perdida_avisa_sem_repetir_a_antiga(monitor, gmail):
    gravar(monitor, entrada("falha"))
    rodar(monitor)
    gravar(monitor, entrada("falha"), entrada("falha", dias=1))
    rodar(monitor, agora=dia(22, 0, 1))
    assert gmail.call_count == 2
    texto = mensagem(gmail).get_content()
    assert "11/01 07:45" in texto and "10/01 07:45" not in texto


def test_dia_anterior_sem_registro_nao_some_atras_da_janela_de_hoje(monitor, gmail):
    gravar(monitor, entrada("ok", dias=-2), entrada("ok"))
    rodar(monitor)
    texto = mensagem(gmail).get_content()
    assert "09/01 07:45" in texto and "10/01 07:45" not in texto


def test_janela_anterior_ao_inicio_do_registro_nao_conta(monitor, gmail):
    gravar(monitor, entrada("ok"))
    rodar(monitor)
    assert gmail.call_count == 0


def test_janela_ainda_dentro_da_carencia_nao_conta(monitor, gmail):
    gravar(monitor, entrada("ok", dias=-1))
    rodar(monitor, agora=dia(8, 0))
    assert gmail.call_count == 0


def test_dry_run_e_o_padrao_nao_envia_e_nao_consome_o_aviso(monitor, gmail, capsys):
    gravar(monitor, entrada("falha"))
    assert rodar(monitor, argumentos=[]) == 0
    assert gmail.call_count == 0
    assert monitor.motivos["falha"] in capsys.readouterr().out
    assert not monitor.avisados.exists()
    rodar(monitor)
    assert gmail.call_count == 1


def test_destino_diferente_e_recusado_e_o_aviso_fica_pendente(monitor, gmail):
    gravar(monitor, entrada("falha"))
    assert rodar(monitor, destino_do_cliente=OUTRO) == 2
    assert gmail.call_count == 0
    assert rodar(monitor) == 0
    assert gmail.call_count == 1


@pytest.mark.parametrize(
    ("conteudo", "problema"),
    [
        (None, "ausente"),
        ("", "vazio"),
        ("[]", "vazio"),
        ("[{\"rotina\"", "corrompido"),
        ("{}", "corrompido"),
        ("[1, 2]", "corrompido"),
        ("[{\"rotina\": \"resumo\", \"janela\": null, \"em\": \"ontem\", \"status\": \"ok\"}]",
         "corrompido"),
    ],
)
def test_registro_ruim_vira_aviso_proprio_uma_vez(monitor, gmail, conteudo, problema):
    if conteudo is not None:
        monitor.registro.write_text(conteudo, encoding="utf-8")
    assert rodar(monitor) == 0
    rodar(monitor, agora=dia(22, 0, 1))
    assert gmail.call_count == 1
    enviada = mensagem(gmail)
    assert enviada["Subject"] == monitor.assunto_registro
    esperado = monitor.problemas[problema].format(
        caminho=monitor.registro.name, log=monitor.log.relative_to(RAIZ)
    )
    assert enviada.get_content().split() == esperado.split()


def test_registro_que_volta_a_quebrar_avisa_de_novo(monitor, gmail):
    monitor.registro.write_text("x", encoding="utf-8")
    rodar(monitor)
    gravar(monitor, entrada("ok"))
    rodar(monitor)
    monitor.registro.write_text("x", encoding="utf-8")
    rodar(monitor)
    assert gmail.call_count == 2


@pytest.mark.parametrize(
    ("falha", "envios_depois"),
    [
        (httpx.ReadTimeout("sem resposta"), 1),
        (httpx.ConnectError("sem rede"), 2),
        (httpx.Response(400, json={}), 2),
    ],
)
def test_so_repete_quando_o_envio_com_certeza_nao_saiu(monitor, gmail, falha, envios_depois):
    gravar(monitor, entrada("falha"))
    ok = gmail.return_value
    gmail.mock(side_effect=[falha, ok])
    with pytest.raises(httpx.HTTPError):
        rodar(monitor)
    rodar(monitor)
    assert gmail.call_count == envios_depois


def test_envio_sem_rotulo_nao_repete(monitor, gmail):
    gmail.rotulagem.mock(return_value=httpx.Response(500))
    gravar(monitor, entrada("falha"))
    assert rodar(monitor) == 3
    assert rodar(monitor) == 0
    assert gmail.call_count == 1


def test_estado_de_avisos_corrompido_avisa_uma_vez_e_se_recompoe(monitor, gmail):
    gravar(monitor, entrada("falha"))
    monitor.avisados.write_text("{{", encoding="utf-8")
    rodar(monitor)
    rodar(monitor)
    assert gmail.call_count == 1


def test_monitor_nunca_roda_a_rotina_que_falhou(monitor, gmail, monkeypatch):
    def proibido(*args, **kwargs):
        raise AssertionError

    monkeypatch.setattr("subprocess.run", proibido)
    gravar(monitor, entrada("falha"))
    antes = monitor.registro.read_bytes()
    rodar(monitor)
    assert monitor.registro.read_bytes() == antes


def test_executor_chama_so_o_monitor_quando_o_registro_esta_corrompido(tmp_path):
    registro = tmp_path / "execucoes.json"
    registro.write_text("{{", encoding="utf-8")
    chamadas = []
    with pytest.raises(ValueError):
        executar_rotinas(
            agendamento(), registro, dia(9, 0), lambda r: chamadas.append(r.nome) or 0
        )
    assert chamadas == ["monitor"]
    assert registro.read_text(encoding="utf-8") == "{{"


@pytest.mark.parametrize(
    "conteudo",
    ["[1, 2]", "{}", '[{"rotina": "resumo"}]', "", "{{"],
)
def test_executor_so_roda_o_monitor_com_registro_mal_formado(tmp_path, conteudo):
    registro = tmp_path / "execucoes.json"
    registro.write_text(conteudo, encoding="utf-8")
    cfg = agendamento()
    organizar = Rotina("gmail_organizar", ("make", "gmail-organizar"), intervalo_min=30)
    cfg = replace(cfg, rotinas=(organizar, *cfg.rotinas))
    chamadas = []
    with pytest.raises(ValueError):
        executar_rotinas(cfg, registro, dia(9, 0), lambda r: chamadas.append(r.nome) or 0)
    assert chamadas == ["monitor"]
    assert registro.read_text(encoding="utf-8") == conteudo


@pytest.mark.parametrize(
    "resposta",
    [
        httpx.Response(503, json={}),
        httpx.Response(200, content=b"<html>"),
        httpx.Response(200, json={}),
    ],
)
def test_envio_que_pode_ter_saido_nao_repete(monitor, gmail, resposta):
    gravar(monitor, entrada("falha"))
    ok = gmail.return_value
    gmail.mock(side_effect=[resposta, ok])
    with pytest.raises((httpx.HTTPError, ValueError, KeyError)):
        rodar(monitor)
    assert rodar(monitor) == 0
    assert gmail.call_count == 1


@pytest.mark.parametrize("etapa", ["token", "rotulos"])
@pytest.mark.parametrize(
    "falha",
    [
        httpx.ReadTimeout("sem resposta"),
        httpx.Response(503, json={}),
        httpx.Response(200, content=b"<html>"),
    ],
)
def test_falha_antes_do_envio_libera_novo_envio(monitor, gmail, etapa, falha):
    gravar(monitor, entrada("falha"))
    rota = getattr(gmail, etapa)
    ok = rota.return_value
    rota.mock(side_effect=[falha, ok])
    with pytest.raises((httpx.HTTPError, ValueError, KeyError)):
        rodar(monitor)
    assert gmail.call_count == 0
    assert rodar(monitor) == 0
    assert gmail.call_count == 1


def test_dry_run_nao_grava_estado_nem_quando_o_registro_se_recupera(monitor, gmail):
    monitor.avisados.write_text('["registro|vazio"]', encoding="utf-8")
    gravar(monitor, entrada("ok"))
    assert rodar(monitor, argumentos=[]) == 0
    assert monitor.avisados.read_text(encoding="utf-8") == '["registro|vazio"]'


def test_assunto_com_quebra_de_linha_e_recusado(monitor, gmail, capsys):
    gravar(monitor, entrada("falha"))
    ruim = replace(monitor, assunto_janela="aviso\nBcc: outro@exemplo.invalid")
    assert rodar(ruim) == 2
    assert gmail.call_count == 0
    assert monitor.erro_assunto in capsys.readouterr().err
    assert not monitor.avisados.exists()


def test_email_nao_leva_caminho_absoluto_da_maquina(monitor, gmail):
    dentro = replace(monitor, registro=RAIZ / "dados" / "agendamento" / "inexistente-teste.json")
    rodar(dentro)
    texto = mensagem(gmail).get_content()
    assert "dados/agendamento/inexistente-teste.json" in texto
    assert str(RAIZ) not in texto


def test_config_liga_o_monitor_por_ultimo_e_em_dry_run():
    cfg = agendamento_do_config()
    ultima = cfg.rotinas[-1]
    assert ultima.nome == cfg.socorro == "monitor"
    assert ultima.horario == carregar("limites")["horarios"]["monitor"]
    assert "--enviar" not in " ".join(ultima.comando)
    vigiadas = set(configuracao_monitor().rotinas)
    assert vigiadas <= {r.nome for r in cfg.rotinas if r.horario}


def agendamento_com_backup() -> Agendamento:
    resumo, ultimo = agendamento().rotinas
    backup = Rotina("backup", ("make", "backup"), horario="08:15")
    return replace(agendamento(), rotinas=(resumo, backup, ultimo))


def entrada_de_backup(status: str, dias: int = 0) -> dict:
    return {
        "rotina": "backup",
        "janela": dia(8, 15, dias).isoformat(),
        "em": dia(8, 16, dias).isoformat(),
        "status": status,
        "recuperada": False,
    }


@pytest.fixture
def monitor_com_backup(monitor):
    return replace(monitor, rotinas=configuracao_monitor().rotinas)


def rodar_com_backup(monitor, capsys) -> str:
    assert executar([], {configuracao_resumo().variavel_destino: DESTINO}, dia(22, 0),
                    None, monitor, agendamento_com_backup()) == 0
    return capsys.readouterr().out


def test_config_vigia_o_backup_com_texto_proprio():
    cfg = configuracao_monitor()
    assert set(cfg.rotinas) == {"resumo", "backup"}
    for nome in set(cfg.rotinas) - {"resumo"}:
        textos = cfg.por_rotina[nome]
        assert textos["assunto"] != cfg.assunto_janela
        assert textos["corpo"] != cfg.corpo_janela
        assert textos["motivos"]["falha"] != cfg.motivos["falha"]


@pytest.mark.parametrize("status", ["falha", "timeout", "perdida"])
def test_backup_sem_sucesso_gera_aviso_que_nao_fala_do_resumo(
    monitor_com_backup, capsys, status
):
    gravar(monitor_com_backup, entrada("ok"), entrada_de_backup(status))
    saida = rodar_com_backup(monitor_com_backup, capsys)
    textos = monitor_com_backup.por_rotina["backup"]
    assert textos["assunto"] in saida
    assert "backup de 10/01 08:15" in saida
    assert "resumo" not in saida
    assert "reenviar" not in saida


def test_backup_nunca_registrado_tambem_avisa(monitor_com_backup, capsys):
    gravar(monitor_com_backup, entrada("ok"))
    saida = rodar_com_backup(monitor_com_backup, capsys)
    assert monitor_com_backup.motivos["sem_registro"] in saida


def test_backup_nao_cobra_janela_anterior_ao_primeiro_registro_dele(monitor_com_backup, capsys):
    antigas = [entrada("ok", dias=d) for d in (-2, -1, 0)]
    gravar(monitor_com_backup, *antigas, entrada_de_backup("ok"))
    assert monitor_com_backup.comando["sem_aviso"] in rodar_com_backup(monitor_com_backup, capsys)


def test_aviso_so_de_resumo_fica_igual_com_o_backup_vigiado(monitor_com_backup, capsys):
    gravar(monitor_com_backup, entrada("falha"), entrada_de_backup("ok"))
    saida = rodar_com_backup(monitor_com_backup, capsys)
    cfg = monitor_com_backup
    linha = cfg.linha_janela.format(
        rotina="resumo", janela="10/01 07:45", motivo=cfg.motivos["falha"]
    )
    corpo = cfg.corpo_janela.format(linhas=linha, log=cfg.log.relative_to(RAIZ))
    assert cfg.comando["assunto"].format(assunto=cfg.assunto_janela) in saida
    assert saida.endswith(corpo.strip() + "\n")


def test_resumo_e_backup_perdidos_saem_num_aviso_com_cada_texto(monitor_com_backup, gmail):
    gravar(monitor_com_backup, entrada("falha"), entrada_de_backup("falha"))
    cfg = monitor_com_backup
    resumo = configuracao_resumo()

    def criar(variaveis, http):
        return ClienteResumo(
            configuracao_gmail(copy.deepcopy(carregar("emails"))),
            ChaveFalsa(),
            http,
            {resumo.variavel_destino: DESTINO},
            resumo,
            CLIENTE,
        )

    variaveis = {resumo.variavel_destino: DESTINO}
    for _ in range(2):
        executar(ENVIAR, variaveis, dia(22, 0), criar, cfg, agendamento_com_backup())
    assert gmail.call_count == 1
    enviada = mensagem(gmail)
    assert enviada["Subject"] == cfg.assunto_varias
    texto = enviada.get_content()
    assert cfg.motivos["falha"] in texto
    assert cfg.por_rotina["backup"]["motivos"]["falha"] in texto
