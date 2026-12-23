# Agentes pessoais por MCP

Como Claude, Muse ou ChatGPT usam o que o pleito já construiu. Decisões nas ADRs 0027 e 0028;
itens F2.9, F4.10 e F5.4 a F5.11 no `config/backlog.yaml`. Nada desta página existe em `src/` ainda.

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
| `ler_blocos` | leitura | F5.6 | blocos, projetos e inventário aprovados, sem contato |
| `ler_padroes` | leitura | F5.6 | regras de escrita e formato dos slots |
| `ler_curriculo` | leitura | F5.6 | slots, diff, violações e versão atual de uma vaga |
| `propor_curriculo` | escrita | F5.7 | valida, compila e cria versão, ou recusa com motivo |
| `registrar_decisao` | escrita | F5.9 | grava o pedido de aprovar, rejeitar, ajustar ou adiar; só vale depois de confirmado no painel |

Não existe ferramenta para aprovar, enviar candidatura, ler email, ler arquivo, rodar
SQL, rodar comando ou mudar config. Um teste de arquitetura trava a lista.

## O que sai do Mac

| Dado | Agente local | Agente remoto |
| --- | --- | --- |
| texto da vaga, com fonte e link original | sim | sim |
| blocos, projetos e inventário | sim | sim |
| nome, telefone, email e endereço | não | não |
| PDF completo | só o caminho do arquivo | não |
| conteúdo de email, remetente e eventos | nunca | nunca |
| `.env`, Keychain e `segredos/` | nunca | nunca |

"Agente local" fala com o servidor por stdio, mas o modelo ainda roda na nuvem do provedor. A
diferença é que nada fica exposto na internet. Vaga vinda de alerta por email sai só com os campos
da vaga, e telefone ou email de recrutador dentro da descrição é mascarado.

## Condições da sessão do agente

As travas acima só valem se o agente fala com o pleito apenas pelo MCP. Na rodada semanal ele roda
sem pasta, shell, navegador, controle do computador e outros conectores, com memória e uso para
treino desligados. Um agente com acesso ao Mac contorna o MCP (ADR 0027).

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
