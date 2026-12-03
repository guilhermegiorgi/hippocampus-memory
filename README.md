# Hippocampus Memory

Memória longa e contexto histórico para agentes de IA, em arquivos Markdown, que qualquer agente pode ler e escrever: de código, de atendimento, pessoal ou comercial. A base não depende de ferramenta, de banco de dados nem de índice vetorial. Basta um agente que leia arquivos e procure texto.

## O problema

- **Cada agente começa do zero.** O que um agente aprendeu num projeto não chega ao agente seguinte.
- **A memória fica presa na ferramenta.** Trocar de agente ou de provedor é perder o histórico.
- **O contexto se perde entre sessões.** Fica espalhado por conversas, e as decisões perdem o motivo.

## O conceito

O Hippocampus Memory trata a memória como um registro datado, e não como uma lista de instruções.

- **O tipo da pergunta define a pasta.** Quem é? O que é verdade? O que foi decidido? Como se faz? O que está em movimento? O que aconteceu? Cada pergunta tem um lugar fixo.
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
│   └── someday/
├── timeline/daily/      o que aconteceu em cada dia
└── comms/chat/          o que foi dito em cada conversa
```

O guia completo está em [`AGENTS.md`](AGENTS.md): princípios, tipos de nota, regras de leitura e escrita, protocolo de sessão e modelos.

## Como os agentes acessam

| Caminho | Para quem | Estado |
|---|---|---|
| Arquivos | Agentes com acesso à pasta, que leem o guia ao abri-la | pronto |
| Serviço de acesso, por REST e MCP | Agentes remotos, que consultam a base por HTTP | próximo passo |

O serviço de acesso será escrito em Python, com FastAPI e FastMCP. Ele será a única porta de escrita da base: recebe as alterações dos agentes, aplica as regras do guia e grava cada alteração como um commit. Vai oferecer três grupos de operações: consultar (contexto, busca, leitura, links e linha do tempo), registrar (item datado, nota e handoff) e verificar (links quebrados e frontmatter incompleto).

## Como começar

1. Copie o repositório.
2. Abra a pasta com um agente. Ele lê o `AGENTS.md` e segue o protocolo de sessão da seção 12.
3. Preencha o `index.md`: quem é o dono da base, em que língua e fuso as notas são escritas, quais agentes escrevem nela e o que não pode entrar.
4. Trabalhe. O agente registra decisões, preferências, frentes e o diário conforme o trabalho acontece.

## Estado do projeto

- [x] Guia da base (`AGENTS.md`)
- [x] Estrutura inicial e esqueleto do `index.md`
- [ ] Serviço de acesso em Python: REST e MCP, autenticação por agente e verificação das regras
- [ ] Rotina de curadoria

## O nome

O hipocampo é a região do cérebro que transforma a memória de curta duração em memória de longa duração. É o que esta base faz com o contexto de trabalho.

---

Guilherme Giorgi · GG.AI Labs
