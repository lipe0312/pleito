# Coleta de vagas

Fontes, limites e como acrescentar uma. Tudo que muda por fonte fica em `config/fontes.yaml`;
o código só traduz a resposta em `VagaBruta`.

## Regras que valem para toda fonte (`src/coletor/base.py`)

- allowlist: só domínio de fonte com `ativa` verdadeiro; redirect para fora dela é recusado
  antes de requisitar o destino, e redirect para `http` ou para host que o `robots.txt` proíbe
  também
- termos: sem `termos.revisado_em` e veredito `permite` ou `permite_com_condicao` a fonte não
  coleta (`docs/fontes-termos.md`)
- rps: `PLEITO_RATE_LIMIT_RPS` do `.env`, aplicado a cada requisição, inclusive à repetição
  depois de 429
- 429: até `rede.tentativas` (`config/limites.yaml`) tentativas; entre elas espera
  `backoff_429.base_s` dobrando a cada vez, no máximo `backoff_429.max_s`; o `Retry-After` pode
  alongar a espera, nunca passar do teto. Acabadas as tentativas, a fonte devolve o 429 como erro

## Fontes de ATS por empresa (F4.6)

| Fonte | Endpoint (em `fontes.<slug>.endpoint`) | Identificador |
| --- | --- | --- |
| `workable` | `apply.workable.com/api/v1/widget/accounts/{identificador}` | conta |
| `smartrecruiters` | `api.smartrecruiters.com/v1/companies/{identificador}/postings` | empresa (diferencia maiúscula) |
| `personio` | `{identificador}.jobs.personio.de/xml` | subdomínio |

As três nascem com `ativa: false` e `termos.veredito: pendente`, sem `revisado_em`: os termos de
uso delas ainda não foram lidos. Para ligar uma, o Filipe lê a página em `termos.link`, preenche
`revisado_em` e `veredito`, troca `ativa` para `true` e registra a leitura em
`docs/fontes-termos.md`. Nenhum código muda.

`empresas_alvo` lista cada empresa com o `ats` que já se sabe (`ats: {workable: conta}`). Só o
que está em `ats` é coletado. `candidatos` opcional dá identificadores extras para a descoberta.

## Descoberta do identificador

`.venv/bin/python -m src.coletor.descoberta` tenta, para cada empresa sem board em um ATS ligado,
os candidatos tirados do nome (colado, com hífen, primeira palavra) e de `candidatos`, até
`ats.candidatos_max` por ATS. Passa pelas mesmas regras da coleta. Só vira sugestão quem responde
200 com ao menos uma vaga. A saída vai para `ats.saida_descoberta` (em `dados/`) como
`sugestoes` e `erros`; nunca altera `config/fontes.yaml`. Para ativar, o Filipe confere a empresa
e copia o identificador para `ats` em `empresas_alvo`.

## Relatório por rodada

`.venv/bin/python -m src.coletor.rodada` imprime uma linha por fonte de ATS: ligada ou
desligada, vagas, únicas, completude média (campos de triagem preenchidos) e erros. Marca
`corte_sugerido` quando a fonte fica abaixo de `ats.relatorio.vagas_minimas` ou
`completude_minima`. A rodada não grava no banco: a gravação pede a linha da fonte em `fonte`
(migration à parte).

## Rodada diária (`make descobrir`, F4.10)

`src/triagem/rotina.py` coleta, grava e tria, sem IA com o tier desligado. A rotina `descoberta`
a chama no horário `horarios.descoberta`.

- Fontes: `rodada_diaria.fontes` de `config/fontes.yaml`. Cada uma precisa de termos coletáveis e
  de linha em `fonte`. Fonte recusada não recebe nenhuma requisição.
- Volume: `rodada_diaria.limite_por_fonte` é o teto de vagas por fonte e por rodada. Em fonte por
  empresa, boards depois do teto ficam de fora.
- Frequência: fonte com `intervalo_min_entre_consultas` (Jobicy: 60) não é consultada de novo antes
  do intervalo, mesmo que a consulta anterior tenha falhado. O horário fica em
  `dados/estado/rodada_fontes.json`.
- Falha: erro de uma fonte, na coleta ou na gravação, entra no relatório e as outras seguem. Cada
  fonte é confirmada no banco assim que grava. Em Greenhouse e Ashby, erro de rede, redirect para
  domínio fora da allowlist ou JSON ilegível derruba só o board; recusa de `robots.txt` no destino
  de um redirect encerra a fonte.
- Entre a coleta e a triagem há o passo de complemento (`completar` em `rodar`), hoje sem efeito.
  Falha nele desfaz a transação dele, entra no relatório como `complemento erro=` e a triagem segue.
- A vaga guarda a fonte e o link como vieram, para a atribuição que os termos pedem
  (`docs/fontes-termos.md`).
- Sem inventário em `dados/conteudo`, a coleta fica gravada, a triagem não roda e o comando sai com
  erro pedindo `make conteudo`.

O relatório tem uma linha por fonte e uma de resumo:

```
greenhouse novas=12 repetidas=340 descartadas=9 erros=-
remotive novas=0 repetidas=0 descartadas=0 erros=status 500
jobicy adiada pela frequencia da fonte descartadas=0
triagem: recebidas=12 triadas=3 descartadas=9 na_fila=3 pontuacao=desligada
```

Fonte que só aparece na triagem (alerta por email) ganha uma linha só com `descartadas`.

## Acrescentar uma fonte

1. entrada em `config/fontes.yaml`: `dominios`, `endpoint`, `termos` pendentes, `ativa: false`
2. classe em `src/coletor/` com `@registrar`, `slug` e `_traduzir` (herde de `ColetorAts` para
   ATS por empresa)
3. teste offline com `respx`, incluindo sem termos, redirect fora da allowlist e 429
4. ler os termos, preencher `termos` e só então `ativa: true`
5. para entrar na rodada diária: linha em `fonte` (migration) e slug em `rodada_diaria.fontes`

Gupy não tem coleta direta (ADR 0025); entra por alerta de email (F4.5).
