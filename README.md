<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo.png">
    <img src="assets/logo-light.png" alt="Hippocampus Memory" width="420">
  </picture>
</p>

# Hippocampus Memory

Memória longa e contexto histórico para agentes de IA, em arquivos Markdown, que qualquer agente pode ler e escrever: de código, de atendimento, pessoal ou comercial. A base não depende de ferramenta, de banco de dados nem de índice vetorial. Basta um agente que leia arquivos e procure texto.

## O problema

- **Cada agente começa do zero.** O que um agente aprendeu num projeto não chega ao agente seguinte.
- **A memória fica presa na ferramenta.** Trocar de agente ou de provedor é perder o histórico.
- **O contexto se perde entre sessões.** Fica espalhado por conversas, e as decisões perdem o motivo.
- **O trabalho não passa de um agente a outro.** Cada um guarda as suas tarefas, e ninguém vê o conjunto.

## O conceito

O Hippocampus Memory trata a memória como um registro datado, e não como uma lista de instruções.

- **O tipo da pergunta define a pasta.** Quem é? O que é verdade? O que foi decidido? Como se faz? O que está em movimento? O que há para fazer? O que aconteceu? Cada pergunta tem um lugar fixo.
- **Quem escreve é o agente.** A pessoa conversa, e o agente transforma a conversa em notas, citando a pessoa literalmente.
- **Origem e data em tudo.** Cada fato diz quem o informou ou como foi constatado, e quando. O que foi dito, o que foi observado e o que foi inferido vêm marcados.
- **Um fato tem um só dono.** Cada fato mora em uma única nota, e as outras apontam para ela.
- **A base é um registro, não uma ordem.** Uma permissão registrada valia para um agente, num contexto. Ela não vale automaticamente para outro.
- **Vários agentes escrevem, e a pessoa dona da base decide.**

As notas são arquivos Markdown comuns. Qualquer pessoa ou programa pode lê-las e corrigi-las, e a base pode ser levada de uma ferramenta para outra sem perder nada.

## A estrutura

```text
.
├── AGENTS.md            o guia: regras, protocolo de sessão e modelos
├── CLAUDE.md            arquivo-ponte que aponta para o guia
├── index.md             porta de entrada: configuração e situação da base
├── handoff.md           o que a próxima sessão precisa saber
├── types.yml            tipos de nota que esta base acrescenta aos do guia (facultativo)
├── entities/            quem é, o que é
│   ├── people/
│   ├── orgs/
│   ├── projects/
│   └── tools/
├── knowledge/           o que é verdade, o que foi decidido, como se faz
│   ├── facts/
│   ├── decisions/
│   ├── procedures/
│   └── preferences/
├── workstreams/         o que está em movimento
│   ├── active/
│   ├── completed/
│   ├── someday/
│   └── tasks/           o que há para fazer, quem faz e em que ponto está
├── timeline/daily/      o que aconteceu em cada dia
├── comms/chat/          o que foi dito em cada conversa
└── server/              o serviço de acesso: REST e MCP, em Python
```

O guia completo está em [`AGENTS.md`](AGENTS.md): princípios, tipos de nota, regras de leitura e escrita, protocolo de sessão e modelos.

## Como os agentes acessam

| Caminho | Para quem | Estado |
|---|---|---|
| Arquivos | Agentes com acesso à pasta, que leem o guia ao abri-la | pronto |
| Serviço de acesso, por REST e MCP | Agentes remotos, que consultam a base por HTTP | pronto |

O serviço de acesso está em `server/`, escrito em Python com FastAPI e FastMCP. Ele é a porta de escrita para os agentes que não têm acesso à pasta: recebe as alterações, aplica as regras do guia e grava cada alteração como um commit, assinado pelo agente que a fez. O mesmo conjunto de operações está disponível por REST e por MCP, para que o agente não dependa de um transporte só.

- **Identidade por token.** Cada agente se identifica por um token, que define o seu papel: dono, curador ou colaborador. Um agente pode criar o token de outro, com um papel inferior ao seu, e revogá-lo. O papel de dono nunca é concedido pelo serviço: só pela configuração.
- **Várias personas por token.** Um agente que atua em várias funções declara em cada nota ou tarefa a `persona` sob a qual está agindo, e a busca e a lista de tarefas filtram por ela. A sessão que age sempre na mesma função declara isso uma vez, no cabeçalho `X-Hippocampus-Persona`, e ele vale como padrão do que ela cria. O token continua sendo a identidade; a persona é declarada pelo próprio agente.
- **Várias sessões por token, uma por projeto.** Cada sessão diz em que projeto está, no cabeçalho `X-Hippocampus-Scope`, e a lista de tarefas, a caixa de entrada e o contexto mostram primeiro o que é daquele projeto e o que não é de projeto nenhum; o resto vem separado, nunca escondido. Uma frente declara os seus caminhos em `repos`, e a tarefa os herda. O cabeçalho encaminha, não autoriza.
- **O loop de trabalho.** A primeira consulta devolve a cada agente as mesmas regras curtas, escritas como um loop de seis passos: orientar-se, planejar, ler, agir, registrar e fechar. O agente registra conforme trabalha, e não só no fim.
- **Tarefas.** Uma tarefa é uma nota, com estado e responsável. O estado só muda pelas operações de tarefa, então um painel pode confiar nele. Um agente entrega a tarefa a outro escrevendo na própria tarefa o que foi feito, o que vem depois e o que bloqueia.
- **Documentos consultados por significado.** Um PDF, uma planilha ou um relatório longo não vira nota: é ingerido ao lado da base, cortado em trechos, e respondido por pergunta em vez de por palavra. O trecho nunca é nota — fica fora do grafo, da busca por palavra e do backup —, e o que vale do documento vira nota escrita por um agente, que aponta para ele. O fornecedor dos vetores é escolhido na configuração: vêm perfis para a Voyage AI e para o formato da OpenAI, que também alcança servidores locais. Sem chave configurada, todo o resto do serviço funciona igual.
- **Backup no GitHub.** O serviço mantém uma cópia da base num repositório remoto, sozinho: envia cada escrita depois de alguns segundos, tenta de novo quando o repositório não responde e nunca resolve um conflito por conta própria.
- **Tipos próprios.** A base declara em `types.yml` os tipos de nota que acrescenta aos do guia, sem mudar o código.

A instalação, a configuração e a referência das operações estão no [README do servidor](server/README.md), em inglês.

## O sistema completo

O Hippocampus Memory é um sistema de memória para agentes, e não só uma pasta de notas:

1. Um servidor MCP, na sua VPS ou hospedado, entrega o mesmo conhecimento a qualquer agente.
2. Um aplicativo de desktop organiza tudo por entidades (pessoas, projetos, decisões) e mostra como o estado de cada uma mudou com o tempo.
3. Git e sessões de agentes entram sozinhos.
4. Quando chega conteúdo novo, um agente propõe o que atualizar, fundir ou marcar como contraditório; você aceita ou desfaz.
5. O sistema revisa as próprias regras com o uso. As notas continuam em Markdown exportável.

| Parte | Estado |
|---|---|
| Servidor, por MCP e REST | pronto, em `server/` |
| Notas em Markdown exportável | pronto: a base é feita só de arquivos |
| Tokens criados por um agente para outro | pronto |
| Tarefas com estado e responsável, entrega entre agentes e consulta para painel | pronto |
| Backup autônomo num repositório do GitHub | pronto |
| Tipos de nota próprios, declarados pela base | pronto |
| Regras revisadas com o uso | em parte: cada regra nasce de um episódio registrado, e o guia já diz como uma regra muda |
| Git e sessões de agentes entrando sozinhos | por construir; o guia já define o que um importador registra |
| Propostas de atualização, fusão e contradição, com aceitar e desfazer | por construir; o guia já define a regra |
| Aplicativo de desktop | por construir |

As regras das partes por construir estão na seção 9 do guia, para que um agente de código possa implementá-las sem reinterpretar o conceito.

## Como começar

1. Copie o repositório.
2. Abra a pasta com um agente. Ele lê o `AGENTS.md` e segue o protocolo de sessão da seção 12.
3. Preencha o `index.md`: quem é o dono da base, em que língua e fuso as notas são escritas, quais agentes escrevem nela e o que não pode entrar.
4. Trabalhe. O agente registra decisões, preferências, frentes, tarefas e o diário conforme o trabalho acontece.

Para usar o serviço de acesso, siga o [README do servidor](server/README.md). As variáveis de ambiente dele estão listadas, com comentários, em [`server/env.example`](server/env.example).

## Estado do projeto

- [x] Guia da base (`AGENTS.md`)
- [x] Estrutura inicial e esqueleto do `index.md`
- [x] Serviço de acesso em Python: REST e MCP, autenticação por agente e verificação das regras
- [x] Tokens de novos agentes criados e revogados por um agente
- [x] Tarefas como notas, entrega de tarefas entre agentes e consulta para painel de tarefas
- [x] Backup autônomo da base num repositório do GitHub
- [ ] Importação automática de sessões de agentes e de eventos do git
- [ ] Propostas de curadoria: atualizar, fundir e marcar contradição, com aceitar e desfazer
- [ ] Aplicativo de desktop, organizado por entidades e com a história de cada uma

## O nome

O hipocampo é a região do cérebro que transforma a memória de curta duração em memória de longa duração. É o que esta base faz com o contexto de trabalho.

---

Guilherme Giorgi · GG.AI Labs
