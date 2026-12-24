# Plano direcionado do pleito

Escrito em 2026-09-28, depois do spike, das decisões das ADRs 0011 a 0017 e da revisão da Fase 0.
Não substitui o `docs/PLANO.md`: é o caminho até o produto final, já com as decisões aplicadas.
Cada fase diz o objetivo, o que o Filipe passa a ver, o que criar e quando está pronta.
Quem implementar analisa a viabilidade de cada ponto e propõe ajuste antes de discordar em código.

## Andamento

Legenda: [x] concluído e verificado, [ ] pendente.

- [x] Spike de viabilidade, veredito GO com ressalva (`docs/viabilidade.md`)
- [x] Fase 0, fundação: banco com papéis e RLS, auditoria, flag, roteador LLM com orçamento,
  painel vazio (commits 4588e24, de48423, 3af8c71, e7eaa7f)
- [x] Etapa 0.5, ajustes da revisão (commits bbbfb7b, b75f05b, a4d6496, 4efa4f6)
- [x] F0.1, guarda de commit em `src/repositorio_guarda/`: o pre-commit recusa `dados/`,
  `segredos/`, `.env`, perfil de navegador, symlink e submódulo staged em qualquer nível, e
  padrão de segredo no diff staged; o commit-msg recusa linha de atribuição; regras em
  `config/repositorio.yaml`
- [x] F0.3, alertas e correções automáticas do Dependabot ligados no GitHub (orquestrador roda
  os PUT) e `.github/dependabot.yml` com pip semanal e limite de PRs abertos; teste em
  `tests/test_dependabot_config.py`; pypdf, certifi e setuptools seguem como item novo
- [x] F0.4, branch `main` protegida no GitHub com `docs/protecao-main.json` (orquestrador roda o
  PUT e a conferência descritas em `docs/seguranca.md`); teste em `tests/test_protecao_main.py`
- [x] F0.2, `make auditoria` roda o pip-audit (dependência dev) sobre as dependências instaladas; fica fora de `make testes` e do pre-commit; quando rodar em `docs/seguranca.md`
- [x] Rótulos `Candidaturas/*` criados na conta do Gmail
- [x] ADRs 0001 a 0022 versionadas
- [x] Pré-requisitos da Fase 1 no Google Cloud e no `.env` (seção abaixo); falta só a autorização
  interativa e o push no iPhone
- [x] F4.1, coletor em `src/coletor/` gravando vagas no Postgres sem duplicar (migration
  `0003_vagas.sql` e policies `0004_coletor.sql` e `0005_coletor_sequencia_minima.sql`);
  Gupy fora da coleta
- [x] F4.4, termos de uso das fontes lidos e registrados em `docs/fontes-termos.md` e em `termos`
  de `config/fontes.yaml`; o coletor recusa fonte sem `revisado_em` ou com `proibe`;
  `weworkremotely`, `jobspresso`, `hackernews`, `solides`, `lever`, `arbeitnow` e `workingnomads` saíram da coleta (`ativa: false`)
- [x] F4.6, coletores de Workable, SmartRecruiters e Personio em `src/coletor/` com backoff de 429
  de `config/fontes.yaml`, `empresas_alvo`, descoberta por tentativa gravada como sugestão e
  relatório por fonte (`docs/coleta.md`); as três fontes seguem `ativa: false` até os termos serem
  lidos
- [x] F4.8, `make completar-vagas` (`src/coletor/complemento.py`): vaga de alerta sem descrição
  recebe a do board público da empresa no Greenhouse ou no Ashby; o link do ATS fica na
  `auditoria`; sem migration; roda dentro do `make descobrir`, antes da triagem (`docs/coleta.md`)
- [x] F4.2, funil de triagem em `src/triagem/` (duplicata, filtros, pré-nota sem IA, pontuação final
  só para as `vagas_pre_pontuadas_max` melhores acima de `pre_nota_minima_para_forte`, com cache por
  hash); sem migration, o motivo do descarte e a nota ficam em `vaga.motivo_descarte` e `vaga.nota`;
  prompt em `prompts/pontuar_vaga.md` para a F2.4 citar; ordem e limites em `docs/triagem.md`
- [x] F4.10, `make descobrir` (`src/triagem/rotina.py`) coleta as fontes de `rodada_diaria.fontes`,
  grava sem duplicar, completa a vaga de alerta e roda o funil; com `sistema_ativo` desligado a
  rodada é pulada inteira e com o tier desligado não chama o roteador; rotina `descoberta` no
  agendamento; sem migration; relatório e regras em `docs/coleta.md`; para rodar sozinha faltam o
  M3 e ligar `sistema_ativo`
- [x] F4.3, `make coletar-alertas` (`src/coletor/alertas_*.py`, `config/alertas.yaml`): gatilho de 7
  regras em ordem fixa separa alerta de vaga do resto dos emails do LinkedIn; só `alerta_vaga` gera
  vaga (uma por cartão completo, URL canônica sem rastreio), mensagem de recrutador vira
  `mensagem_recrutador`, ambíguo nunca vira vaga; cada email lido grava tipo, regra e cartões em
  `dados/estado/alertas_lidos.jsonl`; cursor próprio, rotina em `config/limites.yaml`, sem
  rótulo nem arquivamento e sem acesso ao site; sem migration; tabela do gatilho em
  `docs/alertas-email.md`; contagem no resumo diário fica para o item do resumo
- [x] F4.5, alertas da Gupy e da Solides pelo mesmo gatilho do F4.3 (`config/alertas.yaml`,
  extrator por formato em `src/coletor/alertas/`): confirmação, teste, convite e marketing da
  plataforma nunca viram vaga, remetente de domínio não exato é `suspeito`, cartão incompleto vira
  `alerta_vazio`; sem migration, sem acesso ao site; InHire, Indeed, Glassdoor, Catho, Vagas.com e
  InfoJobs esperam amostra real; calibração com email real depende do M1; doc em
  `docs/alertas-email.md`
- [x] F4.7, fechado sem código: a Gupy segue `proibe (ambíguo)` no F4.4 e a ADR 0011 veda copiar
  as vagas; o funil BR fica com os alertas de email (F4.5) e o ATS público (F4.8); reabre só com
  veredito `permite` ou `permite_com_condicao` (ADR 0025)
- [x] F1.1, cliente Gmail com OAuth próprio (loopback + PKCE), escopo `gmail.modify` e
  refresh token no Keychain (ADR 0020); falta o Filipe rodar `make gmail-autorizar` uma vez
- [x] F1.2, classificador de email por regra e verificador de remetente por domínio exato em
  `src/email/` (sem Gmail e sem banco)
- [x] F1.3, eventos de email gravados uma vez por mensagem em `evento_email`, com auditoria de
  cada escrita; a vaga muda de estado sozinha so com remetente autenticado, confianca no limiar
  e transicao permitida em `config/eventos_email.yaml`; o resto vai para a fila `classificar`
  ou `suspeito` (migration `0004_evento_email_fila.sql`, policies `0006_evento_email.sql`)
- [x] F1.4, organizador em `src/email/organizador.py`: rótulos resolvidos pelo nome de
  `config/rotulos.yaml`, leitura incremental por `historyId` com cursor em `dados/estado/`,
  intervalo de `email_intervalo_min`, golpe em `Candidaturas/Suspeitos`, email pessoal e alerta
  do LinkedIn intocados; só rotula e arquiva (`make gmail-organizar`); agendamento fica no F1.7
- [x] F1.5, resumo diário em `src/email/resumo.py`, único módulo com envio: destino só de
  `PLEITO_EMAIL_DESTINO`, mensagem conferida antes de sair (um To, sem cópia), rótulo
  `Candidaturas/Prontas`, dry-run por padrão (`make resumo`, `--enviar` explícito) e textos em
  `config/resumo.yaml` (ADR 0024); contagem real de vagas fica para a fase 4
- [x] F1.6, telas Hoje e Candidaturas no painel (`/hoje`, `/candidaturas`): emails e pendências do
  dia, vagas por etapa com o último email; leitura só `SELECT` pelo papel do painel
  (`src/painel/repositorio.py`); `make painel-ficticio` sobe o painel com fixture fictícia, sem
  banco (padrões em `docs/painel-design.md`)
- [x] F4.9, vagas boas do dia na tela Hoje (nota, motivo, fonte, link original e alertas) com os
  descartes agregados por motivo, e resumo diário com a contagem real, as 3 primeiras e os emails de
  plataforma por tipo; vaga sem IA sai marcada como pré-nota (`docs/painel-design.md`)
- [x] F1.7, agendamento por launchd em `src/agendamento/`: `make agendamento-plist` gera o plist
  de `config/limites.yaml` (várias janelas de horário mais o intervalo do Gmail) em
  `dados/agendamento/`, sem instalar; o executor aplica `retry_ao_acordar` e registra cada
  execução, recuperação ou perda em `dados/agendamento/execucoes.json`; instalação e `pmset` são
  manuais (`docs/agendamento.md`, M3)
- [x] FM.1, monitor das janelas em `src/agendamento/monitor.py` (`make monitor`): lê o registro de
  execução e avisa, uma vez por janela, quando o resumo não saiu ou o registro está ruim; dry-run
  por padrão, textos em `config/monitor.yaml`
- [x] F2.1, currículo base decomposto em blocos e inventário por `make conteudo`, lendo o guia
  de `PLEITO_GUIA` e gravando em `dados/conteudo/` (fora do git, ADR 0021); template (F2.2)
  pendente
- [x] F2.2, `templates/cv_pt.tex.j2` e `cv_en.tex.j2` com preâmbulo e cabeçalho travados (contato e
  formação vêm de `dados/conteudo/cabecalho.yaml`), slots declarados em `config/gerador.yaml`,
  Jinja2 em sandbox que escapa toda saída contra LaTeX (PLANO 10.4), `\tech{}` só do inventário
  e compilação sem shell escape em uma página (marcador `latex`, fora do `make testes`)
- [x] F2.3, `src/validador/` sem IA (`validar_curriculo`, `exigir_valido`), regras em
  `config/validador.yaml`: PDF com mais de uma página, `\tech{}` ou menção a tecnologia fora do
  inventário (sem distinguir caixa), travessão (`—`, `---` e afins; `--` de faixa continua),
  caractere invisível e LaTeX fora da allowlist (comando, símbolo, ambiente, pacote, classe,
  endereço de `\href`, `^^`, também com espaço, quebra ou comentário no meio); o conjunto de
  avaliação (F2.4) e a ligação ao gerador (F3.1) ficam para os itens seguintes
- [x] F2.5, conteúdo e estrutura do currículo contra os blocos em `src/validador/` (V6 a V9 e V11 a
  V21, cada violação com código, trecho e sugestão curta para o laço do F3.3): preâmbulo igual ao
  do template, cabeçalho e experiências iguais aos blocos, de 3 a 4 projetos, número, empresa da vaga e
  trecho copiado do anúncio recusados, seção nova ou de Skills, negrito fora de `\tech{}`, escape,
  idioma, pontuação e senioridade inflada; limites em `config/validador.yaml` e
  `config/padroes_curriculo.yaml`, uma linha por regra em `docs/validador.md`; layout (V1, V3, V4,
  V5, V18) fica para o F2.6 e o laço de retry para o F3.3
- [x] F2.6, layout do PDF compilado em `src/validador/layout*.py`, ligado a `validar_curriculo`:
  V1 erro do `pdflatex` com as linhas do log, V3 `Overfull` e `Underfull hbox` acima do limite,
  V4 título e data na mesma linha e V5 caixas de texto sem sobreposição (posição do texto lida
  com o pypdf, sem dependência nova), V18 fonte, `linespread` e margem acima do mínimo por
  idioma; limites em `config/validador.yaml` (chave `layout`); a ordem de corte automática fica
  para o F3.3
- [x] F2.7, `make conteudo-sincronizar` lê os repositórios públicos do usuário de
  `config/conteudo.yaml` pela API do GitHub e as páginas do portfólio (lista vazia até o Filipe
  preencher a URL), extrai tecnologias por dicionário e grava `dados/conteudo/sugestoes.yaml`
  sem tocar blocos nem inventário; `make conteudo-aprovar` grava o bloco ou a âncora com quem e
  quando (`docs/inventario-projetos.md`); entrada semanal em `config/limites.yaml`, sem instalar o
  plist; tela de aprovação fica no F3.4
- [x] F2.4, `make avaliar TIER=<tier>` (`src/avaliacao/`, `config/avaliacao.yaml`) roda os casos de
  prompt do tier sobre as armadilhas fictícias de `tests/fixtures/avaliacao/` (injeção, tecnologia
  fora do inventário, sênior disfarçada de júnior, email falso de entrevista) e as vagas de
  `dados/avaliacao/vagas/` quando existem; offline com cliente falso por padrão, chamada real só com
  `ARGS=--real` e orçamento do roteador; relatório em `dados/avaliacao/relatorios/` com data, versão
  do conjunto e do prompt, modelo, taxa por regra, falhas por armadilha, custo e veredito; teste
  barra `habilitado: true` sem avaliação aprovada; ligar o tier é o M8 (`docs/avaliacao.md`)
- [x] F2.8, validador com três níveis por regra (`bloqueia`, `indicio`, `ok`) em
  `config/validador.yaml` (chave `niveis`): `exigir_valido` só recusa por `bloqueia`, indício sai no
  resultado com código, nível, trecho, regra e a evidência que faltou ou salvou; regras de
  segurança (LaTeX, página, alfabeto, caractere invisível, cabeçalho, empresa da vaga, compilação,
  escape) travadas em `bloqueia` no código e por teste; dicionário amplo de tecnologias em
  `config/tecnologias_conhecidas.yaml`; `make validador-dados` gera `dados/conteudo/tecnologias.yaml`
  (inventário e âncoras do F2.7, com a fonte) e `dados/conteudo/vocabulario.yaml` (pt e en, dos
  blocos), nunca versionados; termo do vocabulário não vira cópia, tecnologia nova nem senioridade
  inflada; `make validador-calibrar` mede falso positivo e falso negativo por regra sobre o
  conjunto do F2.4 contra as metas de `calibracao` (detalhes em `docs/validador.md`)
- [x] F2.9, autoelogio (adjetivo sobre si, vontade de aprender, paixão) bloqueia em qualquer texto
  do currículo, pt e en (V23, lista em `autoelogio` de `config/padroes_curriculo.yaml`); frase do
  Sobre sem âncora nos blocos (V24) e experiências e projetos abaixo de `proporcao_feito_minima`
  (V25) saem como indício; `prompts/gerar_slots.md` na versão 2 (`docs/curriculo-padroes.md`)
- [x] F3.0, padrões escritos do currículo em `config/padroes_curriculo.yaml` (validado por pydantic,
  `src/padroes/`) e `docs/curriculo-padroes.md`; `prompts/gerar_slots.md` versionado, montado a
  partir do yaml (versão e hash graváveis por tentativa, vaga só dentro da marcação de dado não
  confiável) e rubrica de qualidade com pesos que somam 1 (`avaliar`); pontuação dos bullets (Q5)
  mantém a do currículo base; aplicar a rubrica no laço fica para o F3.3
- [x] F3.1, `src/gerador/gerar.py`: `gerar_curriculo` pede ao roteador (tarefa `escrita_slots`, tier
  forte, orçamento reservado, sem ferramenta) um JSON de slots validado por schema estrito montado de
  `config/gerador.yaml` (`esquema.py`), confere ids de bloco e de bullet, ordem das experiências,
  techs e ênfase contra os blocos e o inventário (`resposta.py`) e descarta a resposta inteira se
  algo falhar (`RespostaDescartada`); com o tier desligado, sem orçamento ou sem roteador cai no
  modo sem IA (`selecao.py`, família mais techs da vaga, determinístico, `uso_llm` fica vazio); em
  ambos o `.tex` só é devolvido depois de `validar_fonte`; contrato em `docs/geracao.md`; tentativas,
  corte de página e retry ficam no F3.3 e a versão por vaga no F5.1
- [x] F3.3, `src/gerador/laco.py` (`make gerar`): laço gerar, montar, validar fonte, compilar,
  validar PDF, pontuar e decidir até `laco.tentativas_max`, com orçamento reservado pelo roteador a
  cada chamada e parada limpa quando acaba (`adiado`); PDF acima de uma página passa pela ordem de
  corte do plano 7.6 sem IA (`src/gerador/corte.py`), um passo por vez, revalidando e sem passar dos
  mínimos do validador; violação volta à IA só com código e trecho entre as marcas de dado não
  confiável; rubrica abaixo de `nota_minima` pede uma melhoria; refação com motivo até
  `refacoes_max`; esgotado vira pendência `curriculo_invalido`; cada tentativa em
  `dados/vagas/ID/tentativas/N/` com `meta.json` (modelo, prompt, custo, regras); passos 5 e 6 do
  corte ainda recusados por V17 (allowlist do preâmbulo) e reaproveitar o PDF da família fica para
  depois
- [x] F3.4, `/curriculos` e `/projetos` no painel (`src/painel/curriculos.py`, `conteudo.py`,
  `telas_curriculos.py`, `telas_projetos.py`): famílias e versões por vaga com selo "Sem bloqueio" só
  quando há PDF e nenhuma regra bloqueia na última validação, tentativas e custo do F3.3; detalhe
  com PDF embutido em `iframe` same-origin (CSP só ganha `frame-src 'self'`, e só a rota
  `/pdf/...` aceita ser embutida, ADR 0026), violações e diff contra a família ou a versão
  anterior; projetos dos blocos com techs ancoradas, famílias e versões que os usam e origem;
  sugestões do F2.7 com aprovar e rejeitar por POST com CSRF (aprovar grava quem e quando,
  rejeitar exige motivo); `make painel-ficticio` com currículos e projetos fictícios e PDF gerado
  em memória; diff e aprovação por vaga ficam no F5.2
- [x] F1.8, painel recusa Host fora de `config/painel.yaml` (DNS rebinding), põe CSP estrita e
  cabeçalhos de segurança em toda resposta, exige token CSRF por header em toda ação que escreve,
  recusa websocket e escapa texto externo (ADR 0023)
- [x] F8.1, tela `/entrevistas` e `src/calendar/`: evento na agenda própria com um clique, só para
  entrevista autenticada, fora de fila e com data extraída por regra (`src/email/entrevista.py`); token
  próprio `calendar.events`, trava no cliente HTTP, sem convidado; simulação até o M12 (`docs/fluxos.md`, U2)
- [x] F1.9, `make gmail-organizar` grava um `evento_email` por mensagem relevante antes de
  rotular e arquivar (`src/email/registro.py`, `vinculo.py`): transação única por rodada, cursor só
  avança depois do commit, banco fora do ar falha a rodada sem perder mensagem e a seguinte
  reprocessa sem duplicar (idempotente por `id_mensagem`); vínculo com a vaga por domínio exato
  da empresa ou por plataforma mais nome da empresa citado, regras em `config/eventos_email.yaml`
  (`vinculo`); sem vínculo único o evento fica sem vaga na fila `classificar`
- [x] Backlog inteiro em issues (#13 a #37 e #50) e manuais do Filipe como issues `manual`
  (#38 a #49); fluxo de desenvolvimento, segurança e fluxos de uso e de requisição em
  `docs/fluxo-de-desenvolvimento.md`, `docs/seguranca.md` e `docs/fluxos.md` (ADR 0022). Itens
  novos da revisão: F0.1, F0.2, F1.8, F1.9 e FM.2
- [x] F5.1, `versao_curriculo` por vaga no banco (migration `0005_versao_curriculo.sql`, policies
  `0008_versao_curriculo.sql`, módulo `src/db/versao_curriculo.py`): número sequencial por vaga, hash
  do PDF, versão do prompt, modelo, resultado das regras e origem (`gerada`, `refeita`, `chat`);
  versão imutável (só `nivel` e `protegida` mudam); nova versão invalida a aprovação ainda não
  consumida e devolve a vaga `aprovada` para `aguardando_aprovacao`; aprovação só nasce para a última
  versão e com o hash dela; transições de estado da vaga (plano 4.11) validadas no banco pela tabela
  `transicao_estado_vaga`, com `aprovada` exigindo aprovação não consumida da última versão e
  `aplicada_*` exigindo candidatura; candidatura só da última versão; gravar versão, candidatura e
  mudar estado se serializam por vaga (lock de linha); papel `pleito_chat` escreve versão com
  origem `chat` (só em vaga aguardando ou aprovada, auditoria por trigger) e nunca aprovação;
  `historico_versao_curriculo` marca a aprovada e a enviada; ligar o laço do F3.3 e as telas ficam
  para o F5.2 e o chat
- [x] F5.4, papel do agente pessoal no banco (migrations `0006_origem_agente.sql` e
  `0007_agente_e_familias.sql`, policies `0009_papel_agente.sql`): papel `pleito_agente` próprio, que
  só insere versão de origem `agente`, rodada, entrega e pedido, com auditoria por trigger; a mesma
  vaga e versão não é entregue duas vezes; pedido só para vaga entregue na rodada e só o painel
  confirma, sem mudar estado de vaga; versão do agente recusada em vaga já aprovada; famílias do
  banco iguais às de `config/padroes_curriculo.yaml`; servidor MCP no F5.6 e tela no F5.9
- [x] F5.2, aprovação por vaga no painel (`/aprovacoes`, `src/painel/decisoes.py`): PDF, diff contra
  a família e a versão anterior, aprovar preso à versão e ao hash vistos, rejeitar e refazer com
  motivo, adiar; o banco muda o estado por trigger (migration `0009_decisao_por_vaga.sql`, policy
  `0011_decisao_por_vaga.sql`, que também trazem o SQL do F6.3 e a pendência do limite do agente);
  pedidos de nova versão atendidos por `make refazer-pedidos`. Requisito aberto para F5.3:
  `validacao` de versão do chat só pode vir do validador do pleito, porque quem grava a linha declara
  o valor; no F5.7 ela já vem só de `src/gerador/servico.py`
- [x] FM.2, `make backup` grava o dump do banco em `dados/backup/`, cifrado com openssl e chave no
  Keychain (`make backup-chave`), com HMAC conferido antes de decifrar; `make backup-restaurar`
  prova a volta num banco descartável; retenção em `config/limites.yaml`; rotina diária depois do
  resumo (`docs/banco.md`)
- [x] F5.5, `src/gerador/servico.py`: único caminho que cria versão, usado pelo laço e pronto para tela,
  chat e agente; confere slots por schema, blocos, inventário e LaTeX antes de compilar, monta, valida
  e corta pelo `src/gerador/avaliador.py`, publica arquivos e `versao_curriculo` juntos com trava por
  vaga no Postgres; proposta repetida devolve a versão que existe; `make gerar` registra a versão;
  o estado da vaga fica com o banco (F5.2)
- [x] F5.6, servidor MCP local só de leitura (`src/mcp_pleito/`, `make mcp`, `make mcp-ficticio`, limites
  em `config/agente.yaml`): `listar_vagas`, `ler_vaga`, `ler_blocos`, `ler_padroes` e `ler_curriculo`
  por stdio, com varredura de contato em toda resposta e a view `motivo_da_nota` (migration
  `0008_motivo_da_nota.sql`, policy `0010_motivo_da_nota.sql`); escrita fica no F5.7 a F5.9
- [x] F5.7, `propor_curriculo` no servidor MCP: o agente manda os slots, o serviço do F5.5 confere,
  compila e grava versão de origem `agente`, ou devolve código, trecho e o que falta; só vaga visível e
  não aprovada, só com `sistema_ativo` ligado, com limite por vaga e por rodada em `config/agente.yaml`;
  estourar o limite da vaga abre uma pendência só (`abrir_pendencia_do_agente`, migration `0009`)
- [ ] Agentes pessoais por MCP (ADR 0027 e 0028, `docs/agentes-mcp.md`): F2.9 e F4.10 primeiro, depois
  F5.8 e F5.9 com o Claude local, F5.10 para o Muse e F5.11 para o ChatGPT
- [ ] Fase 1 a Fase 9 e monitor de disponibilidade

## Contexto a ler antes de implementar

Ordem de leitura. Quem começa uma fase relê o que ela toca; nada aqui é opcional.

**Regras e estado**
- [x] `CLAUDE.md`: constraints de código, commit e fluxo
- [x] `docs/onboarding-novo-agente.md` e `docs/estado.md`: o que o spike provou e os 17 defeitos achados
- [x] `docs/plano-direcionado.md`: este arquivo
- [x] `docs/fluxo-de-desenvolvimento.md`, `docs/seguranca.md` e `docs/fluxos.md`: como o trabalho
  anda, o que proteger e o que cada pedaço chama
- [x] `config/backlog.yaml`: itens, dependências, zonas e manuais

**Plano-mãe**, `docs/PLANO.md`, por fase:
- todas: seção 3 (arquitetura e roteador), 10 (segurança), 12 (custo), 13 (dados), 14 (roteiro),
  16 e 18.7 (questões em aberto)
- Fase 1: 4.8 (acompanhamento por email), 8.5 (validação de eventos de email), 10.6 (Gmail),
  18.6 (organização do Gmail)
- Fase 2 e 3: 7 (currículo, blocos, famílias, uma página), 8.1 a 8.4, 8.6 (conjunto de avaliação)
- Fase 4: 4.1 a 4.3, 6 (filtros e pontuação), 11 (fontes)
- Fase 5: 5 (painel), 7.6 a 7.8 (uma página, retenção, chat)
- Fase 6: 4.6, 4.7, 9 (banco de respostas), 10.7 (navegador), 18.3 e 18.4 (diversidade e confirmação)
- Fase 7: 7.9 e 18.5 (campeões)

**Decisões**, `docs/adr/`:
- [x] 0001 a 0011: nome, spike, dry-run, banco, painel, LLM por tier, slots, segredos, função antes
  de senioridade, fontes, Gupy manual
- [x] 0012 a 0014: OpenAI por API e orçamento, resumo por email, celular descartado
- [x] 0015 a 0019: triagem em config, permissões do banco, registro e orçamento do roteador,
  fallback de saldo, cache de prompt desligado

**Configuração**, `config/`:
- [x] `limites.yaml` (horários, orçamento, limites), `modelos.yaml` (tiers, preços, habilitação),
  `triagem.yaml`, `filtros.yaml`, `fontes.yaml`, `painel.yaml`
- [x] `emails.yaml`, `rotulos.yaml` (Fase 1, item F1.2)
- [x] `conteudo.yaml` (Fase 2, item F2.1)

**Código e banco**
- [x] `src/config.py`, `src/llm/roteador.py`, `src/llm/orcamento.py`, `src/db/`, `src/painel/`
- [x] `db/migrations/0000` a `0002`, `db/policies/0001` a `0003`, `docs/banco.md`
- [x] `viabilidade/ingest/email_alertas.py`: origem do verificador de remetente da Fase 1
- [x] `tests/`: 146 testes offline e 11 de banco

## Objetivo em alto nível

Antes das 8h de cada dia, o Mac busca vagas de estágio e júnior em dados, descarta as ruins sem
gastar token, avalia só as promissoras, prepara um currículo sob medida para as melhores e manda
um email de resumo que notifica o iPhone. O Filipe abre o painel local, revisa o que mudou no
currículo e aprova. A aplicação é assistida, para no último clique por padrão, e o envio real é
sempre decisão dele. As respostas das empresas chegam por email, são organizadas em pastas por
etapa e atualizam o status sozinhas. O gasto com IA é pequeno, mensal e nunca é feito à toa.

## Decisões já tomadas

| Tema | Decisão | Onde |
| --- | --- | --- |
| Servidor | Só o Mac. Celular descartado; Mac dormindo é resolvido com despertar agendado (`pmset`) | ADR 0014 |
| IA | OpenAI por chave de API no `.env`, dois tiers: `gpt-6-luna` (rápido) e `gpt-6-sol` (forte) | ADR 0012, 0017 |
| Gasto | Orçamento mensal (US$ 5,00) com teto diário e reserva antes de cada chamada | ADR 0012, 0017 |
| Sem gasto à toa | Duplicata, filtros e pré-nota antes do modelo forte; dia sem vaga boa não chama nada | ADR 0012 |
| Ativação da IA | Tiers desabilitados até passar no conjunto de avaliação (seção 8.6 do plano) | ADR 0017 |
| Aviso diário | Email de resumo antes das 8h com o rótulo `Candidaturas/Prontas`; destino em `.env` | ADR 0013 |
| Pastas do Gmail | `Candidaturas/` com Prontas, Aplicadas, Em andamento, Teste, Entrevista, Oferta, Encerradas, Classificar, Suspeitos. Já criadas na conta | ADR 0013 |
| Gupy | Nunca automatizada: vira pendência manual com o material pronto | ADR 0011 |
| LinkedIn | Nunca automatizado; só entra como fonte por email de alerta | plano 10.7 |
| Banco | Postgres 16 em Docker, isolado do banco da disciplina, permissões por papel e coluna | ADR 0004, 0016 |
| Painel | FastAPI + HTMX, só em loopback, sem CDN | ADR 0005 |
| Agente pessoal | Claude, Muse ou ChatGPT por MCP propõem os slots; a chave de API vira opcional | ADR 0027 |
| Acesso remoto | Só o MCP, por túnel, com credencial e perfil reduzido; painel e banco nunca | ADR 0028 |

## Decisão de orçamento resolvida

Com o saldo abaixo de US$ 2,00, somente `pontuacao_final` pode usar o modelo rápido; a
classificação de email já é rápida. Escrita de currículo e chat ficam adiados. Esgotamento do
teto diário ou mensal bloqueia a chamada sem fallback. ADR 0018 registra a exceção controlada.

## Etapa 0.5: ajustes da Fase 0 concluídos

Etapa concluída; decisões e verificações:

1. Fallback seletivo de pontuação final abaixo do saldo mínimo forte; escrita e chat continuam
   adiados. Limite diário ou mensal esgotado não rebaixa tier. Testes do roteador cobrem as
   três situações.
2. Removido `llm.esforco_raciocinio` de `config/limites.yaml`; modelos continuam sendo a fonte
   em `config/modelos.yaml`.
3. Cache de prompt permanece desativado para proteger dados de currículo; a decisão prioriza
   privacidade sobre desconto de tokens e está registrada na ADR 0019, após consulta à
   documentação oficial da OpenAI.
4. Contratos, conformidade, triagem e configuração agora têm implementação em `src/`; os
   módulos do spike reexportam essas implementações sem alterar regras testadas.
5. HTMX está versionado em `src/painel/static/htmx.min.js`, com licença e SHA-256 fixo nos
   testes. O setup não exige Node.js.
6. ADRs 0006 e 0012–0014 foram incluídas no histórico versionado.
7. `.githooks/pre-commit`, ativado por `make setup`, exige `make testes`, `make lint` e
   `make testes-banco` antes de cada commit.

## Fases

### Pré-requisitos da Fase 1, feitos pelo Filipe

- [x] Projeto no Google Cloud com a Gmail API ativada e cliente OAuth do tipo Desktop
- [x] App publicado em produção (Externo, 1 de 100 usuários) para o token não expirar em 7 dias
- [ ] Autorizar a própria conta uma vez no navegador, feito na primeira execução da Fase 1
- [x] JSON do cliente em `segredos/gmail_cliente.json`, chmod 600, fora do git
- [x] `PLEITO_EMAIL_DESTINO` e `OPENAI_API_KEY` preenchidos no `.env`
- [x] Política de privacidade pública em `docs/privacidade.md`, exigida pelo Google
- [ ] Ativar o push do Gmail no iPhone para o rótulo `Candidaturas/Prontas`

### Fase 1: email organizado e resumo diário

**Objetivo:** o Gmail passa a se organizar sozinho e o Filipe recebe o aviso diário.
**O Filipe vê:** as pastas `Candidaturas/*` preenchidas conforme as respostas chegam, e um email
de resumo com o rótulo `Prontas` (mesmo nos dias sem vaga boa, dizendo isso). O painel ganha as
telas Hoje e Candidaturas.
**Criar:** `src/email/` com cliente Gmail (OAuth próprio, escopo mínimo, token no Keychain),
resolução de rótulos por nome, verificação de remetente por domínio exato, classificador por
regra em `config/emails.yaml`, gravação de eventos com auditoria e envio do resumo. Agendamento
por `launchd` com mais de uma janela e `retry_ao_acordar`.
**Regras:** sem IA nesta fase. Lint proíbe exclusão, lixeira, encaminhamento, resposta e envio
fora do módulo de resumo, que só aceita o destino do `.env`.
**Pronta quando:** email falsificado vai para `Suspeitos`, e tentativas de enviar a outro
destinatário ou de excluir falham nos testes.

### Fase 2: currículo confiável e conjunto de avaliação

**Objetivo:** provar que o currículo gerado é seguro e liberar o uso da IA.
**O Filipe vê:** o currículo base decomposto em blocos, o inventário de tecnologias e o resultado
do conjunto de avaliação (20 vagas reais e as armadilhas de injeção).
**Criar:** `conteudo/blocos.yaml`, `conteudo/inventario.yaml`, `templates/cv_*.tex.j2` com
cabeçalho travado, `src/validador/` (uma página, sem tecnologia fora do inventário, sem
travessão) e o conjunto de avaliação.
**Pronta quando:** um tier passa na avaliação e só então recebe `habilitado: true` em
`config/modelos.yaml`, com data e versão do conjunto registradas.

### Fase 3: currículos de família

**O Filipe vê:** as 8 variantes-base com diff em relação ao original, para aprovar uma vez.
**Criar:** `src/gerador/` que preenche slots do template (a IA nunca escreve o `.tex` inteiro).
**Pronta quando:** as variantes compilam em uma página e passam no validador.

### Fase 4: vagas chegando todo dia, sem desperdício

**O Filipe vê:** a lista Hoje com poucas vagas boas e o motivo da nota de cada uma.
**Criar:** migrar o coletor do spike para `src/coletor/` e ligar o funil: duplicata, filtros de
`config/triagem.yaml`, pré-pontuação limitada (`vagas_pre_pontuadas_max`, descrição cortada,
cache por hash), modelo forte só acima de `pre_nota_minima_para_forte`.
**Pronta quando:** um dia sem vaga boa não gera nenhuma chamada forte, provado por teste e pelo
registro de uso.

### Fase 5: edição e aprovação

**O Filipe vê:** a tela de diff por vaga, o histórico de versões e um chat curto para pedir
ajustes (`rodadas_chat_por_vaga`), com o gasto aparecendo no painel.
**Criar:** versionamento de currículo por vaga, chat de edição com o limite de rodadas e a
revisão cruzada para nota quase máxima.

### Fase 6: aplicação assistida (ajustada pela ADR 0011)

**Objetivo:** o roteiro original começava pela Gupy; agora começa por Greenhouse e Ashby.
**O Filipe vê:** o formulário preenchido e a captura de cada etapa, parando antes de enviar. Para
a Gupy, uma pendência manual com link, PDF e respostas prontas para copiar.
**Criar:** `src/aplicador/` em dry-run com banco de respostas e pendências para pergunta nova
(a IA só sugere rascunho, o Filipe aprova). Submit real exige `PLEITO_EGRESS_MODO=submit_real`
mais token, numa vaga que o Filipe escolher.
**Pronta quando:** um submit real autorizado prova que a página de confirmação é detectável.

**Feito (F6.3):** aprovar em `/aprovacoes` uma vaga da Gupy cria a pendência `gupy_manual` (ou
`make pendencias-gupy [VAGA=ID]`), com link, PDF aprovado e respostas para copiar, sem acesso à
Gupy. "Já apliquei" grava em `aplicacao_manual`, e o banco consome a aprovação, cria a
candidatura manual e leva a vaga a `aplicada_aguardando_confirmacao`; o email de confirmação segue
o fluxo do F1.2. Descartar pede motivo e não muda aprovação nem vaga.

### Fases 7 a 9

- **7, currículos campeões:** o painel mostra quais versões geraram resposta e usa as melhores como referência.
- **8, cobertura:** outras plataformas, evento no Calendar.
- **9, métricas:** taxa de resposta por família e fonte, e calibração dos pesos.

### Último passo: monitor de disponibilidade

Monitor lógico, não um chamador de retry. Lê o registro de execução e avisa por email se uma
janela do dia não gerou resumo. As janelas ficam em `config/limites.yaml`, fora do horário de uso
do Mac.

## Regras que não mudam

`dados/` e `segredos/` nunca entram em commit. Nenhuma credencial ou dado pessoal em arquivo
versionado, incluindo o email do Filipe. Egress em dry-run por padrão. Sem comentário nem
docstring, sem valor fixo no código. Commit sem assinatura, mensagem no imperativo. Toda mudança
de regra de segurança ou de veredito tem teste que falha sem ela. Uma ADR por decisão nova.
