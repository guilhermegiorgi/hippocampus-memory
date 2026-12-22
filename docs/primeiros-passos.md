---
title: Primeiros passos
parent: Português
nav_order: 1
---

# Sua primeira memória no Hippocampus

[Read in English](getting-started.md)

Você pode começar no próprio PC com o Codex CLI ou o Claude Code que já
usa. A memória fica em uma pasta sua. Para guardar e recuperar a primeira
nota, basta abrir o agente nessa pasta.

## 1. Comece pela pasta

1. No GitHub, abra **Code → Download ZIP** e extraia o arquivo.
2. Copie a pasta `starter` para Documentos e renomeie a cópia para
   **Minha Memória**. Dentro dela devem estar `AGENTS.md`, `CLAUDE.md`
   e `index.md`.
3. Abra seu terminal nessa pasta e execute **um** dos dois comandos,
   de acordo com o agente que você já usa:

   | Agente | Comando |
   | --- | --- |
   | Codex CLI | `codex` |
   | Claude Code | `claude` |

4. Envie este pedido ao agente, usando uma preferência verdadeira sua:

   > Leia o AGENTS.md e o index.md desta pasta. Guarde esta preferência
   > na minha memória: prefiro revisar minhas tarefas na sexta-feira de
   > manhã. No fim, me mostre o caminho da nota que você criou.

5. Abra a nota no explorador de arquivos. Depois, abra uma **nova sessão na
   mesma pasta** e pergunte:

   > Leia a memória desta pasta. Em que dia eu prefiro revisar minhas
   > tarefas? Cite a nota que você encontrou.

A nota fica disponível entre sessões porque é um arquivo Markdown. O
Codex lê `AGENTS.md` e o Claude Code importa o mesmo guia pelo `CLAUDE.md`.
Você pode alternar os dois abrindo a mesma pasta. O agente ainda pode usar
seu serviço de IA para processar o texto que você pede para ele ler.

- Para mudar o nome da base ou usar seu fuso, edite `index.md` ou peça ao
  agente para preencher esses campos com os valores que você informar.
- Para continuar de um trabalho anterior, peça ao agente para consultar a
  pasta. Quando ele estiver aberto em outro projeto, informe o caminho
  da memória e autorize o acesso se o cliente pedir.

## 2. Conecte pelo MCP quando precisar

O MCP permite consultar a memória e usar operações como busca e tarefas
a partir de outro projeto, enquanto o servidor local estiver rodando.
Aponte o servidor para a mesma pasta da etapa 1.

Os comandos abaixo usam Bash e servem no Linux, no macOS e no Windows
com WSL. No WSL, rode servidor e agente no mesmo ambiente. Tenha Python
3.11 ou mais recente e [uv](https://docs.astral.sh/uv/) instalados.

### Terminal 1 · Inicie o servidor

No exemplo, o código extraído está em `~/Downloads/hippocampus-memory-main`
e sua memória está em `~/Documents/Minha Memória`. Ajuste os dois
caminhos para o seu computador.

```bash
hippo_source="$HOME/Downloads/hippocampus-memory-main"
export HIPPOCAMPUS_BASE="$HOME/Documents/Minha Memória"

hippo_config="$HOME/.config/hippocampus-local"
mkdir -p -m 700 "$hippo_config"
export HIPPOCAMPUS_AGENTS_FILE="$hippo_config/agents.json"
export HIPPOCAMPUS_REQUIRE_AUTH=true
export HIPPOCAMPUS_HOST=127.0.0.1

if [ ! -e "$HIPPOCAMPUS_AGENTS_FILE" ]; then
  hippo_token="$(uv run --project "$hippo_source/server" --frozen hippocampus token)" &&
    (umask 077; printf '[{"agent":"local-owner","role":"owner","token":"%s"}]\n' \
      "$hippo_token" > "$HIPPOCAMPUS_AGENTS_FILE")
  unset hippo_token
fi

uv run --project "$hippo_source/server" --frozen hippocampus serve
```

A primeira execução instala as dependências. Deixe esse terminal aberto.
Para confirmar que o servidor está ativo, abra
[`http://127.0.0.1:8000/health`](http://127.0.0.1:8000/health) no navegador.
Para parar o servidor, pressione **Ctrl+C** nesse terminal.

### Terminal 2 · Conecte seu agente

Carregue a credencial a partir do arquivo local. Repita este bloco em
cada novo terminal antes de abrir o agente. O valor fica fora do
histórico de comandos e dos arquivos da memória.

```bash
HIPPOCAMPUS_LOCAL_TOKEN="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))[0]["token"])' \
  "$HOME/.config/hippocampus-local/agents.json")"
export HIPPOCAMPUS_LOCAL_TOKEN
```

**Codex CLI.** Cadastre o servidor uma vez. O comando guarda o nome da
variável no arquivo de configuração do Codex.

```bash
codex mcp add hippocampus-local --url http://127.0.0.1:8000/mcp \
  --bearer-token-env-var HIPPOCAMPUS_LOCAL_TOKEN
codex mcp get hippocampus-local
codex
```

**Claude Code.** Na pasta do projeto a partir da qual você quer acessar a
memória, crie o arquivo `.mcp.json` com o conteúdo abaixo. Se ele já existir,
acrescente apenas a entrada `hippocampus-local` dentro de `mcpServers`.
Abra o Claude Code no terminal onde você carregou a variável e autorize a
conexão local se for solicitada.

```json
{
  "mcpServers": {
    "hippocampus-local": {
      "type": "http",
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {
        "Authorization": "Bearer ${HIPPOCAMPUS_LOCAL_TOKEN}"
      }
    }
  }
}
```

Nos dois clientes, abra `/mcp` para conferir a conexão. Depois, peça:

> Use o MCP hippocampus-local para encontrar minha preferência sobre
> quando revisar as tarefas. Diga qual nota você leu.

Se o cliente listar o servidor mas falhar ao conectar, confirme o
`/health`, verifique se o endereço do MCP termina em `/mcp` e inicie
uma nova sessão pelo terminal que carregou a variável. Resposta `401`
indica que a credencial está ausente ou incorreta.

Se a sua base já tem uma nota de projeto ou frente, tente **“Onde paramos
neste projeto? Use o Hippocampus e cite as notas.”** A consulta mostra o
estado recente das frentes, as tarefas em aberto e as decisões, com
referências às notas de origem.

## 3. Leve a mesma memória para um servidor

Quando quiser acessar a memória com o PC desligado ou a partir de outros
dispositivos, leve a pasta para uma máquina que fique ligada.

1. Feche as sessões que escrevem na base e faça uma cópia da pasta.
   Se ela já usa Git, inclua a pasta oculta `.git` para preservar o histórico.
2. Instale o Hippocampus no destino pelo
   [guia de deploy](https://github.com/guilhermegiorgi/hippocampus-memory/blob/main/server/README.md#deploying-on-a-server). No Docker,
   coloque a cópia em `/data/base` no volume persistente. Mantenha a
   autenticação ativa e configure as credenciais fora dessa pasta.
3. Configure um endereço HTTPS para acesso remoto. Troque o endereço
   local nos clientes pelo novo `https://seu-dominio/mcp`, usando a
   credencial da instalação nova. Para conectores hospedados que exigem
   OAuth, siga a [configuração de OAuth](https://github.com/guilhermegiorgi/hippocampus-memory/blob/main/server/README.md#connecting-a-hosted-mcp-client-oauth).
4. Busque de novo a primeira preferência pelo MCP remoto. Depois de
   conferir a nota, use o servidor como destino das novas gravações e
   guarde a cópia local como backup dessa migração.

Se você já usava tarefas no servidor local, elas acompanham as notas.
Inbox, cadastros de agentes, OAuth e documentos ingeridos têm armazenamentos
próprios. Consulte o [guia do servidor](https://github.com/guilhermegiorgi/hippocampus-memory/blob/main/server/README.md) para transferir
esses dados quando eles fizerem parte da sua instalação.

Referências dos clientes:
[Codex e AGENTS.md](https://developers.openai.com/codex/guides/agents-md),
[Codex MCP](https://developers.openai.com/codex/mcp),
[Claude Code e memória](https://code.claude.com/docs/en/memory),
[Claude Code MCP](https://code.claude.com/docs/en/mcp).
