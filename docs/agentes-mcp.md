# Agentes pessoais por MCP

Como Claude, Muse ou ChatGPT usam o que o pleito já construiu. Decisões nas ADRs 0027 e 0028;
itens F2.9, F4.10 e F5.4 a F5.11 no `config/backlog.yaml`. Pronto: as cinco ferramentas de leitura
(F5.6) e `propor_curriculo` (F5.7), em `src/mcp_pleito/`. As outras de escrita ainda não existem.

## Divisão de trabalho

| Quem | Faz | Não faz |
| --- | --- | --- |
| Mac, todo dia, sem IA | coleta, dedupe, filtros, pré-nota | escrever texto |
| Agente, uma vez por semana | escolhe projetos e bullets, reescreve o Sobre, propõe slots, conversa | aprovar, enviar, ler email |
| Servidor MCP | confere, compila, versiona, recusa com motivo | confiar no agente |
| Filipe | responde no chat, aprova no painel, aplica | |

## Rodada semanal

```mermaid
sequenceDiagram
    autonumber
    participant M as Mac, rotina diária
    participant A as Agente (Claude ou Muse)
    participant P as Servidor MCP
    actor F as Filipe
    M->>M: coleta e funil sem IA, vagas ficam triadas com pré-nota
    A->>P: abrir_rodada
    P-->>A: melhores vagas ainda não entregues, até o limite da config
    loop cada vaga escolhida
        A->>P: ler_vaga e ler_blocos
        A->>P: propor_curriculo com os slots
        P->>P: ids, inventário, escape, validador, PDF de uma página
        alt recusado
            P-->>A: código da regra e trecho, até o limite de tentativas
        else aceito
            P-->>A: versão, nota e diff contra a base
        end
    end
    A->>F: vieram estas vagas, este é o currículo de cada uma, o que mudou
    F->>A: quero a 1 e a 3, ajusta a 2, rejeita a 4
    A->>P: registrar_decisao
    P->>P: grava pedido reversível, sem mudar o estado da vaga
    F->>P: confere o PDF no painel e confirma os pedidos
```

Semana sem vaga boa: a mensagem diz isso e nenhum currículo é gerado.

## Ferramentas

| Ferramenta | Tipo | Item | Devolve ou faz |
| --- | --- | --- | --- |
| `abrir_rodada` | escrita leve | F5.8 | vagas da semana por nota, sem repetir as já entregues |
| `listar_vagas` | leitura | F5.6 | título, empresa, local, nota, motivo, fonte e link original |
| `ler_vaga` | leitura | F5.6 | descrição limpa e marcada como texto não confiável |
| `ler_blocos` | leitura | F5.6 | blocos, projetos, inventário e disciplinas aprovados, sem contato |
| `ler_padroes` | leitura | F5.6 | regras de escrita e formato dos slots |
| `ler_curriculo` | leitura | F5.6 | slots, diff, violações e versão atual de uma vaga aberta, aprovada ou não |
| `propor_curriculo` | escrita | F5.7 | valida, compila e cria versão, ou recusa com motivo |
| `registrar_decisao` | escrita | F5.9 | grava o pedido de aprovar, rejeitar, ajustar ou adiar; só vale depois de confirmado no painel |

Não existe ferramenta para aprovar, enviar candidatura, ler email, ler arquivo, rodar
SQL, rodar comando ou mudar config. Um teste de arquitetura trava a lista.

## Ligar no Claude do Mac

1. Para experimentar sem banco e sem dado real, use `mcp-ficticio` no lugar de `mcp` no passo 3.
2. Com dado real, preencha `POSTGRES_AGENT_PASSWORD` no `.env` e rode `make migrar`. Os blocos do
   currículo também pedem `make conteudo` e o cabeçalho em `dados/conteudo/cabecalho.yaml`.
3. No menu Claude, abra Settings, Developer, Edit Config e junte este trecho, trocando
   `<PASTA_DO_PLEITO>` pelo caminho completo da pasta:

```json
{
  "mcpServers": {
    "pleito": {
      "command": "/usr/bin/make",
      "args": ["-s", "--no-print-directory", "-C", "<PASTA_DO_PLEITO>", "mcp"]
    }
  }
}
```

4. Feche o Claude por completo, abra de novo e confira as seis ferramentas em Connectors.
   Se uma proposta voltar com `compilador_ausente`, o Claude abriu o servidor sem o caminho do LaTeX.
   Junte ao trecho, depois de `args`: `"env": {"PATH": "/Library/TeX/texbin:/usr/bin:/bin"}`.
5. Antes de conversar, deixe a sessão como manda "Condições da sessão do agente".
6. Pergunte: "quais vagas boas vieram esta semana?"

Pelo terminal, a sessão só com as ferramentas do pleito é
`claude --tools "" --strict-mcp-config --mcp-config <ARQUIVO_COM_O_TRECHO>`: sem ferramenta embutida
e sem outro servidor MCP.

O registro de cada chamada vai para o stderr, que o Claude guarda em `~/Library/Logs/Claude`. Ele tem
o nome da ferramenta e o tipo da falha, nunca texto de vaga nem dado pessoal. O stdout é só do
protocolo.

## Quando o servidor não responde

O agente mostra o código do erro. Confira nesta ordem, na pasta do pleito:

1. `conteudo_ausente`: faltam os blocos do currículo. Rode `make conteudo`, com `PLEITO_GUIA` no `.env`
   apontando para o guia.
2. `banco_sem_acesso`: falta a senha do agente. Preencha `POSTGRES_AGENT_PASSWORD` no `.env` e rode
   `make migrar`.
3. `banco_indisponivel`: o banco está parado ou desatualizado. Rode `make banco-status`; se estiver
   parado, `make banco`; depois, `make migrar`.
4. `cabecalho_ausente`: falta o arquivo com seu nome e contato, ou ele está fora do formato. Confira com
   `ls dados/conteudo/cabecalho.yaml`. Não há comando que o crie: o formato está em
   `tests/fixtures/travado_ficticio.yaml`.
5. `compilador_ausente`: o servidor não achou o LaTeX. Rode `which pdflatex` no Terminal e ponha a pasta
   que aparecer no `PATH` do passo 4 de "Ligar no Claude do Mac".

Depois de mudar qualquer um deles, feche o Claude por completo e abra de novo.

## Regras das ferramentas de leitura

- **Transporte.** Só stdio, sem porta de rede. O banco é lido pelo componente `agente`, em transação
  só de leitura.
- **Limites.** Dias, itens e tamanho ficam em `config/agente.yaml` e valem mesmo que o agente peça
  mais. `cortado: true` avisa que algo foi encurtado.
- **Vagas visíveis.** Só as abertas, de `triada` a `aprovada`, dentro da janela de dias. Etapa que
  nasce de email (teste, entrevista, oferta, recusa) não aparece, nem vaga descartada.
  `ler_curriculo` segue a mesma regra: sem a vaga visível, o currículo gravado não sai.
- **Vagas de alerta por email.** Entram por padrão. Para tirá-las, troque
  `vagas.incluir_alertas_de_email` para `false` em `config/agente.yaml` e reinicie o Claude. Vale na
  consulta ao banco e em toda ferramenta: some da lista, da leitura e do currículo. O corte é pela
  fonte: sai toda vaga das fontes que `config/alertas.yaml` alimenta (hoje LinkedIn, Gupy e Solides).
- **Texto de terceiros.** Título, empresa, local, motivo e descrição saem sem HTML e sem caractere
  invisível, cortados e entre as marcas do F3.0. Marca falsa dentro do texto é trocada. Link fora do
  formato, ou com contato dentro, sai vazio.
- **Contato.** Toda resposta passa por uma varredura única, que troca email, telefone, endereço, URL
  de perfil e caminho do Mac por `[contato removido]`. Ela também usa o cabeçalho pessoal para achar
  o nome e o contato do Filipe; sem o cabeçalho, `ler_blocos` e `ler_curriculo` recusam.
- **Motivo da nota.** Vem da view `motivo_da_nota`, que só tem vaga, motivo e alertas da última
  pontuação. O agente não lê a auditoria. Vaga só com pré-nota diz que a nota foi calculada sem IA.
- **`sistema_ativo`.** A flag para coleta, triagem e escrita. A leitura continua com ela desligada.

- **Trecho das violações.** Só sai a parte que está nos slots. O validador recorta o texto ao redor do
  erro, e perto do começo do Sobre esse recorte poderia trazer o fim do telefone, que a máscara não
  reconhece pela metade.

A máscara reconhece formatos conhecidos e pode deixar passar o resto. Ainda escapam:

- nome de recrutador e contato escrito por extenso ("sete um nove oito...");
- telefone fixo sem DDD separado por espaço (`3333 4444`), que se confunde com par de anos, e celular
  em grupos de três sem DDD (`988 887 777`) ou com pontos (`71.988.887.777`), que se confunde com
  número grande;
- telefone sem DDD logo depois de `$`, ou com os dois lados terminados em 00 (`3300-4400`), que se
  confunde com salário;
- nome e sobrenome em parâmetros separados do link;
- contato codificado com `%` fora de uma URL, ou em URL sem domínio (`/vaga?tel=...`) ou com aspas
  duplas, `<` ou `>` no meio;
- endereço sem vírgula todo em minúsculas, com número de um dígito, com número que parece ano ou em
  rodovia;
- telefone no caminho do link, ou só com dígitos num parâmetro de id (`gh_jid`, `jobId`), porque o id
  da vaga tem o mesmo formato;
- encurtador de link que não seja `lnkd.in`.

No sentido contrário, também se perde texto útil. Faixa salarial de quatro dígitos sem `$` e com valor
quebrado (`4550-6550`) vira `[contato removido]`, e um link com essa faixa sai vazio. O mesmo vale
para link com número de 10 a 13 dígitos em parâmetro que não é de id. URL com contato dentro de um
texto sai inteira, não só o contato.

## Propor currículo (F5.7)

`propor_curriculo` recebe a vaga, a família, o idioma e os slots completos, no `formato_dos_slots` de
`ler_padroes` e com os ids de `ler_blocos`:

```json
{
  "vaga_id": 41,
  "familia": "backend_arquitetura",
  "idioma": "pt",
  "slots": {
    "sobre": {"texto": "Desenvolvo APIs em Python.", "techs": ["Python"]},
    "disciplinas": [],
    "experiencias": [
      {"bloco": "exp_exemplo", "bullets": [
        {"id": "exp_exemplo_1", "texto": "Modelei a base em PostgreSQL.", "techs": ["PostgreSQL"]}
      ]}
    ],
    "projetos": [
      {"bloco": "proj_exemplo", "enfase": ["Python"], "bullets": [
        {"id": "proj_exemplo_1", "texto": "Construí a API em Python.", "techs": ["Python"]}
      ]}
    ]
  }
}
```

O exemplo mostra um projeto só para caber aqui; o pleito pede de três a quatro, e todas as experiências
na ordem de `ler_blocos`.

| Resposta | Traz |
| --- | --- |
| aceita | número da versão, nota da rubrica (0 a 1), projetos que entraram e saíram, o que mudou contra a base e tentativas restantes |
| recusada | para cada motivo, o código da regra, a explicação, o trecho e o que falta; nada é gravado no banco nem na pasta da vaga |
| erro | vaga fechada, sistema pausado, limite atingido, banco ou `pdflatex` fora do ar |

A base é o currículo que o pleito monta sem IA para a família, sem olhar a vaga.

- **O que pode ser gravado.** Versão com origem `agente`, pela conexão do componente `agente`, e a
  pendência do limite. O nome do agente, o modelo e a versão do contrato vêm de `proposta` em
  `config/agente.yaml`; campo a mais no pedido é recusado. A validação gravada é a do pleito.
- **Quais vagas.** As mesmas que `ler_vaga` mostra, menos a aprovada. O estado e `sistema_ativo` são
  conferidos na entrada e de novo antes de gravar, já com a trava da vaga na mão. Se a aprovação chegar entre um e outro, o banco
  recusa, e a resposta é `vaga_fechada`.
- **Limites.** `tentativas_por_vaga` (5 em `janela_da_vaga_dias`, 7) e `propostas_por_rodada` (15 em
  `rodada_horas`, 12), reservados antes de compilar. Aceita, recusada e repetida contam; só a falta do
  `pdflatex` devolve a tentativa. A contagem fica em `dados/agente/propostas.json`, vale entre processos
  e não zera quando o servidor reinicia. Arquivo ilegível recusa em vez de zerar, e data no
  futuro conta como tentativa feita agora.
- **Pendência.** Acima do limite da vaga, o servidor pede ao banco uma pendência para o Filipe, pela
  função `abrir_pendencia_do_agente`. A recusa vale mesmo que esse pedido falhe.
- **Contato e link.** Email, telefone, perfil (`@nome`, `github: nome`, `in/nome`) e endereço de site,
  inclusive com espaço em volta do ponto ou com `at` e `dot`, são recusados em qualquer slot antes de
  gerar o PDF. A resposta traz o código `contato_no_texto` e o nome do slot, sem repetir o que foi
  escrito. O que já está escrito igual em `ler_blocos` passa, assim como nome de tecnologia (Node.js,
  ASP.NET), número com ponto e métrica (`recall@10`). Os padrões ficam em `proposta.contato`, em
  `config/agente.yaml`.
  - Recusa a mais: arquivo com final de site (`deploy.sh`, `libx.so`), anotação (`@app.route`) e
    `GitHub: palavra`, quando não estão nos blocos.
  - Ainda passa, e cabe a você ver no diff: telefone por extenso, espaço só depois do ponto
    (`exemplo. com`), `exemplo ponto com` no meio da frase, perfil sem sinal (`linkedin fulano`) e site
    com final fora da lista.
- **O que a conferência não pega.** Frase livre sem tecnologia, número, empresa ou termo de senioridade
  da config passa pelo validador. Ela aparece no diff, e a versão só vale depois da sua aprovação.
- **Modo fictício.** `mcp-ficticio` mostra a ferramenta, mas não confere nem grava proposta.

O conjunto adversarial do F2.4 roda contra esta ferramenta em `tests/test_mcp_proposta.py`.

## O que sai do Mac

| Dado | Agente local | Agente remoto |
| --- | --- | --- |
| texto da vaga, com fonte e link original | sim | sim |
| blocos, projetos e inventário | sim | sim |
| currículos gerados para as vagas abertas, aprovados ou não | sim | sim |
| nome, telefone, email e endereço | não | não |
| PDF completo | só o caminho do arquivo | não |
| conteúdo de email, remetente e eventos | nunca | nunca |
| `.env`, Keychain e `segredos/` | nunca | nunca |

"Agente local" fala com o servidor por stdio, mas o modelo ainda roda na nuvem do provedor. A
diferença é que nada fica exposto na internet. De alerta por email saem os campos extraídos dele
(título, empresa, local e link), que vêm do Gmail e chegam ao provedor do agente. Telefone ou email de
recrutador na descrição é mascarado quando está num formato conhecido.

## Condições da sessão do agente

As travas acima só valem se o agente fala com o pleito apenas pelo MCP. Na rodada semanal ele roda
sem pasta, shell, navegador, controle do computador e outros conectores, com memória e uso para
treino desligados. O pleito não tem como verificar essas opções: confira na conta. Um agente com
acesso ao Mac contorna o MCP (ADR 0027).

Vale também para consulta avulsa. Riscos cobertos em `docs/ameacas.md`:

| Ameaça | O que o F5.6 garante | O que depende da sessão |
| --- | --- | --- |
| A16, vaga manda aprovar ou enviar | não existe ferramenta para isso | nenhum outro conector que envie ou publique |
| A17, agente inventa experiência | blocos aprovados vêm prontos, e o F5.7 recusa tecnologia, número, empresa e projeto fora deles | conferir a frase livre no diff antes de aprovar |
| A18, servidor usado por terceiro | nenhuma porta de rede | não expor por túnel antes do F5.10 |
| A19, dado pessoal no provedor | varredura em toda resposta | memória e uso para treino desligados |
| A20, pedido diferente do que foi dito | só versão do agente é gravada, nunca aprovação | conferir o PDF no painel |
| A21, agente contorna o MCP | nada, está fora do alcance do servidor | sem pasta, shell, navegador e outros conectores |

## Por que o chat não aprova sozinho

O agente lê tudo o que é digitado no chat, inclusive um código, e poderia aprovar outra vaga no lugar
da pedida. Também poderia omitir uma mudança ao mostrar o diff. Por isso o painel mostra o PDF real
e grava a aprovação.

## Cada agente

Conferido em 2026-12-23. Itens sem fonte oficial estão marcados.

| | Claude | Muse | ChatGPT |
| --- | --- | --- | --- |
| Servidor local (stdio) | sim, no Mac | não | não |
| Servidor remoto | HTTPS público na 443 | URL pública (fonte de terceiros) | HTTPS público ou túnel da OpenAI |
| Credencial | OAuth, chave ou cabeçalho | chave é o mais simples (terceiros) | OAuth |
| Agenda semanal | sim, planos pagos | sim | sim, com conector próprio não confirmado |
| Onde chega | sessão da tarefa no Claude | chat do Muse; WhatsApp não confirmado | tarefa no ChatGPT |
| Ordem | primeiro | segundo | terceiro |

No WhatsApp, o conector personalizado só pode ser ligado pelo app do Muse. Fontes:
[tarefas agendadas do Claude](https://claude.com/docs/cowork/scheduled-tasks),
[conectores do Claude](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp),
[tarefas agendadas do Muse](https://www.meta.com/help/artificial-intelligence/1484325780075655/),
[Muse no WhatsApp](https://faq.whatsapp.com/1135041965850388/),
[MCP no ChatGPT](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt).

## Padrão de escrita

O texto mostra o que foi feito, não como a pessoa se acha (F2.9).

| Não entra | Entra |
| --- | --- |
| Sou muito estudioso e dedicado | Construí uma API com a tecnologia X para o problema Y |
| Apaixonado por dados | Modelei a base Z e validei com o método W |

Autoelogio sem fato é recusado. Projetos e experiências ocupam a maior parte da página, e o Sobre
encolhe antes deles. Tecnologia, número e cargo continuam vindo só dos blocos aprovados.
