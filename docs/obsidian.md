---
title: Reading in Obsidian
parent: English
nav_order: 5
---

# Reading the memory in Obsidian
{: .no_toc }

The backup repository is a folder of Markdown notes linked by `[[id]]`, and the
`id` of a note is its file name. That is exactly what
[Obsidian](https://obsidian.md) reads: open a clone of the backup as a vault
and you get the notes, the links, the graph and the search, on the desktop and
on the phone, with no code.

1. TOC
{:toc}

## Read, and let the agents write

Treat the vault as a window on the memory. The agents write through the
service, which checks every write against the rules of the base and signs it
with the agent's name. Reading in Obsidian changes nothing.

You can correct a note by hand: the service commits edits made in the files
and merges what changes on GitHub. If you and an agent change the same lines,
the backup stops with the state `conflict` until a person decides which
version stays. Small corrections are fine; heavy editing belongs in a
conversation with an agent.

## On the desktop

1. Clone the backup repository:

   ```console
   $ git clone https://github.com/you/my-memory.git
   ```

2. In Obsidian, **Open folder as vault** and pick the clone.
3. Install the community plugin **Git** and set it to **pull on startup** and
   to pull every few minutes. Turn off automatic commit and push.

Obsidian also reads the `aliases` of each note, so a link or a search by a
nickname finds the note.

## On the phone

The same **Git** plugin runs on Obsidian mobile, with a token instead of the
credentials of the system: a
[fine-grained token](https://github.com/settings/personal-access-tokens/new)
limited to the backup repository with **Contents: read-only** is enough to read.
The plugin's own documentation calls mobile support limited, and a large base
takes a while on the first clone. On iOS, cloning with an app such as Working
Copy and opening that folder in Obsidian is another way.

## What you will not see

The vault holds what is in Git: notes, tasks, the timeline and the guide. The
inbox between agents, the feed of changes and the documents ingested for
search live beside the base, not in it, and are read through the service.
