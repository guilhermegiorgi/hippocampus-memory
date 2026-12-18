---
title: Free embeddings
parent: English
nav_order: 4
---

# Searching by meaning without paying for an API
{: .no_toc }

Two features of Hippocampus need an embedding service, which turns text into
vectors of its meaning:

- **Documents:** a PDF, a syllabus, a handout or a long report is ingested in
  chunks, and an agent asks it questions (`search_documents`). Documents never
  become notes; what is worth keeping is written as a note that points at them.
- **Notes by meaning:** `find_notes` also finds a note that answers your
  question in other words.

Without an embedding service everything else works, and `find_notes` searches
by words. The service is not tied to one company: the `openai` profile speaks
the request shape that many services copy, local ones included.

1. TOC
{:toc}

## Ollama, on your own machine

[Ollama](https://ollama.com) runs embedding models on the CPU, with no key and
no cost, and the text never leaves your server. `nomic-embed-text` is small
(about 270 MB) and runs fine on an Oracle Always Free ARM machine.

Add it next to Hippocampus in `compose.yaml`:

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

Then download the model once:

```console
$ docker compose up -d
$ docker compose exec ollama ollama pull nomic-embed-text
```

No key is needed: an address on its own is enough for a server that asks for
none.

## Gemini, with the free tier

Google's Gemini API has a free tier for its embedding model, through an
endpoint that copies OpenAI's shape. Create a key in
[Google AI Studio](https://aistudio.google.com/apikey) and set:

```bash
HIPPOCAMPUS_EMBEDDING_PROVIDER=openai
HIPPOCAMPUS_EMBEDDING_URL=https://generativelanguage.googleapis.com/v1beta/openai/embeddings
HIPPOCAMPUS_EMBEDDING_MODEL=gemini-embedding-001
HIPPOCAMPUS_EMBEDDING_API_KEY=<your AI Studio key>
```

{: .warning }
> On the free tier, Google may use what you send to improve its products: read
> the [Gemini API terms](https://ai.google.dev/gemini-api/terms) before sending
> anything private. The free tier also has rate limits, which a large first
> ingestion can hit. This setup follows Google's documentation and has not been
> tested with Hippocampus yet.

## Paid providers

`voyage` (the default profile) and `openai` with OpenAI's own endpoint cost
money per token, usually little. Set `HIPPOCAMPUS_EMBEDDING_PROVIDER` and
`HIPPOCAMPUS_EMBEDDING_API_KEY`.

## Changing provider later

A vector of one model says nothing about a vector of another. After a change
of provider or model, document search returns nothing until the documents are
ingested again, on purpose, and the vectors of the notes are rebuilt on their
own. Pick one before ingesting many documents.

## Example: studying for an exam

1. Ask your agent to read the syllabus PDF and ingest it:
   *"ingest this syllabus into Hippocampus as `syllabus-2027`"*. The agent turns
   the PDF into text and calls `ingest_document`.
2. Do the same with each handout.
3. While studying, ask: *"what does the syllabus say about administrative
   law?"*. The agent answers with the passages, and records what you
   concluded as notes linked by subject.

Hippocampus keeps what you learned and how the subjects connect. It is not a
flashcard tool: for spaced repetition, a tool made for it, such as Anki, works
better.
