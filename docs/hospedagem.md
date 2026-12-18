---
title: Hospedar de graça
parent: Português
nav_order: 2
---

# Hospedar o Hippocampus de graça
{: .no_toc }

No seu computador, o Hippocampus nem precisa de servidor: os agentes leem e
escrevem a pasta. O servidor entra quando você quer a mesma memória no
celular, numa IA hospedada como o claude.ai ou o ChatGPT, ou em outra máquina.
Esta página mostra como fazer isso sem pagar VPS.

1. TOC
{:toc}

## O que o serviço precisa do host

| Precisa | Por quê |
|---|---|
| **Um processo que fica ligado** | Os clientes MCP conectam por HTTP e desistem quando o servidor demora um minuto para acordar. Host que põe o serviço para dormir quando ninguém usa quebra a conexão. |
| **Um disco que não se apaga**, montado em `/data` | Ali ficam a base (um repositório Git), os agentes criados pelo serviço, a caixa de entrada, o feed de mudanças, as autorizações OAuth e os documentos ingeridos para busca. |
| **Um endereço HTTPS público** | Os clientes hospedados chegam pela internet, e o token vai em cada pedido. |

É leve: um processo Python, algumas centenas de megabytes de memória e um disco
do tamanho das suas notas.

## A imagem

A partir da versão 0.6.0, cada versão é publicada para máquinas x86 e ARM:

```console
$ docker pull ghcr.io/guilhermegiorgi/hippocampus-memory:latest
```

`latest` é a última versão, `0.6` acompanha as correções dela e `main` é o
ramo principal. Também dá para compilar a partir do repositório:
`docker build -f server/Dockerfile -t hippocampus-memory .`

## As configurações, num arquivo só

Todas as opções abaixo rodam o mesmo contêiner com o mesmo arquivo de
configuração. Deixe-o fora do Git: ele guarda tokens.

```bash
# hippocampus.env
# O primeiro agente, você. Gere um token com:
#   docker run --rm ghcr.io/guilhermegiorgi/hippocampus-memory hippocampus token
HIPPOCAMPUS_AGENTS=[{"agent": "eu", "role": "owner", "token": "hc_..."}]

# O endereço público, para clientes que conectam por OAuth (ChatGPT, Gemini).
HIPPOCAMPUS_PUBLIC_URL=https://memoria.exemplo.com.br

# Backup num repositório privado do GitHub (recomendado).
HIPPOCAMPUS_BACKUP_REMOTE=https://github.com/voce/minha-memoria.git
HIPPOCAMPUS_BACKUP_TOKEN=github_pat_...
```

Para o backup, crie um **repositório privado vazio** e um
[token fine-grained](https://github.com/settings/personal-access-tokens/new)
só para esse repositório, com **Contents: read and write**. A lista completa
das variáveis está em
[`server/env.example`](https://github.com/guilhermegiorgi/hippocampus-memory/blob/main/server/env.example).

## Opção 1: Oracle Cloud Always Free (recomendada)

A Oracle dá uma máquina virtual ARM que não expira, com IP público e até
200 GB de disco. É mais do que o Hippocampus precisa.

{: .warning }
> Há relatos de que a Oracle cortou pela metade a cota ARM do Always Free em
> agosto de 2026: de 4 OCPUs e 24 GB de memória para 2 OCPUs e 12 GB. As duas
> bastam para o Hippocampus. Confira os números atuais na página *Limits* do seu
> console e mantenha as instâncias dentro deles: há relatos de instâncias acima
> do limite desativadas. A Oracle também pode recolher instâncias Always Free
> que considera ociosas.

1. Crie a conta em [cloud.oracle.com/free](https://cloud.oracle.com/free).
   Ela pede cartão para confirmar a identidade.
2. Crie uma instância com o shape **VM.Standard.A1.Flex** (ARM), 1 OCPU e 6 GB
   de memória, e uma imagem Ubuntu. Guarde a chave SSH que ela gera.
3. Abra as portas 80 e 443: na **security list** da sub-rede da instância,
   adicione regras de entrada TCP 80 e 443. As imagens Ubuntu da Oracle também
   bloqueiam essas portas no firewall da própria máquina:

   ```console
   $ sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
   $ sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
   $ sudo netfilter-persistent save
   ```

4. Aponte um nome do seu domínio (por exemplo `memoria.exemplo.com.br`) para o
   IP público da instância, com um registro `A`.
5. Instale o Docker (`curl -fsSL https://get.docker.com | sh`), ponha o
   `hippocampus.env` numa pasta e, ao lado dele, este `compose.yaml`. O Caddy
   tira o certificado HTTPS sozinho:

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
       command: caddy reverse-proxy --from memoria.exemplo.com.br --to hippocampus:8000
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

6. `docker compose up -d` e abra `https://memoria.exemplo.com.br/health`.

Um painel como o EasyPanel ou o Coolify na mesma máquina também serve: um app
a partir da imagem, um volume em `/data`, a porta `8000` e as variáveis do
`hippocampus.env`.

## Opção 2: o seu computador, com Cloudflare Tunnel

Um computador que fica ligado em casa (desktop, mini PC, Raspberry Pi) serve o
Hippocampus para a internet sem abrir porta no roteador. O Cloudflare Tunnel é
gratuito; ele pede um domínio com o DNS na Cloudflare.

1. No painel da Cloudflare, abra **Zero Trust → Networks → Tunnels**, crie um
   túnel e copie o token dele.
2. Adicione ao túnel um **public hostname**, por exemplo
   `memoria.exemplo.com.br`, apontando para o serviço `http://hippocampus:8000`.
3. Rode os dois contêineres:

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

   com o `TUNNEL_TOKEN` num arquivo `.env` ao lado.

A memória só fica acessível enquanto o computador está ligado. Sem domínio
próprio, o [Tailscale Funnel](https://tailscale.com/kb/1223/funnel) é uma
alternativa.

## Opção 3: Google Cloud, e2-micro

O plano gratuito do Google inclui uma máquina `e2-micro` (1 GB de memória,
30 GB de disco) em algumas regiões dos EUA. Ela roda o Hippocampus com o mesmo
`compose.yaml` da opção 1. Pede cartão.

## Hosts que não servem do jeito que estão

Os planos gratuitos de plataformas como Render, Koyeb ou Hugging Face Spaces
põem o serviço para dormir quando ninguém usa, ou não dão disco que dure.

Desde a 0.6.0, o serviço que sobe com um remoto de backup e a pasta da base
vazia **traz a base de volta do GitHub**, com o histórico. Então as notas e as
tarefas sobrevivem num host assim. O que não está no Git não sobrevive: os
agentes criados pelo serviço, a caixa de entrada, o feed de mudanças, as
autorizações OAuth e os documentos ingeridos começam vazios a cada reinício.
Declare os agentes em `HIPPOCAMPUS_AGENTS` e conte com os clientes desistindo
enquanto o serviço acorda. Serve de reserva, não de casa.

## O backup, e trazer a base de volta

Com `HIPPOCAMPUS_BACKUP_REMOTE` configurado, cada mudança vai para o
repositório poucos segundos depois de gravada, e o que alguém mudou no GitHub
volta para a base. Conflito nunca é resolvido sozinho: ele espera por você.

Para mudar de máquina, ou depois de perder o disco, suba o serviço com as
mesmas variáveis e um volume vazio: ele clona a base e segue. À mão:

```console
$ hippocampus backup restore --base ~/minha-memoria
```

Faça backup também da pasta de dados se você depende de agentes criados pelo
serviço, da caixa de entrada ou de documentos ingeridos.

## Antes de passar o endereço adiante

- Mantenha a autenticação ligada (é o padrão). Todo pedido leva um token.
- Dê a cada IA o seu próprio agente, como colaborador: assim cada nota diz
  quem a escreveu, e dá para revogar um sem mexer nos outros.
- Configure `HIPPOCAMPUS_PUBLIC_URL` só quando algum cliente precisar de OAuth;
  a página de consentimento é servida a partir dele.
