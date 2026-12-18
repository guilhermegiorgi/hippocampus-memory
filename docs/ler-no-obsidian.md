---
title: Ler no Obsidian
parent: Português
nav_order: 5
---

# Ler a memória no Obsidian
{: .no_toc }

O repositório de backup é uma pasta de notas em Markdown ligadas por `[[id]]`,
e o `id` de cada nota é o nome do arquivo. É exatamente o que o
[Obsidian](https://obsidian.md) lê: abra um clone do backup como cofre e você
tem as notas, os links, o grafo e a busca, no computador e no celular, sem
escrever código.

1. TOC
{:toc}

## Ler, e deixar os agentes escreverem

Trate o cofre como uma janela para a memória. Os agentes escrevem pelo
serviço, que confere cada gravação com as regras da base e assina com o nome
do agente. Ler no Obsidian não muda nada.

Dá para corrigir uma nota à mão: o serviço registra as edições feitas nos
arquivos e junta o que muda no GitHub. Se você e um agente mudarem as mesmas
linhas, o backup para no estado `conflict` até uma pessoa decidir qual versão
fica. Correções pequenas tudo bem; edição pesada é melhor numa conversa com um
agente.

## No computador

1. Clone o repositório de backup:

   ```console
   $ git clone https://github.com/voce/minha-memoria.git
   ```

2. No Obsidian, **Open folder as vault** e escolha o clone.
3. Instale o plugin da comunidade **Git** e configure para **puxar ao abrir** e
   a cada poucos minutos. Desligue o commit e o push automáticos.

O Obsidian também lê os `aliases` de cada nota, então um link ou uma busca por
um apelido encontram a nota.

## No celular

O mesmo plugin **Git** roda no Obsidian do celular, com um token no lugar das
credenciais do sistema: um
[token fine-grained](https://github.com/settings/personal-access-tokens/new)
só para o repositório de backup, com **Contents: read-only**, basta para ler.
A documentação do próprio plugin diz que o suporte no celular é limitado, e
uma base grande demora no primeiro clone. No iOS, clonar com um app como o
Working Copy e abrir essa pasta no Obsidian é outro caminho.

## O que você não vai ver

O cofre tem o que está no Git: notas, tarefas, o diário e o guia. A caixa de
entrada entre agentes, o feed de mudanças e os documentos ingeridos para busca
ficam ao lado da base, não dentro dela, e são lidos pelo serviço.
