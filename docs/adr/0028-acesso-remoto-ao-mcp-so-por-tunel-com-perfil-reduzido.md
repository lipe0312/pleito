# Acesso remoto ao MCP só por túnel, com perfil reduzido

## Status
Proposta. Vira aceita quando o Filipe escolher o túnel no F5.10.

## Contexto
Muse e ChatGPT rodam na nuvem e não alcançam `127.0.0.1`. O conector personalizado do Claude também
sai da nuvem da Anthropic e exige HTTPS público na porta 443, mesmo usado pelo app de desktop. Até
aqui nada do pleito escuta fora de loopback (ADR 0005, 0023), e o Mac é o único servidor (ADR 0014).

## Decisão
1. O painel e o banco continuam só em loopback. Só o processo do MCP remoto, em porta própria,
   recebe tráfego do túnel.
2. O túnel sai do Mac; nenhuma porta é aberta no roteador. Recomendado: Tailscale Funnel, a
   conferir no F5.10 (porta 443, fim do TLS no próprio Mac). Alternativa: Cloudflare Tunnel, que
   exige domínio e termina o TLS no provedor.
3. Toda requisição exige credencial, guardada no Keychain, uma por agente e revogável sozinha.
   Nunca credencial na URL.
4. O perfil remoto é menor que o local: sem PDF completo, sem telefone, email ou endereço, com
   limite de chamadas e de tamanho.
5. Desligado por padrão, com flag no banco. Desligar a flag corta o acesso sem mexer no túnel.
6. Antes de dado real, cada agente é provado com o servidor em modo fictício.

## O que ainda não está provado
- se o Muse chama um conector personalizado dentro de uma tarefa agendada
- se a mensagem da tarefa agendada do Muse chega no WhatsApp ou só no app
- se a conta do ChatGPT do Filipe aceita servidor MCP próprio e ferramenta de escrita

O M14 e o M15 respondem com dado fictício. Se o Muse falhar nos dois primeiros, a rodada semanal
fica no Claude e o Muse vira consulta sob demanda.

## Consequências
- o Mac precisa estar acordado na hora da rodada; o despertar do M3 cobre a janela
- superfície nova exposta à internet, coberta pelas ameaças A16 a A20 de `docs/ameacas.md`
