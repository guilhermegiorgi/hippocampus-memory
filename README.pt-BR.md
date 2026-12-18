<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo.png">
    <img src="assets/logo-light.png" alt="Hippocampus Memory" width="420">
  </picture>
</p>

# Hippocampus Memory

[Read in English](README.md)

[![CI](https://github.com/guilhermegiorgi/hippocampus-memory/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/guilhermegiorgi/hippocampus-memory/actions/workflows/ci.yml)

O Hippocampus dá aos agentes de IA uma memória compartilhada em Markdown,
com notas que citam as fontes, passagem de tarefas e histórico no Git.

## Comece com sua própria memória

Copie a [pasta inicial](starter/) para um local privado. Abra a pasta no
Codex CLI ou no Claude Code e peça ao agente para registrar uma preferência.
Abra uma nova sessão na mesma pasta e peça que ele recupere a preferência.

O [guia de primeiros passos](docs/primeiros-passos.md) mostra como criar
sua primeira nota, conectar qualquer um dos dois clientes ao MCP local e
levar a mesma memória para um servidor quando precisar de acesso remoto.
[English guide](docs/getting-started.md).

O [site de documentação](https://guilhermegiorgi.github.io/hippocampus-memory/) explica também como
[hospedar de graça](docs/hospedagem.md) (Oracle Always Free, ou o seu
computador com Cloudflare Tunnel), [conectar cada cliente](docs/conectar-clientes.md)
(Claude, ChatGPT, Gemini, Notion, Codex), usar
[embeddings sem custo](docs/embeddings-sem-custo.md) com o Ollama e
[ler a memória no Obsidian](docs/ler-no-obsidian.md).

## Demonstração de 5 minutos

Com Docker, Git e Bash, rode a demonstração na raiz do repositório:

```sh
bash examples/handoff.sh
```

O script monta a imagem do servidor, copia a base de uma empresa fictícia
para uma pasta temporária e inicia um contêiner. Um agente de operações
lê uma decisão de migração e passa uma tarefa via MCP. Outro agente lê
a tarefa e a conclui. O script mostra os commits dos dois agentes e
remove o ambiente temporário.

A primeira montagem baixa as dependências e a duração varia com a conexão.
Para usar clientes independentes e OAuth, siga o
[roteiro de interoperabilidade](examples/DEMO.md) em inglês.

## Como funciona

- **Notas** são arquivos Markdown com campos por tipo. Links conectam
  projetos, decisões, fontes e outros registros. Uma entrada datada pode
  registrar quem disse ou verificou algo.
- **Agentes** leem e escrevem por REST ou MCP. O token identifica o agente
  e determina seu papel de dono, curador ou colaborador. Clientes MCP
  hospedados podem se conectar por OAuth.
- **Tarefas** são registros Markdown com responsável, estado e histórico
  datado. A passagem de tarefa registra o próximo responsável e o que ele
  precisa fazer. Sessões que compartilham uma identidade podem localizar
  suas tarefas pelo projeto.
- **Git** registra alterações nas notas e tarefas em nome do agente
  autenticado quando habilitado. O servidor pode enviar uma cópia da
  base a um repositório remoto.
- **Busca** inclui texto e navegação por notas relacionadas. A consulta
  opcional a documentos usa embeddings em um armazenamento separado.

Consulte a [referência do servidor](server/README.md) em inglês para manter
uma instância em execução. O [guia da base](AGENTS.md) explica os tipos de
nota e o fluxo de trabalho dos agentes.

## Como se compara

| Projeto | Modelo de memória | Onde se encaixa |
| --- | --- | --- |
| Hippocampus | Notas Markdown com tipos, fontes datadas e commits Git atribuídos aos agentes | Registros compartilhados com papéis definidos, responsáveis por tarefas e passagem de trabalho |
| Mem0 | Memórias extraídas de interações e recuperadas por usuário, agente ou execução | Memória personalizada dentro de um aplicativo. O servidor autogerenciado também oferece chaves de API e auditoria de requisições. [Documentação do Mem0](https://github.com/mem0ai/mem0/blob/main/docs/open-source/setup.mdx) |
| Zep | Contexto gerenciado com grafos de conhecimento temporais, baseados no Graphiti de código aberto | Consultas sobre relações e fatos que mudam com o tempo. [Documentação do Zep](https://help.getzep.com/zep-vs-graphiti) |
| Basic Memory | Notas Markdown locais com relações e busca por MCP. A versão em nuvem inclui colaboração em equipe. | Notas compartilhadas entre assistentes e editores. [Documentação do Basic Memory](https://docs.basicmemory.com/start-here/what-is-basic-memory) |

A comparação descreve os fluxos de trabalho, sem medir a qualidade ou a
velocidade da recuperação de memória.

## Roadmap

Estão previstos um aplicativo de desktop para consultar o histórico,
a importação automática de eventos Git e sessões de agentes e propostas
de fusão ou conciliação de notas que possam ser revisadas antes de aplicar.

## Como contribuir e licença

O resumo do CI inclui o relatório de cobertura dos testes do servidor.

Consulte o [guia de contribuição](CONTRIBUTING.md), a
[política de segurança](SECURITY.md) e o [changelog](CHANGELOG.md) em inglês.
O projeto usa a licença [Apache 2.0](LICENSE).

## Autor

Criado e mantido por Guilherme Giorgi ([guilherme@ggailabs.com](mailto:guilherme@ggailabs.com)).
