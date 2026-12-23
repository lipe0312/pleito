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
  alongar a espera, nunca passar do teto. Acabadas as tentativas, a fonte devolve o 429 como erro.
- fonte com `intervalo_min_entre_consultas` faz uma requisição só por rodada: não repete em 429 e
  não segue redirect, e o 3xx aparece como erro no relatório
  Fonte com `intervalo_min_entre_consultas` faz uma tentativa só, porque o termo limita a consulta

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

`src/triagem/rotina.py` coleta, grava, completa e tria, sem IA com o tier desligado. A rotina
`descoberta` a chama no horário `horarios.descoberta`.

- Flag: antes de tudo lê `sistema_ativo` (`docs/PLANO.md` 4.0). Desligada, imprime "pulada, sistema
  desligado" com o comando que liga, não faz requisição nem escrita e sai com 0.

- Fontes: `rodada_diaria.fontes` de `config/fontes.yaml`. Cada uma precisa de termos coletáveis e
  de linha em `fonte`. Fonte recusada não recebe nenhuma requisição.
- Volume: `rodada_diaria.limite_por_fonte` é o teto de vagas por fonte e por rodada. Em fonte por
  empresa, boards depois do teto ficam de fora.
- Frequência: fonte com `intervalo_min_entre_consultas` (Jobicy: 60) não é consultada de novo antes
  do intervalo, mesmo que a consulta anterior tenha falhado. O horário fica em
  `dados/estado/rodada_fontes.json`, conferido e gravado sob trava (`.trava` ao lado), para duas
  rodadas ao mesmo tempo não consultarem as duas. Estado ilegível conta como consultado agora: é
  regravado, a fonte é adiada e o relatório avisa.
- Falha: erro de uma fonte, na coleta ou na gravação, entra no relatório e as outras seguem. Cada
  fonte é confirmada no banco assim que grava. Em Greenhouse e Ashby, erro de rede, redirect para
  domínio fora da allowlist, JSON ilegível ou em formato inesperado derruba só o board; recusa de
  `robots.txt` no destino de um redirect encerra a fonte.
- Entre a coleta e a triagem roda o complemento de vaga sem descrição (seção abaixo), para o alerta
  ser triado já com a descrição. Falha nele desfaz a transação dele, entra no relatório como
  `complemento erro=` e a triagem segue.
- Falha na triagem não apaga o relatório da coleta: ele é impresso, o erro vai para a saída de erro,
  o que a triagem não confirmou é desfeito e o comando sai com 2.
- A vaga guarda a fonte e o link como vieram, para a atribuição que os termos pedem
  (`docs/fontes-termos.md`).
- Sem inventário em `dados/conteudo`, a coleta fica gravada, a triagem não roda e o comando sai com
  erro pedindo `make conteudo`.

O relatório tem uma linha por fonte, uma do complemento e uma de resumo:

```
greenhouse novas=12 repetidas=340 descartadas=9 erros=-
remotive novas=0 repetidas=0 descartadas=0 erros=status 500
jobicy adiada pela frequencia da fonte descartadas=0
complemento completadas=2 sem_par=5 ambiguas=1 ja_existentes=0 falhas=-
triagem: recebidas=12 triadas=3 descartadas=9 na_fila=3 pontuacao=desligada
```

Fonte que só aparece na triagem (alerta por email) ganha uma linha só com `descartadas`.

## Completar vaga sem descrição (F4.8)

A vaga de alerta de email chega só com título, empresa e local. `src/coletor/complemento.py`
procura a mesma vaga nos boards públicos já conhecidos e copia a descrição. Roda dentro de
`make descobrir`, antes da triagem, e sozinho por `make completar-vagas`. O site do alerta nunca é
aberto.

- entram só vagas em `descoberta`, sem motivo de descarte e sem descrição
- fontes em `complemento.fontes` (Greenhouse e Ashby), cada uma conferida pelos termos e pelo
  `robots.txt` (lido uma vez por host na rodada, com o `crawl_delay` dele); Lever e Gupy estão
  proibidas
- a empresa casa pelo nome normalizado igual ao board (ou ao `ats` de `empresas_alvo`); nome
  parecido não casa e nenhum board é adivinhado
- o título casa pelas palavras em comum, a partir de `similaridade_titulo_minima`; o local precisa
  ser compatível (alerta sem lugar só aceita vaga sem lugar ou com marca de
  `local_sem_lugar_aceita`, para empresa homônima de fora não entrar); duas candidatas separadas por menos de `folga_minima` deixam a vaga como está
- só a descrição é gravada, como texto e dado; o `hash_conteudo` continua o do alerta, para o
  mesmo alerta repetido não virar outra linha
- o link do ATS **não** substitui `vaga.url`: fica na `auditoria`
  (`completar_descricao_pelo_ats`), com a fonte e o id no ATS. Levar esse link à tela é item à
  parte
- se a vaga já existe no banco pela fonte do ATS, a do alerta não é completada: a `auditoria`
  anota uma vez (`vaga_ja_existe_no_ats`, com o id da existente), para uma vaga já descartada ou
  aplicada não voltar pela cópia
- board que responde fora do formato vira falha no resumo e os outros seguem

## Acrescentar uma fonte

1. entrada em `config/fontes.yaml`: `dominios`, `endpoint`, `termos` pendentes, `ativa: false`
2. classe em `src/coletor/` com `@registrar`, `slug` e `_traduzir` (herde de `ColetorAts` para
   ATS por empresa)
3. teste offline com `respx`, incluindo sem termos, redirect fora da allowlist e 429
4. ler os termos, preencher `termos` e só então `ativa: true`
5. para entrar na rodada diária: linha em `fonte` (migration) e slug em `rodada_diaria.fontes`

Gupy não tem coleta direta (ADR 0025); entra por alerta de email (F4.5).
