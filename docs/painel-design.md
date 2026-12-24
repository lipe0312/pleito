# Design do painel

Fonte de verdade visual do painel local (`src/painel/`), do HTML do email de resumo e dos previews de aprovação. Lido pela skill `ui-build`; mudança aqui entra no mesmo PR da tela e é aprovada pelo Filipe.

## Princípios

1. Ferramenta de trabalho de uma pessoa: a tela serve para decidir sobre vagas, não para impressionar.
2. Dado real na tela, em ordem de leitura: título, empresa, fonte, motivo da nota e alertas, com a
   nota à direita; a etapa agrupa as candidaturas.
3. Texto externo (vaga, email, saída de LLM) é sempre texto, nunca HTML.
4. Nada sai da máquina: sem CDN, sem fonte remota, sem imagem remota. HTMX local, CSS local.
5. Ação irreversível nunca é a padrão e sempre diz o efeito antes de confirmar.

## Tokens

| Token | Claro | Escuro | Uso |
| --- | --- | --- | --- |
| `--tinta` | `#1c1f23` | `#e8eaed` | texto principal |
| `--fundo` | `#f7f7f5` | `#16181b` | fundo da página |
| `--superficie` | `#ffffff` | `#1f2226` | linha, cartão, tabela |
| `--borda` | `#d7dbe0` | `#33373d` | divisória |
| `--apoio` | `#5b636e` | `#9aa1ab` | texto secundário, rótulo |
| `--marca` | `#1f4f8f` | `#8db6ee` | ação primária, foco |
| `--ok` | `#047857` | `#34d399` | aprovada, autenticado |
| `--atencao` | `#b45309` | `#fbbf24` | classificar, orçamento perto do teto |
| `--erro` | `#b91c1c` | `#f87171` | falha, recusa do validador |
| `--suspeito` | `#7c3aed` | `#c4b5fd` | email suspeito, vaga com sinal de golpe |

Tipografia: pilha do sistema (`system-ui, -apple-system, "Segoe UI", sans-serif`), corpo 15 px, tabela 14 px, título 22 px. Números com `font-variant-numeric: tabular-nums`. Código e hash em `ui-monospace, Menlo, monospace`.

Espaço em múltiplos de 4 px. Raio 8 px em cartão, 6 px em botão. Sem sombra além de `0 1px 0 var(--borda)`.

## Componentes

| Componente | Regra |
| --- | --- |
| Linha de vaga | uma linha por vaga; nota à direita em número tabular (pré-nota mais leve); motivo embaixo em texto principal |
| Selo de etapa | texto + cor semântica, nunca só cor |
| Diff de currículo | lado a lado em 1280, empilhado em 390; entrou e saiu marcados também por símbolo (+ e −) |
| Ação primária | botão `--marca` cheio, uma por tela ou por linha |
| Ação irreversível | botão contornado em `--erro`, confirmação em HTML na própria tela, texto com o efeito |
| Estado vazio | diz o que aconteceu ("Nenhuma vaga acima do corte hoje") e quando roda de novo |
| Erro | diz o que fazer, com o comando quando houver |
| Gasto de LLM | valor do dia e do mês com o teto ao lado, em número tabular |

## Email de resumo

HTML simples, uma coluna, largura máxima 600 px, sem imagem, sem script, sem link que muda estado. Funciona com o HTML desligado (parte texto obrigatória). Assunto com a contagem do dia.

## Anti-padrões

Gradiente, glassmorphism, emoji como ícone, sombra pesada, texto centralizado em tudo, card para tudo, métricas genéricas na tela Hoje, ícone sem texto em ação irreversível, número de exemplo que parece real.


## Montagem (implementado no F1.6)

- HTML em `src/painel/templates/`, um arquivo por bloco. A montagem usa `renderizar`
  (`{{nome}}`), que escapa todo valor; o resultado de `renderizar` é `HtmlSeguro` e entra em outro
  modelo sem novo escape. Texto vindo de fora (vaga, empresa, remetente, detalhe) nunca vira
  `HtmlSeguro` por outro caminho.
- Sem script inline, sem `style=` e sem `on*=` (CSP da ADR 0023). CSS só em
  `src/painel/static/painel.css`; JS só o HTMX local.
- Rótulos, textos de estado vazio, ordem das etapas, formatos de data e fuso vêm de
  `config/painel.yaml`.
- Leitura pelo papel do painel (ADR 0016): `src/painel/repositorio.py`, só `SELECT`, conexão
  `read_only`, tabelas com o schema `pleito.` (o login do painel não tem `search_path`).

## Blocos (implementado no F1.6)

- **Barra superior:** marca e navegação por link; a tela atual leva `aria-current="page"`.
- **Seção:** `h2` com nome e contagem em número tabular.
- **Lista:** `ul.lista` com `li.item`. Linha de 3 colunas (hora, corpo, selos); em 600 px ou
  menos os selos descem para baixo do corpo. Item de alerta, atenção ou erro ganha borda
  esquerda colorida; o estado sempre aparece também em texto no selo.
- **Selo:** `selo--ok|alerta|atencao|erro|neutro`. Cor nunca é o único sinal.
- **Estado vazio:** `p.vazio` dizendo que não há nada e, quando couber, o que fazer.
- **Erro de leitura:** página 503 com título e uma ação (`make banco-status`); nunca mostra a
  mensagem da exceção.
- **Aviso de dados fictícios:** faixa no topo quando o painel roda com `make painel-ficticio`.

## Currículos e projetos (implementado no F3.4)

- **Rotas:** `/curriculos` (famílias e versões por vaga), `/curriculos/<tipo>/<id>` (detalhe),
  `/pdf/<tipo>/<id>` (só o PDF), `/projetos` (sugestões pendentes e projetos dos blocos) e
  `POST /sugestoes/<id>/aprovar` e `/rejeitar`. Os dados vêm de arquivos em `dados/`
  (`src/painel/curriculos.py`, `src/painel/conteudo.py`), nunca do banco; o painel só lê, e a
  única escrita é a das sugestões, pelas funções de `src/conteudo/aprovar.py`.
- **Selo "Sem bloqueio":** só quando há versão publicada, `validacao.json` existe, nenhuma violação
  tem nível de `curriculos.niveis_que_negam_selo` (hoje `bloqueia`) e o PDF existe. Sem validação
  não ganha selo; indício não tira o selo porque o laço do F3.3 também aprova com indício.
  Os outros estados saem em texto: Com bloqueio, Sem validação, Sem PDF, Sem versão publicada.
- **Detalhe do currículo:** PDF embutido (`iframe` same-origin, ADR 0026) com link para abrir em
  outra aba, regras do validador (código, nível em texto e cor, trecho, sugestão), diff e
  versões publicadas. Diff da vaga é contra a família de mesma família e idioma; sem família, contra
  a versão anterior (`diff.json`); sem nenhuma, a tela diz que é a primeira versão.
- **Diff:** dois lados em 1280 (saiu em vermelho com −, entrou em verde com +), empilhado em 390.
- **Sugestão pendente:** cartão com o efeito de aprovar escrito antes do botão. Aprovar é botão
  cheio; rejeitar é botão contornado em `--erro` e só envia com motivo (obrigatório também no
  servidor). A resposta troca o cartão por uma linha com quem, quando e o motivo.
- **Link externo** só é clicável quando o domínio é o de `config/conteudo.yaml`; qualquer outro
  vira texto.
- **Erro de dados:** arquivo ilegível em `dados/` devolve 503 com `textos.erro_dados`, sem
  mostrar a exceção nem o caminho.
- O `htmx-config` vem de `config/painel.yaml` (`htmx`) e deixa o HTMX trocar o cartão nas
  respostas 404, 409 e 422 do formulário.

## Entrevistas (implementado no F8.1)

- **Rotas:** `/entrevistas` e `POST /entrevistas/<id>/calendar`; textos em `config/calendar.yaml` (`tela`).
- **Próximas entrevistas:** por data. A linha mostra quando, fuso, avisos de fuso e duração presumidos, e
  o título e a descrição exatos que iriam para a agenda, tudo antes do botão.
- **Botão:** um por linha, com o efeito escrito acima. Em simulação ele diz "Simular evento".
- **Confira no email:** entrevista sem data segura, não autenticada, em fila ou no passado aparece com o
  motivo e sem botão.
- **Avisos:** presumido (com o prefixo "Presumido:") e email mais novo da mesma vaga saem em
  `p.presumido`, na cor de atenção. O botão é descrito pelo título da linha (`aria-describedby`).
- **Resposta do clique:** troca a linha pelo resultado em `role="status"`, que recebe o foco por
  `autofocus` (o HTMX local foca o trecho trocado); a página aberta por GET não rouba o foco. "Pode ter sido criado" fica em
  atenção, com "Tentar de novo".

## Preview (implementado no F1.6)

`make painel-ficticio` sobe o painel em 127.0.0.1 com `tests/fixtures/painel_ficticio.yaml`, sem
banco. A fixture traz texto de ataque (`<script>`, `<img onerror>`) para conferir o escape. No F3.4 ela
ganha currículos (famílias e vagas, com e sem bloqueio, com e sem PDF), projetos e sugestões
fictícios; o PDF do preview é gerado em memória (`src/painel/ficticio.py`), nenhum PDF entra no
repositório. Aprovar ou rejeitar no preview só muda a memória do processo.
O PDF embutido precisa de navegador com visualizador de PDF (Chrome, Safari); o Chromium headless
mostra o quadro vazio.

## Vagas do dia e resumo (implementado no F4.9)

- **Ordem da tela Hoje:** Vagas boas de hoje, Descartadas hoje, Emails de hoje, Pendências abertas.
- **Vaga boa:** coletada hoje (fuso de `config/painel.yaml`), num estado de `estados_vaga_do_dia`
  (de `triada` até `oferta`: currículo gerado, aguardando aprovação, aprovada e aplicada continuam
  contando; recusada por você ou pela empresa, encerrada e `descoberta` ficam de fora), sem motivo
  de descarte e com nota a partir de `llm.pre_nota_minima_para_forte` (`config/limites.yaml`). A
  lista mostra `limite_vagas_dia` linhas; a contagem da seção é o total.
- **Linha de vaga:** título, empresa e fatos da vaga (nível, modelo, local, empresa alvo), fonte e
  link original, motivo, alertas; nota à direita em número tabular com `pré-nota` ou `nota` embaixo.
  Em 390 a nota continua à direita. A pré-nota tem peso normal e cor de apoio; a nota final, peso
  forte. O motivo usa a cor de texto principal. Título, local e fonte são cortados em
  `texto_max_chars` (`config/painel.yaml`) com reticências, e selo longo quebra linha.
- **Motivo:** vaga que já passou de `triada` tem nota final e mostra a justificativa e os alertas gravados em `auditoria`
  (`acao = pontuacao_final`); sem registro, a tela diz que não há motivo gravado. Vaga só `triada`
  diz que é pré-nota sem IA e que golpe e visto não foram checados, porque a pré-nota não grava
  motivo. A ausência de selo nela não quer dizer vaga segura.
- **Link original:** só vira âncora com esquema de `link_de_vaga.esquemas`, com domínio, sem usuário,
  espaço, barra invertida ou caractere de controle (`src/painel/links.py`). O texto do link mostra o
  domínio de destino. Fora disso a tela diz que o link foi recusado e não repete o valor.
- **Descartadas entre as vagas coletadas hoje:** uma linha por motivo com a quantidade, nunca a lista de vagas. Conta as vagas
  coletadas hoje e descartadas; o banco não guarda a hora do descarte.
- **Sem vaga boa:** a tela diz o corte e, se houve descarte, manda ver os motivos abaixo.
- **Assunto do resumo:** o começo fixo de `config/resumo.yaml` (o filtro continua valendo) mais a
  contagem, ou "vagas não lidas" quando o banco não responde (`assunto_do_dia`).
- **Resumo por email:** texto puro (ADR 0024) com a contagem, as `vagas_no_resumo` primeiras (nota,
  fonte, link, alertas), quantas ficaram de fora e os emails de plataforma por tipo nas últimas
  `janela_emails_horas`. Título, empresa e fonte entram numa linha só, sem caractere de controle e
  cortados em `texto_max_chars`; palavra com `://` ou `www.` nesses campos sai quebrada (`[:]//`,
  `[.]`) para o Gmail não criar link fora da validação. Se o banco não responde, o resumo diz que não conseguiu ler (nunca
  "nenhuma vaga") e o comando sai com código 4. `make resumo` segue em dry-run, agora lendo o banco
  com o papel da aplicação; a contagem manual `--prontas` saiu.

## Pendência da Gupy (implementado no F6.3)

- **Quando nasce:** ao aprovar em `/aprovacoes` uma vaga da Gupy; se esse passo falhar, a aprovação fica e a tela avisa, e `make pendencias-gupy` cria depois.
- **Rotas:** `/pendencias/<id>` (material), `/pendencias/<id>/pdf` (baixa o PDF), `POST /pendencias/<id>/aplicada` e `POST /pendencias/<id>/descartar`. Na tela Hoje, a pendência `gupy_manual` ganha o link "Ver material".
- **Ordem da tela:** vaga (link externo com domínio), currículo aprovado, respostas.
- **PDF:** vem de `dados/` pelo caminho do F3.4 e só é oferecido quando o SHA-256 é o da aprovação válida (última versão, não vencida, não consumida). O arquivo baixado chama `curriculo.pdf`. Sem aprovação, sem arquivo ou com hash diferente, a tela mostra o aviso e nenhum link.
- **Respostas:** só as aprovadas de `resposta_banco`, no idioma da versão aprovada e na família dela (ou sem família). Botão "Copiar" por resposta, `static/copiar.js`, sem CDN e sem script inline.
- **Já apliquei:** fecha e abre em `details`, diz o efeito e confirma com um botão; só aparece com o PDF conferido, e o servidor confere de novo antes de gravar. Não envia nada: o painel insere em `aplicacao_manual` (pendência e aprovação) e o banco faz o resto (migration `0009_decisao_por_vaga.sql`).
- **Descartar:** pede motivo, resolve a pendência e audita; aprovação e vaga não mudam, e a mesma aprovação não recria a pendência.
- **Presa ao que está na tela:** os dois formulários levam o `aprovacao_id` exibido; se mudou, o POST recusa. Vaga fora de `aprovada` ou com candidatura não mostra "Já apliquei". O foco vai para o resultado ou, no 422, para o motivo (`autofocus`).
- **Resposta das ações:** trecho trocado no lugar, com 409 (já resolvida, recusada ou banco fora) ou 422 (motivo).

## Aprovação por vaga (implementado no F5.2)

- **Rotas:** `/aprovacoes` (fila), `/aprovacoes/<vaga>` (decisão), `/pdf/aprovacao/<vaga>/<versao>` e
  `POST /aprovacoes/<vaga>/aprovar`, `/rejeitar`, `/refazer` e `/adiar`.
- **Fila:** vagas `aguardando_aprovacao` e `aprovada` que já têm versão, da maior nota para a menor,
  com o nome do agente quando a última versão veio dele e os selos de alerta (como "Possível golpe")
  e "Com bloqueio".
- **Pré-nota:** vaga sem pontuação final aparece como `pré-nota`, com a cor de apoio da tela Hoje, e
  a tela da vaga avisa que golpe e visto não foram checados.
- **Ordem da tela:** PDF (55vh, para o diff aparecer logo abaixo), diff contra a família, diff contra a versão anterior, regras do validador,
  tentativas, versões e, por último, a decisão. O topo tem o atalho "Ir para a decisão".
- **O que se aprova é o que se viu:** o formulário leva a versão e o hash do PDF. Versão nova ou
  arquivo trocado recusa a decisão e manda recarregar; o formulário devolvido com erro nunca troca
  para uma versão que não foi vista. O PDF só é servido se o hash do arquivo for o da versão.
- **Aprovar** é o único botão cheio, pede a caixa "Conferi o PDF" e some quando há regra bloqueando,
  validação ausente ou PDF diferente; o servidor recusa o mesmo em POST direto. A validade está em
  `aprovacao.validade_horas`, e o sucesso e a tela de aprovada dizem até quando vale.
- **Rejeitar** pede motivo e a caixa de confirmação, conferidas no servidor. **Refazer** pede
  motivo, só registra o pedido, respeita `laco.refacoes_max` e não roda IA na requisição. Adiar só
  marca a vaga, que ganha o selo "Adiada" na fila e na página.
- **Depois de aprovada** a tela não oferece rejeitar, refazer nem adiar. Vencida a aprovação, ela
  volta a oferecer aprovar de novo e rejeitar.
- **Foco e erro:** depois de cada ação o foco vai para o resultado (`tabindex="-1"` e `autofocus`
  no fragmento). No erro de formulário a mensagem fica junto do campo, que recebe o foco com o
  motivo digitado.
- **Encaixes** (`FontesDeDecisao`): `depois_de_aprovar`, chamado depois que a aprovação confirma, e
  `pedir_refacao`. Falha em qualquer um vira aviso na tela e não desfaz o que foi gravado.
- **Barra em 390:** a navegação vira uma grade de três colunas e aceita seis itens em duas linhas.
