---
title: Hosting for free
parent: English
nav_order: 2
---

# Hosting Hippocampus for free
{: .no_toc }

On your own computer, Hippocampus needs no server at all: agents read and
write the folder. You need a server when you want the same memory from your
phone, from a hosted AI such as claude.ai or ChatGPT, or from another machine.
This page shows the ways to do that without paying for a VPS.

1. TOC
{:toc}

## What the service needs from a host

| Need | Why |
|---|---|
| **A process that stays up** | MCP clients connect over HTTP and give up when the server takes a minute to wake. Hosts that put a service to sleep when idle break them. |
| **A disk that lasts**, mounted at `/data` | The base (a Git repository), the agents created through the service, the inbox, the feed of changes, the OAuth grants and the documents ingested for search live there. |
| **A public HTTPS address** | Hosted clients reach the service over the internet, and the token travels in every request. |

It is light: one Python process, a few hundred megabytes of memory, a disk the
size of your notes.

## The image

From version 0.6.0 on, every release is published for x86 and ARM machines:

```console
$ docker pull ghcr.io/guilhermegiorgi/hippocampus-memory:latest
```

`latest` is the last release, `0.6` follows its patch releases, and `main` is
the main branch. You can also build it yourself from the repository:
`docker build -f server/Dockerfile -t hippocampus-memory .`

## The settings, in one file

Every option below runs the same container with the same file of settings.
Keep it out of Git: it holds tokens.

```bash
# hippocampus.env
# The first agent, you. Print a token with:
#   docker run --rm ghcr.io/guilhermegiorgi/hippocampus-memory hippocampus token
HIPPOCAMPUS_AGENTS=[{"agent": "me", "role": "owner", "token": "hc_..."}]

# The public address, for clients that connect through OAuth (ChatGPT, Gemini).
HIPPOCAMPUS_PUBLIC_URL=https://memory.example.com

# Backup to a private GitHub repository (recommended).
HIPPOCAMPUS_BACKUP_REMOTE=https://github.com/you/my-memory.git
HIPPOCAMPUS_BACKUP_TOKEN=github_pat_...
```

For the backup, create an **empty private repository** and a
[fine-grained token](https://github.com/settings/personal-access-tokens/new)
limited to that repository, with **Contents: read and write**. Every list of
variables is in
[`server/env.example`](https://github.com/guilhermegiorgi/hippocampus-memory/blob/main/server/env.example).

## Option 1: Oracle Cloud Always Free (recommended)

Oracle gives an ARM virtual machine that does not expire, with a public IP and
up to 200 GB of disk. It is more than Hippocampus needs.

{: .warning }
> Oracle reportedly halved the Always Free ARM allowance in August 2026, from
> 4 OCPUs and 24 GB of memory to 2 OCPUs and 12 GB. Either is enough for
> Hippocampus. Check the current numbers on the *Limits* page of your console,
> and keep your instances inside them: instances above the limit have been
> reported disabled. Oracle may also reclaim Always Free instances it considers
> idle.

1. Create an account at [cloud.oracle.com/free](https://cloud.oracle.com/free).
   A card is asked for to verify identity.
2. Create an instance with the shape **VM.Standard.A1.Flex** (ARM), 1 OCPU and
   6 GB of memory, and an Ubuntu image. Keep the SSH key it gives you.
3. Open ports 80 and 443: in the **security list** of the instance's subnet, add
   ingress rules for TCP 80 and 443. Oracle's Ubuntu images also block them in
   the machine's own firewall:

   ```console
   $ sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
   $ sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
   $ sudo netfilter-persistent save
   ```

4. Point a name of your domain (for example `memory.example.com`) to the public
   IP of the instance, with an `A` record.
5. Install Docker (`curl -fsSL https://get.docker.com | sh`), put
   `hippocampus.env` in a folder, and next to it this `compose.yaml`. Caddy gets
   the HTTPS certificate by itself:

   ```yaml
   services:
     hippocampus:
       image: ghcr.io/guilhermegiorgi/hippocampus-memory:latest
       env_file: hippocampus.env
       volumes:
         - hippocampus:/data
       restart: unless-stopped
     caddy:
       image: caddy:2
       command: caddy reverse-proxy --from memory.example.com --to hippocampus:8000
       ports:
         - "80:80"
         - "443:443"
       volumes:
         - caddy:/data
       restart: unless-stopped
   volumes:
     hippocampus:
     caddy:
   ```

6. `docker compose up -d`, then open `https://memory.example.com/health`.

A panel such as EasyPanel or Coolify on the same machine works too: one app
from the image, a volume at `/data`, port `8000`, and the variables of
`hippocampus.env`.

## Option 2: your own computer, with Cloudflare Tunnel

A computer that stays on at home (a desktop, a mini PC, a Raspberry Pi) can
serve Hippocampus to the internet with no open port on the router. Cloudflare
Tunnel is free; it needs a domain whose DNS is on Cloudflare.

1. In the Cloudflare dashboard, open **Zero Trust → Networks → Tunnels**, create
   a tunnel and copy its token.
2. Add a **public hostname** to the tunnel, for example `memory.example.com`,
   pointing to the service `http://hippocampus:8000`.
3. Run both containers:

   ```yaml
   services:
     hippocampus:
       image: ghcr.io/guilhermegiorgi/hippocampus-memory:latest
       env_file: hippocampus.env
       volumes:
         - hippocampus:/data
       restart: unless-stopped
     tunnel:
       image: cloudflare/cloudflared:latest
       command: tunnel run
       environment:
         TUNNEL_TOKEN: ${TUNNEL_TOKEN}
       restart: unless-stopped
   volumes:
     hippocampus:
   ```

   with `TUNNEL_TOKEN` in a `.env` file next to it.

The memory is reachable only while the computer is on. Without a domain of your
own, [Tailscale Funnel](https://tailscale.com/kb/1223/funnel) is an alternative.

## Option 3: Google Cloud, e2-micro

Google's free tier includes one `e2-micro` machine (1 GB of memory, 30 GB of
disk) in some US regions. It runs Hippocampus with the same `compose.yaml` as
option 1. A card is asked for.

## Hosts that do not fit as they are

Free plans of platforms such as Render, Koyeb or Hugging Face Spaces put the
service to sleep when idle, or give no disk that lasts.

Since 0.6.0, a service that starts with a backup remote and an empty base
folder **brings the base back from GitHub**, history included. So the notes and
tasks survive such a host. What is not in Git does not: the agents created
through the service, the inbox, the feed of changes, the OAuth grants and the
ingested documents start empty after every restart. Declare your agents in
`HIPPOCAMPUS_AGENTS` there, and expect clients to time out while the service
wakes. It works as a spare, not as a home.

## The backup, and bringing the base back

With `HIPPOCAMPUS_BACKUP_REMOTE` set, every change is pushed to the repository
a few seconds after it is written, and what someone changed on GitHub comes
back to the base. A conflict is never settled by itself; it waits for you.

To move to another machine, or after a lost disk, start the service with the
same variables and an empty volume: it clones the base and goes on. By hand:

```console
$ hippocampus backup restore --base ~/my-memory
```

Back up the data folder too if you rely on agents created through the
service, on the inbox or on ingested documents.

## Before you share the address

- Keep authentication on (the default). Every request carries a token.
- Give each AI its own agent, as a collaborator: then every note says which one
  wrote it, and one can be revoked without touching the others.
- Set `HIPPOCAMPUS_PUBLIC_URL` only when a client needs OAuth; the consent page
  is served from it.
