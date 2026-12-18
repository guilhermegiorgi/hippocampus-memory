---
title: Embeddings sem custo
parent: Português
nav_order: 4
---

# Buscar por significado sem pagar API
{: .no_toc }

Dois recursos do Hippocampus precisam de um serviço de embeddings, que
transforma texto em vetores do seu significado:

- **Documentos:** um PDF, um edital, uma apostila ou um relatório longo é
  ingerido em trechos, e o agente faz perguntas a ele (`search_documents`).
  Documento nunca vira nota; o que vale guardar é escrito numa nota que aponta
  para ele.
- **Notas por significado:** o `find_notes` também acha a nota que responde à
  sua pergunta com outras palavras.

Sem serviço de embeddings, todo o resto funciona, e o `find_notes` busca por
palavra. O serviço não fica preso a uma empresa: o perfil `openai` usa o
formato de pedido que muitos serviços copiam, inclusive os locais.

1. TOC
{:toc}

## Ollama, na sua própria máquina

O [Ollama](https://ollama.com) roda modelos de embedding na CPU, sem chave e
sem custo, e o texto não sai do seu servidor. O `nomic-embed-text` é pequeno
(uns 270 MB) e roda bem numa máquina ARM do Oracle Always Free.

Acrescente-o ao lado do Hippocampus no `compose.yaml`:

```yaml
services:
  hippocampus:
    image: ghcr.io/guilhermegiorgi/hippocampus-memory:latest
    env_file: hippocampus.env
    environment:
      HIPPOCAMPUS_EMBEDDING_PROVIDER: openai
      HIPPOCAMPUS_EMBEDDING_URL: http://ollama:11434/v1/embeddings
      HIPPOCAMPUS_EMBEDDING_MODEL: nomic-embed-text
    volumes:
      - hippocampus:/data
    restart: unless-stopped
  ollama:
    image: ollama/ollama
    volumes:
      - ollama:/root/.ollama
    restart: unless-stopped
volumes:
  hippocampus:
  ollama:
```

Depois baixe o modelo uma vez:

```console
$ docker compose up -d
$ docker compose exec ollama ollama pull nomic-embed-text
```

Não precisa de chave: para um servidor que não pede credencial, só o endereço
basta.

## Gemini, no plano gratuito

A API do Gemini, do Google, tem um plano gratuito para o modelo de embedding,
por um endpoint que copia o formato da OpenAI. Crie uma chave no
[Google AI Studio](https://aistudio.google.com/apikey) e configure:

```bash
HIPPOCAMPUS_EMBEDDING_PROVIDER=openai
HIPPOCAMPUS_EMBEDDING_URL=https://generativelanguage.googleapis.com/v1beta/openai/embeddings
HIPPOCAMPUS_EMBEDDING_MODEL=gemini-embedding-001
HIPPOCAMPUS_EMBEDDING_API_KEY=<sua chave do AI Studio>
```

{: .warning }
> No plano gratuito, o Google pode usar o que você envia para melhorar os
> produtos dele: leia os
> [termos da API do Gemini](https://ai.google.dev/gemini-api/terms) antes de
> mandar algo privado. O plano gratuito também tem limite de uso, que uma
> primeira ingestão grande pode atingir. Esta configuração segue a
> documentação do Google e ainda não foi testada com o Hippocampus.

## Provedores pagos

O `voyage` (o perfil padrão) e o `openai` com o endpoint da própria OpenAI
cobram por token, em geral pouco. Configure `HIPPOCAMPUS_EMBEDDING_PROVIDER` e
`HIPPOCAMPUS_EMBEDDING_API_KEY`.

## Trocar de provedor depois

O vetor de um modelo não diz nada sobre o vetor de outro. Depois de trocar de
provedor ou de modelo, a busca em documentos não devolve nada até os documentos
serem ingeridos de novo, de propósito, e os vetores das notas se refazem
sozinhos. Escolha um antes de ingerir muitos documentos.

## Exemplo: estudar para concurso

1. Peça ao agente que leia o PDF do edital e o ingira:
   *"ingira este edital no Hippocampus como `edital-2027`"*. O agente
   transforma o PDF em texto e chama `ingest_document`.
2. Faça o mesmo com cada apostila.
3. Enquanto estuda, pergunte: *"o que o edital cobra de direito
   administrativo?"*. O agente responde com os trechos e registra o que você
   concluiu em notas ligadas por assunto.

O Hippocampus guarda o que você aprendeu e como os assuntos se ligam. Ele não é
ferramenta de flashcard: para revisão espaçada, uma ferramenta feita para isso,
como o Anki, funciona melhor.
