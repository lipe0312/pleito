# Agente pessoal por MCP ao lado da chave de API

## Status
Aceita com o merge do PR que a cria. Complementa a 0012, que continua valendo.

## Contexto
A escrita do currículo dependia só da OpenAI por chave de API (ADR 0012), com os tiers desligados
até a avaliação (M8). O Filipe já paga ou usa agentes pessoais (Claude, ChatGPT, Muse da Meta) que
falam MCP, têm agendamento próprio e entregam a mensagem onde ele está. O que o pleito tem de
próprio não é o modelo: é a coleta, o funil, os blocos aprovados, o template travado e o validador.

## Decisão
1. O pleito ganha um servidor MCP em `src/mcp_pleito/`. O agente pessoal vira mais uma origem de
   slots, no lugar do tier forte. A chave de API vira opcional; nada do roteador é removido.
2. O agente devolve só o JSON de slots (ADR 0007). Ids, inventário, escape, validador, compilação
   em uma página e versão no banco rodam no servidor, iguais para laço, chat e agente.
3. Coleta e filtro não passam pelo agente. A rotina diária roda no Mac sem IA; o agente recebe a
   fila já filtrada e com pré-nota.
4. O agente não aprova, não envia candidatura, não lê email, não lê segredo e não executa comando.
   Essas ferramentas não existem no servidor. O que o Filipe responde no chat vira um pedido
   reversível; a aprovação acontece no painel, sobre o PDF e o diff gerados pelo servidor (F5.9).
5. O servidor usa um papel de banco próprio, sem grant de `INSERT` em `aprovacao` e `candidatura`.
6. Ordem: primeiro local, por stdio, com o Claude no Mac. Acesso remoto só na ADR 0028.

## Por que o agente externo não passa pela liberação de tier
A ADR 0017 libera um modelo fixo depois de avaliação. Aqui o modelo é escolhido pelo produto do
agente e muda sem aviso, então avaliar uma vez não prova nada. A garantia fica toda no servidor:
o que o validador recusa não vira versão, venha de qual modelo vier. O conjunto adversarial do
F2.4 roda contra as ferramentas, não contra o modelo.

## Exceções declaradas
- **Modelo com ferramenta lendo texto de vaga.** O roteador continua sem ferramenta. O agente tem as
  do servidor MCP, então o texto da vaga pode induzir uma chamada. Por isso toda escrita do agente é
  reversível e nenhuma libera envio.
- **Privacidade no provedor.** A ADR 0019 desliga o cache nas chamadas do pleito. Histórico, memória
  e retenção do agente ficam fora desse controle; M13 a M15 pedem memória e treino desligados.
- **Orçamento.** A reserva antes da chamada (ADR 0017) não alcança o agente. O limite aqui é de
  propostas por vaga e por rodada.

## Limite da garantia
As travas valem para quem fala só pelo MCP. Agente com shell, arquivos, navegador ou controle do
Mac alcança `.env`, Keychain e painel por fora, e outro conector na mesma sessão pode levar dado
embora. A rodada semanal roda sem essas ferramentas (F5.8, M13). Sem isso, a garantia não existe.

## Consequências
- custo de API pode ser zero; o gasto vira a cota do plano do agente
- o texto das vagas e os blocos do currículo passam pelo provedor do agente; contato e conteúdo de
  email nunca passam (`docs/agentes-mcp.md`)
- o chat próprio (F5.3) perde prioridade: o agente cobre o pedido de ajuste
- M7 e M8 só são necessários se o Filipe quiser manter o caminho por chave de API
- dependência nova: SDK oficial `mcp` do Python, decisão registrada no F5.6
