# Agendamento por launchd

Fonte única: o bloco `agendamento` e `horarios` de `config/limites.yaml`. O plist não é
versionado e nunca é instalado pelo agente.

## Como funciona

- `make agendamento-plist` gera `dados/agendamento/br.pleito.rotinas.plist` com uma janela
  `StartCalendarInterval` por rotina de horário fixo e um `StartInterval` pelo menor intervalo
  de rotina periódica; `RunAtLoad` fica ligado.
- Cada disparo roda `python -m src.agendamento.executor`, que decide por rotina:
  - horário fixo: roda a janela mais recente ainda não registrada; se o atraso passar de
    `tolerancia_min` (Mac dormindo) e `retry_ao_acordar` for verdadeiro, roda uma vez e marca
    `recuperada`; se for falso, registra `perdida` e não roda;
  - intervalo: roda quando o intervalo menos a tolerância passou desde a última execução.
- O registro fica em `dados/agendamento/execucoes.json` (fora do git).

A primeira rotina é `descoberta` (`make descobrir`, `docs/coleta.md`), no horário
`horarios.descoberta`. Ela roda antes do resumo, e o `retry_ao_acordar` vale para ela. Sem
inventário ou com a triagem quebrada ela fica registrada como `falha`. Com `sistema_ativo`
desligado fica como `ok`, e o `agendamento.log` diz "pulada, sistema desligado". O relatório sai no
mesmo log.

## Monitor das janelas

`make monitor` roda como última rotina, no horário `horarios.monitor`. Ele só lê o registro e
avisa; nunca roda de novo a rotina que falhou. Ele confere se a rotina rodou, não se o email
chegou: enquanto a rotina `resumo` estiver em dry-run, `ok` no registro não quer dizer enviado.

- Rotinas vigiadas e quantos dias para trás ele confere: `rotinas` e `dias_conferidos` em
  `config/monitor.yaml`. Só entra rotina de horário fixo.
- Uma janela conta como perdida quando não há execução `ok` naquele dia e já passaram
  `timeout_min` mais `tolerancia_min` do horário. Dias anteriores à primeira linha do registro
  não contam.
- Cada janela gera no máximo um aviso. O que já foi avisado fica em
  `dados/agendamento/avisos.json`.
- Registro ausente, vazio ou corrompido vira um aviso próprio, uma vez até voltar ao normal. Com
  o registro corrompido, o executor roda só o monitor e para com erro. Se o arquivo sumir, o
  executor recria o registro antes de o monitor rodar; esse caso só aparece em `make monitor`
  rodado à mão.
- O envio segue a ADR 0024: dry-run por padrão, só para `PLEITO_EMAIL_DESTINO`, com o mesmo
  rótulo do resumo. Para enviar de verdade, rode `make monitor ARGS=--enviar` ou acrescente
  `"ARGS=--enviar"` ao `comando` da rotina `monitor` em `config/limites.yaml`.

Limite: com o Mac desligado o monitor também não roda. O aviso só sai quando o Mac voltar.

## Backup do banco

A rotina `backup` roda `make backup` (`docs/banco.md`) no horário `horarios.backup`, depois do
resumo e antes do `monitor`, que continua por último. Falha sai com código diferente de zero e
fica registrada como `falha`; o motivo sai no `agendamento.log`. O `monitor` também vigia o
backup, com texto próprio em `janela.por_rotina` de `config/monitor.yaml`; o email só sai com
`--enviar`, como o do resumo. A cobrança começa no primeiro registro do backup, para não acusar
dias de antes de a rotina existir; sem registro nenhum, ela conta como as outras. Antes da primeira janela, rode `make backup-chave`. Com o agendamento já
instalado, repita os passos abaixo para a janela nova entrar no plist.

## Instalação manual (item M3)

1. `make agendamento-plist`
2. `cp dados/agendamento/br.pleito.rotinas.plist ~/Library/LaunchAgents/`
3. `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/br.pleito.rotinas.plist`
4. Conferir: `launchctl print gui/$(id -u)/br.pleito.rotinas`

O rótulo vem de `agendamento.rotulo`. Para remover: `launchctl bootout gui/$(id -u)/<rótulo>`.

## Despertar do Mac (pmset)

Comando manual, com o horário de `horarios.descoberta` menos alguns minutos de folga (ADR 0014):

    sudo pmset repeat wakeorpoweron MTWRFSU 06:25:00

Conferir com `pmset -g sched`; cancelar com `sudo pmset repeat cancel`. O agente nunca roda
`sudo` nem `pmset`.
