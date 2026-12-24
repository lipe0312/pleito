# Geração do currículo: slots, com e sem IA

Como `src/gerador/` transforma blocos, inventário e uma vaga em um `.tex` que o validador aceita. A IA nunca escreve o `.tex` (ADR 0007): ela devolve um JSON de slots, o código confere cada id contra os blocos, escapa todo texto livre e preenche o template travado (F2.2). Sem IA, a mesma validação e o mesmo escape rodam sobre uma seleção determinística. Os limites vivem em `config/gerador.yaml`, nada fixo no código.

Entrada única: `gerar_curriculo(familia, idioma, vaga, blocos, inventario, travado, roteador)` em `src/gerador/gerar.py`. Para o modo sem IA direto, `gerar_sem_ia`. Os dois devolvem um `ResultadoGeracao` (`tex`, `slots`, `enfase`, `modo`, `motivo`, versão e hash do prompt) e só devolvem depois de `validar_fonte` aprovar.

## Contrato dos slots

O esquema pydantic é montado em `src/gerador/esquema.py` a partir de `config/gerador.yaml`, em modo estrito: campo extra ou faltando recusa, tipo errado não é convertido, e o JSON schema enviado ao roteador declara `additionalProperties: false` em todo objeto.

| Slot | Forma | Limites (chave do yaml) |
| --- | --- | --- |
| `sobre` | `{texto, techs}` | `slots.sobre.max_chars`, `ia.techs_max`, `ia.tech_max_chars` |
| `disciplinas` | lista de texto | `slots.disciplinas.max_itens` e `max_chars` |
| `experiencias` | lista de `{bloco, bullets: [{id, texto, techs}]}` | `slots.experiencias.max_entradas`, `max_bullets`, `max_chars`, `ia.bullets_min` |
| `projetos` | lista de `{bloco, enfase, bullets: [{id, texto, techs}]}` | `slots.projetos.*`, `ia.entradas_min.projeto` (3 a 4 projetos), `ia.enfase_max` |

`slots.sobre.tipo_bloco` diz de qual bloco vem o Sobre e `slots.disciplinas.tipo_ancora` diz de qual âncora do inventário vêm as disciplinas aceitas.

`techs` são as tecnologias que levam `\tech{}` dentro do texto; `enfase` são as tecnologias que o projeto destaca nesta versão. O `\tech` é montado pelo código, nunca vem no texto da IA.

## O que descarta a resposta

Qualquer um destes vira `RespostaDescartada` e nada chega ao template:

- JSON inválido, campo extra ou faltando, tipo errado, lista ou texto acima do limite do yaml
- id de bloco inexistente ou de outro tipo, bloco repetido, id de bullet que não é do bloco, bullet repetido
- experiência omitida ou fora da ordem dos blocos (`ia.tipos_na_ordem_dos_blocos`: a IA ordena os bullets, não as experiências)
- tecnologia fora do inventário em `techs`, ou `enfase` fora das tecnologias do próprio bloco
- disciplina que não é âncora `disciplina` do inventário

O roteador já grava `invalida` em `uso_llm` quando o JSON ou o schema falham. Nova tentativa, corte de página e correção pela IA ficam no laço (seção abaixo); `gerar_curriculo` só levanta o erro.

## Caminho com IA

1. `montar_prompt` (F3.0) com o modelo versionado de `prompts/gerar_slots.md`: regras de `config/padroes_curriculo.yaml`, blocos e inventário do idioma, e a vaga entre as marcas de dado não confiável. Telefone e email nunca entram: o cabeçalho é travado no template e não passa pelo prompt.
2. `roteador.chamar(ia.tarefa, ia.tier, ...)`: tier forte, reserva de orçamento antes do envio, saída estruturada estrita, sem ferramenta. A versão gravada em `uso_llm.prompt_versao` leva a versão do modelo e os 12 primeiros caracteres do hash do texto.
3. Conferência dos ids e dos limites (`src/gerador/resposta.py`) e renderização (`escapar_latex`, `compor_texto`).
4. `exigir_fonte_valida`: se o validador recusar, levanta `CurriculoInvalido` e o `.tex` não é devolvido. Esse erro não vira `RespostaDescartada`: ele carrega a lista de violações (`erro.resultado`), que o F3.3 devolve à IA na nova tentativa. O caminho sem IA levanta o mesmo erro.

`sistema_ativo` desligado levanta `SistemaDesativado` e nada cai para o modo sem IA. Falha de rede propaga para quem decide a tentativa.

## Caminho sem IA

Roda quando o tier está desligado ou não avaliado (`ModeloIndisponivel`, motivo `modelo_indisponivel`), quando o orçamento acabou (`OrcamentoEsgotado`, motivo `sem_orcamento`) ou quando não há roteador (`sem_roteador`). Nenhum desses casos reserva nem grava `uso_llm`, e os testes provam isso com a lista de reservas vazia.

A regra (`src/gerador/selecao.py`) é determinística e usa só a família, as tecnologias do inventário que aparecem no texto da vaga e `sem_ia` do yaml:

- Sobre: a redação aprovada do bloco `sobre`, sem mudança
- cada bullet pontua `peso_familia` se a família está nas `familias` do bullet, mais `peso_tech` por tecnologia do bullet que a vaga cita
- experiências: todas, na ordem dos blocos, com os `bullets_por_tipo.experiencia` melhores bullets cada uma
- projetos: os `entradas_por_tipo.projeto` de maior pontuação, com os `bullets_por_tipo.projeto` melhores de cada; se houver menos blocos do que o pedido, usa os que existem
- empate sempre resolvido pela ordem dos blocos, então a mesma entrada gera o mesmo `.tex`
- disciplinas: as âncoras `disciplina` do inventário, as das tecnologias da vaga primeiro
- bullet sem `familias` pontua só pela vaga e continua elegível em toda família

O texto da vaga só serve para achar tecnologias do inventário e nunca entra no `.tex`.

## Segurança do `.tex`

- todo texto livre passa por `escapar_latex` e o Jinja só imprime `LatexSeguro` (F2.2)
- o único comando que a IA influencia é `\tech{}`, com nome do inventário
- a saída passa por `validar_fonte` antes de ser devolvida; quem a compila (`compilar`) recebe o `.tex` já aprovado
- a compilação roda sem shell escape e `compilar` recusa PDF acima de `compilacao.paginas_max` (F2.2); isso fica fora de `gerar_curriculo`, que só entrega a fonte aprovada

## Laço de geração (F3.3)

`executar_laco(pedido, pasta, roteador)` em `src/gerador/laco.py` repete gerar, montar, validar a fonte, compilar, validar o PDF, pontuar e decidir. `refazer(pedido, pasta, roteador, motivo)` roda o mesmo laço com o pedido do Filipe. Linha de comando: `make gerar VAGA=ID FAMILIA=F IDIOMA=pt` e `MOTIVO="mais foco em dados" make gerar VAGA=ID` (família e idioma da refação vêm da última versão). O Makefile lê `VAGA`, `FAMILIA`, `IDIOMA` e `MOTIVO` do ambiente e passa cada um como argumento entre aspas: `;`, `$(...)` ou crase no motivo chegam como texto, nunca como comando. Passe o motivo pelo ambiente (antes do `make`), não como `MOTIVO=` depois do `make`, porque o make expande `$` em variável da linha de comando.

```mermaid
stateDiagram-v2
  [*] --> gerar
  gerar --> adiado: sem orçamento ou modelo, da 2ª tentativa em diante (sem chamar)
  gerar --> descartada: JSON ou ids fora do esquema
  gerar --> fonte: slots aceitos
  fonte --> recusada: validar_fonte bloqueia (não compila)
  fonte --> compilado: aprovada
  compilado --> corte: V2 com PDF de mais de uma página
  corte --> corte: próximo passo, revalida
  corte --> regras: cabe numa página ou passos esgotados
  compilado --> regras: uma página
  regras --> decidir
  descartada --> decidir
  recusada --> decidir
  decidir --> gerar: bloqueio ou descarte, devolve código e trecho marcado
  decidir --> gerar: aprovada com nota abaixo de nota_minima (uma melhoria só)
  decidir --> aprovado: aprovada e nota suficiente, ou tentativas esgotadas com alguma aprovada
  decidir --> curriculo_invalido: tentativas esgotadas sem nenhuma aprovada
```

- **Tentativas**: no máximo `laco.tentativas_max`, contando a de melhoria. Toda chamada passa pelo roteador, que reserva o orçamento antes do envio; `OrcamentoEsgotado` ou `ModeloIndisponivel` da segunda tentativa em diante encerra o laço sem chamar e o estado é `adiado` (escrita adiada, ADR 0018), sem pendência. Na primeira tentativa de uma geração nova vale o modo sem IA do F3.1; na refação, não.
- **Retorno à IA**: só o código (`V<n>`, ou o nome da regra sem código), a descrição curta de `laco.retorno.regras` e o trecho do próprio currículo, cortado em `retorno.trecho_max_chars` e sempre entre as marcas de dado não confiável de `config/padroes_curriculo.yaml` (marcas dentro do trecho são neutralizadas). Detalhe e sugestão do validador não vão. Resposta descartada volta com o erro também marcado. Melhoria manda os critérios fracos da rubrica (descrições do yaml, confiáveis).
- **Rubrica**: `avaliar` do F3.0 sobre o Sobre e os bullets dos slots, contra as techs do inventário que a vaga cita. Entre as aprovadas, vence a de maior nota (empate: a primeira).
- **Ordem de corte** (`corte.ordem`, plano 7.6), sem IA, um passo por vez; cada passo monta o `.tex`, roda `validar_fonte` (passo recusado é desfeito e registrado com os códigos), compila e revalida tudo:
  1. `remover_quarto_projeto`: corta projetos acima de `ia.entradas_min`
  2. `encurtar_bullets`: bullet acima de `corte.bullet_longo_chars` troca pela redação aprovada mais curta do mesmo bloco que cita todas as techs dele
  3. `reduzir_espaco_vertical`: `\vspace{corte.espaco_vertical.de}` do corpo vira `para`
  4. `remover_bullet_menos_aderente`: tira o bullet de menor aderência (techs da vaga, `sem_ia.peso_tech`) da experiência menos aderente que tem mais de um bullet; experiência nunca sai
  5. `reduzir_entrelinha`: `\linespread` no mínimo do idioma de `layout.por_idioma` do validador, nunca abaixo
  6. `reduzir_margem_vertical`: `top` e `bottom` em `corte.margem_vertical_cm`, subindo para `margem_min_mm` do validador se o yaml pedir menos

  Resultado de cada passo: `sem_efeito`, `recusado`, `ainda_estoura` ou `resolveu`. Hoje os passos 5 e 6 saem `recusado` por V17: a allowlist de `latex.preambulo` em `config/validador.yaml` não tem `\linespread` nem `top`/`bottom` do `geometry`, embora V6 e V18 já os aceitem. Liberar é decisão à parte; o laço já respeita os mínimos (testado com a allowlist ampliada).
- **Refação**: o motivo passa por `texto_limpo` (até `laco.motivo_max_chars`), é registrado em `historico.json` antes de qualquer chamada e entra no prompt como pedido confiável. Sem versão anterior, motivo vazio ou `laco.refacoes_max` atingido: `RefacaoRecusada`, nenhuma chamada.
- **Esgotado**: estado `curriculo_invalido`, pendência `laco.categoria_pendencia` na tabela `pendencia` (sem schema novo) com os códigos da melhor tentativa (menos bloqueios) e o link `vagas/ID/tentativas/N`.

- **Versão no banco**: a tentativa escolhida vira versão pelo serviço da seção seguinte. `make gerar` sempre registra; `executar_laco` sem `banco` só grava os arquivos, para currículo que não é de uma vaga (família). Se o banco falhar, a tentativa e o custo dela ficam em `tentativas/N`, mas nada é publicado na raiz da pasta.

### O que cada arquivo guarda (`dados/vagas/ID/`)

| Arquivo | Conteúdo |
| --- | --- |
| `tentativas/N/slots.json` | slots finais da tentativa, já com o corte aplicado |
| `tentativas/N/cv.tex`, `cv.pdf`, `cv.log` | fonte e PDF da tentativa (sem PDF quando `validar_fonte` recusou) |
| `tentativas/N/validacao.json` | cada violação: código, regra, nível, detalhe, trecho, sugestão |
| `tentativas/N/meta.json` | origem (`inicial`, `violacoes`, `descarte`, `melhoria`, `refacao`), modo, modelo, tier, versão e hash do prompt, custo e tokens, motivo da refação, passos de corte, resumo das regras, nota e critérios fracos |
| `cv.tex`, `cv.pdf`, `validacao.json` | cópia da tentativa escolhida |
| `diff.json` | slots que mudaram contra a versão anterior e os passos de corte |
| `historico.json` | versões publicadas (número e id do banco, tentativa, família, idioma, motivo, hash do PDF) e refações pedidas |

`N` continua a contagem entre execuções: refação nunca apaga tentativa anterior. Reaproveitar o PDF da família quando a diferença é pequena (plano 4.4.2) ainda não existe.

### Pedidos de nova versão feitos no painel

O painel não cria versão (ADR 0016): o botão "Pedir nova versão" só grava o pedido em `auditoria`
(`pedir_refacao`). `make refazer-pedidos` lê os pedidos sem resposta e chama `refazer` com o papel
app. Cada um termina como `refacao_atendida` ou `refacao_recusada`, com o motivo, e não roda de novo.
Ele não faz parte da rotina diária: rodar é decisão sua, porque gasta modelo.

| Situação | O pedido |
| --- | --- |
| versão nova gerada e validada | atendido |
| vaga descartada, decidida ou inexistente; já há versão mais nova; limite de `laco.refacoes_max` | recusado, sem chamar o modelo |
| nenhuma tentativa passou, ou a geração saiu igual à atual | recusado |
| modelo desligado, sem orçamento, `sistema_ativo` desligada ou conteúdo ausente | continua na fila, com aviso |
| erro inesperado | continua na fila; o comando sai com código 1. A tentativa já conta no limite |

## Serviço de versão (F5.5)

`src/gerador/servico.py` é o único caminho que cria versão: laço, tela (F5.2), chat (F5.3) e agente (F5.7) passam por ele, e um teste de arquitetura falha se outro arquivo chamar `registrar_versao` ou tiver um `INSERT` em `versao_curriculo`. Quem monta, valida, corta e compila é `src/gerador/avaliador.py`, o mesmo para todos.

```python
propor_versao(pedido, pasta, banco, slots, autor) -> VersaoCriada | PropostaRecusada
```

| Peça | O que é |
| --- | --- |
| `pedido` | `PedidoDeGeracao`: vaga, família, idioma, blocos, inventário e travado, carregados pelo servidor |
| `pasta` | `dados/vagas/ID`; pasta de outra vaga levanta `ValueError` |
| `banco` | `BancoDaVaga(vaga_id, abrir)`; `abrir` devolve uma conexão nova com o papel de quem chama, por exemplo `lambda: conectar("agente")` |
| `slots` | o JSON do autor, **não confiável**, no contrato do início deste documento |
| `autor` | `Autor(origem, modelo, prompt_versao, agente)`; quem preenche é o servidor, nunca o JSON do autor |
| `VersaoCriada` | `id`, `numero`, `tentativa` e `repetida` |
| `PropostaRecusada` | `codigos`, `detalhe` e `violacoes` |

O laço usa a mesma publicação por `publicar_avaliacao`, que recusa (`VersaoNaoValidada`) o que o validador não aprovou.

Ordem da conferência; as três primeiras não abrem o banco nem compilam:

1. família e idioma da config; schema estrito; comando LaTeX no texto (`proposta.marcas_de_latex`); ids de bloco e bullet; tecnologia no inventário
2. escape e montagem do `.tex`
3. `validar_fonte`
4. repetição: proposta igual à última versão da vaga devolve essa versão com `repetida=True`, sem compilar
5. compilação, corte de página e `validar_curriculo`, em pasta temporária ao lado de `dados/vagas/ID`
6. publicação com a trava da vaga

Códigos de recusa: os do validador (`V1` a `V25`, ou o nome da regra sem código), `V10` para tecnologia fora do inventário, `V17` para comando LaTeX, `slots_invalidos`, `familia_desconhecida` e `idioma_nao_suportado`. `detalhe` é cortado em `laco.retorno.trecho_max_chars`. `detalhe` e `violacoes` podem repetir texto do autor: escape na tela e marque como não confiável antes de mandar a um modelo. No laço, LaTeX no texto da IA continua só escapado, como antes.

- **Repetição**: a identidade é o hash de família, idioma e `.tex` montado, guardado em `validacao.proposta_sha256`. A comparação é só com a última versão: voltar a uma proposta mais antiga cria versão nova, porque só a última pode ser aprovada. Se o PDF da última sumiu ou mudou, a proposta é gerada de novo.
- **Trava**: `pg_advisory_lock` por vaga, em conexão própria, só durante a publicação. Vale entre processos e o Postgres solta se o processo cair. Os números saem em sequência.
- **Tudo ou nada**: `registrar_versao`, os arquivos e só então o commit. Falha antes do commit desfaz a transação, devolve os arquivos da raiz ao que eram e apaga a tentativa da proposta. Recusa não deixa arquivo. Erro do banco sobe como exceção, por exemplo versão de agente em vaga fechada (`CheckViolation`). Limite conhecido: processo morto entre gravar os arquivos e o commit deixa os arquivos à frente do banco. A próxima publicação regrava os arquivos da raiz, mas a linha sem versão no banco continua em `historico.json`.
- **Caminho no banco**: `vagas/ID/tentativas/N/cv.pdf`, que não muda depois; o `cv.pdf` da raiz é a cópia da última versão.
- **Estado da vaga**: o serviço não muda `vaga.estado`. O banco leva a vaga `triada`, `pontuada` ou `variante_gerada` a `aguardando_aprovacao` quando nasce uma versão (`db/migrations/0009_decisao_por_vaga.sql`), igual para gerador e agente.
- **Validação declarada**: o banco só aprova versão com `validacao.aprovado` verdadeiro e sem bloqueios, mas quem grava a linha declara esse valor. Requisito do F5.3 (chat) e do F5.7 (agente): `validacao` só pode vir do validador do pleito, por este serviço, nunca do texto do autor.

- **Falha no próprio commit**: o Postgres pode ter aplicado antes do erro, e aí a versão existe e é a aprovável. Por isso `tentativas/N` fica, para o PDF dela nunca faltar; se o commit não valeu, sobra uma pasta órfã, inofensiva. Os arquivos da raiz e `historico.json` voltam à última versão confirmada, e o erro sobe. Repetir a mesma proposta, ou `make gerar`, resolve: se a versão está no banco, ela volta com `repetida=True` e a raiz é publicada a partir da tentativa dela; se não está, é criada. Até lá, quem precisa do PDF aprovável lê `caminho_pdf` do banco, não o `cv.pdf` da raiz.
- **Refações ao mesmo tempo**: `refazer` lê e grava `refacoes` com a mesma trava, então duas não passam de `laco.refacoes_max` nem perdem a entrada uma da outra. A trava fica solta durante a chamada ao modelo.

### Proposta do agente (F5.7)

A ferramenta `propor_curriculo` do servidor MCP chama `propor_versao` com a conexão do componente
`agente`. Vaga, blocos, inventário e cabeçalho são carregados pelo servidor; do agente vêm só família,
idioma e slots. O `abrir` do `BancoDaVaga` pega a trava da vaga e só então confere
`sistema_ativo` e o estado dela, a cada conexão; por isso a conferência se repete depois da compilação e
da espera pela trava, antes da transação que grava. Contato ou link em slot é recusado antes de chamar o
serviço (`src/mcp_pleito/contato.py`). A resposta traz o diff contra
`slots_sem_ia` da família, sem o texto da vaga. Limites, respostas e o que a conferência não pega estão
em `docs/agentes-mcp.md`.

## Onde ver (F3.4)

`/curriculos` no painel lista as famílias (`dados/familias/<nome>/`) e as versões por vaga
(`dados/vagas/ID/`) com o selo "Sem bloqueio", o número de tentativas e o custo somado dos `meta.json`.
O detalhe mostra o `cv.pdf`, o `validacao.json` e o diff contra a família de mesma família e idioma
(ou contra a versão anterior, pelo `diff.json`). A pasta de famílias vem de
`config/painel.yaml` (`curriculos.pasta_familias`); quem a preenche é o F3.2.

## Como conferir

```bash
.venv/bin/python -m pytest tests/test_gerador_esquema.py tests/test_gerador_sem_ia.py tests/test_gerador_ia.py tests/test_gerador_laco.py tests/test_gerador_laco_cli.py tests/test_gerador_servico.py -q
.venv/bin/python -m pytest -m latex tests/test_gerador_geracao_latex.py tests/test_gerador_laco_latex.py -q
```

Os testes usam um cliente falso no transporte do roteador e blocos fictícios; nenhuma chamada real.
