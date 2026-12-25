---
title: Conectar os clientes
parent: Português
nav_order: 3
---

# Conectar as suas IAs
{: .no_toc }

Todo cliente chega no mesmo endereço, `https://<seu endereço>/mcp`, e prova
quem é de um de dois jeitos: um **token num cabeçalho**, ou **OAuth**, para os
clientes em que não dá para digitar um cabeçalho. Nos dois casos o cliente
recebe a identidade de um agente da base.

1. TOC
{:toc}

## Um agente para cada IA

Dê a cada IA um agente próprio, como colaborador. Assim cada nota e cada
commit do Git dizem quem escreveu, e dá para revogar um sem mexer nos outros.

- Peça a um agente que já tem o token de dono: *"crie um agente colaborador
  chamado `notion`"*. Ele chama `create_agent`, e o token aparece uma vez só.
- Ou gere um token com `hippocampus token` e acrescente o agente em
  `HIPPOCAMPUS_AGENTS`: `{"agent": "notion", "role": "collaborator", "token": "hc_..."}`.

Para OAuth, configure `HIPPOCAMPUS_PUBLIC_URL` com o endereço do serviço
(https, sem caminho). A página de consentimento pede então **o token do agente**
que o cliente vai ser.

## Resumo

| Cliente | Como conecta | Observações |
|---|---|---|
| Claude Code | Cabeçalho | Linha de comando, qualquer plano. |
| Codex CLI | Cabeçalho, a partir de uma variável de ambiente | Linha de comando. |
| Claude (claude.ai, apps de desktop e celular) | Cabeçalho ou OAuth | Conector personalizado. O plano Free permite um. |
| ChatGPT | OAuth | Servidor MCP personalizado, na web. Planos conforme a OpenAI. |
| Gemini | OAuth | Testado com o app do Gemini. |
| Notion AI | Servidor MCP personalizado | Planos Business e Enterprise, liberado por um admin. |
| Qualquer outro | REST com cabeçalho | Referência interativa em `/docs` no seu servidor. |

## Claude Code

```console
$ claude mcp add --transport http hippocampus https://memoria.exemplo.com.br/mcp \
    --header "Authorization: Bearer hc_..."
```

## Codex CLI

```console
$ export HIPPOCAMPUS_TOKEN=hc_...
$ codex mcp add hippocampus --url https://memoria.exemplo.com.br/mcp \
    --bearer-token-env-var HIPPOCAMPUS_TOKEN
```

## Claude: claude.ai e os apps

No Claude, abra **Customize → Connectors → Add custom connector**:

1. URL: `https://memoria.exemplo.com.br/mcp`. O Claude só conecta na porta
   HTTPS padrão.
2. Autenticação: acrescente um **request header** `Authorization` com o valor
   `Bearer hc_...`. Com `HIPPOCAMPUS_PUBLIC_URL` configurado, o Claude pode
   detectar o OAuth no lugar.
3. **Add** e depois **Connect**.

O conector acompanha a sua conta nos apps de desktop e de celular. Fonte:
[central de ajuda do Claude](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp).

## ChatGPT

O ChatGPT acrescenta um servidor MCP personalizado na web, com OAuth.
Configure `HIPPOCAMPUS_PUBLIC_URL`, acrescente o servidor com o endereço
`https://memoria.exemplo.com.br/mcp` e aprove a conexão na página de
consentimento com o token do agente que o ChatGPT vai ser. Quais planos têm o
recurso, e onde fica o botão, já mudou mais de uma vez: veja o
[guia da OpenAI](https://developers.openai.com/api/docs/guides/developer-mode).

{: .nota }
> O OAuth do Hippocampus segue a especificação do MCP e funciona com o app do
> Gemini. Com o ChatGPT ainda não foi testado.

## Gemini

O Gemini só acrescenta servidor MCP remoto por OAuth. Configure
`HIPPOCAMPUS_PUBLIC_URL` e passe ao Gemini o endereço de `/mcp`. O Gemini
Enterprise pede um client id e um secret fixos: a
[referência do servidor](https://github.com/guilhermegiorgi/hippocampus-memory/blob/main/server/README.md#connecting-a-hosted-mcp-client-oauth)
explica como obter.

## Notion AI

Nos planos Business e Enterprise, o Notion AI pode usar um servidor MCP
personalizado, depois que um admin libera servidores personalizados no
workspace:

- **Notion Agent:** no chat, **All sources → MCP servers → Add MCP server**.
- **Custom Agents:** no agente, **Tools & Access → Add connection → Custom
  MCP server**. Cada Custom Agent precisa da sua própria conexão.

Passe o endereço de `/mcp` e, se o Notion pedir, o cabeçalho
`Authorization: Bearer hc_...`, ou configure `HIPPOCAMPUS_PUBLIC_URL` para
OAuth. O Notion passa então a gravar na base decisões, pesquisas e notas de
estudo quando você pede, ou quando o gatilho de um Custom Agent dispara. Ele
não copia as suas páginas sozinho.

Isso também resolve a migração: em vez de exportar tudo, peça ao agente do
Notion que leia as páginas de um assunto e grave no Hippocampus só o que ainda
vale. Fonte:
[central de ajuda do Notion](https://www.notion.com/help/connect-mcp-servers-to-your-notion-agent).

{: .nota }
> Ainda não testado com o Hippocampus. Conte como foi numa
> [issue](https://github.com/guilhermegiorgi/hippocampus-memory/issues).

## O que dizer à IA

Depois de conectado, o cliente deve chamar `get_context` primeiro: ele devolve
as regras da base, as tarefas daquele agente e a frente da tarefa. Uma
instrução curta para as instruções personalizadas de qualquer cliente:

> Você tem uma memória de longo prazo no servidor MCP Hippocampus. No começo de
> qualquer trabalho de mais de um passo, chame `get_context` com o assunto, e
> procure com `find_notes` antes de me perguntar algo que pode já estar
> registrado. Registre decisões, entregas e o que aprendeu à medida que
> acontecem, com a data e a origem, seguindo as regras que o `get_context`
> devolve. Cada vez que a situação do trabalho mudar, chame `update_state` na
> frente dele. Não espere eu pedir nem a sessão terminar.

O bloco completo para um agente novo está na
[seção 17 do guia](https://github.com/guilhermegiorgi/hippocampus-memory/blob/main/AGENTS.md#17-instru%C3%A7%C3%A3o-para-o-agente-novo).

## Lembretes durante o trabalho (Claude Code e Codex)

Uma instrução é fácil de esquecer no meio de uma tarefa longa. Os dois clientes
rodam hooks, e [`examples/hooks/follow.py`](https://github.com/guilhermegiorgi/hippocampus-memory/blob/main/examples/hooks/follow.py)
é um que percebe o trabalho que ninguém registrou. A cada três commits sem
registro, ele lembra o agente. Quando um turno termina com commits ou muitas
edições sem registro, ou com um State que o serviço disse estar vencido, ele
pede ao agente, uma vez, que resolva isso antes. Só precisa de Python 3: não usa
token nem conexão.

Copie o arquivo para uma pasta sua, como `~/.config/hippocampus/`, e acrescente
aos hooks que você já tem:

- **Claude Code**, em `~/.claude/settings.json`:

  ```json
  {
    "hooks": {
      "PostToolUse": [
        {
          "matcher": "Bash|Edit|Write|MultiEdit|NotebookEdit|mcp__hippocampus__.*",
          "hooks": [
            {
              "type": "command",
              "command": "python3 \"$HOME/.config/hippocampus/follow.py\"",
              "timeout": 5
            }
          ]
        }
      ],
      "Stop": [
        {
          "hooks": [
            {
              "type": "command",
              "command": "python3 \"$HOME/.config/hippocampus/follow.py\"",
              "timeout": 5
            }
          ]
        }
      ]
    }
  }
  ```

- **Codex**, em `~/.codex/hooks.json`: o mesmo bloco, com o matcher
  `Bash|apply_patch|mcp__hippocampus__.*`. Depois abra o Codex e aprove o hook
  em `/hooks`: ele não roda antes disso.

O matcher espera que o servidor se chame `hippocampus` no cliente. Um script que
roda um agente e lê a última mensagem dele pode desligar o hook com
`HIPPOCAMPUS_HOOK=off`; o `claude -p` já fica de fora.
