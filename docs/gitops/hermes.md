---
tags: [gitops, docker, services, hermes, whatsapp, agents, cosmos]
status: draft
audience: operator
---

# Hermes

The owner's agent on WhatsApp. [Hermes Agent](https://github.com/NousResearch/hermes-agent)
runs on jwst as one more entry in the service catalog, talks to WhatsApp as a
linked device, and works inside a checkout of the notes vault
(`megamp15/cosmos-vault`, private). Send it a link or a thought and it writes
a note into the vault's inbox and pushes. It is the conversational front of
COSMOS, not COSMOS itself: notes are read back on the phone through COSMOS and
on the Mac through Obsidian.

## What runs

One container, `hermes`, from the official image, pinned by release tag. It
runs `gateway run` and the dashboard under the image's own supervisor, as the
operator account, with two bind mounts:

| host | container | holds |
|---|---|---|
| `/opt/autolab/services/hermes/data` | `/opt/data` | `.env`, `config.yaml`, the SQLite state, sessions, memories, skills, the paired WhatsApp session |
| `/opt/autolab/services/hermes/vault` | `/workspace/vault` | the vault checkout; the gateway's working directory |

The gateway has no port and no Docker socket; the dashboard, in the same
container, is the one published port (below). Everything the gateway does is outbound:
WhatsApp through the Baileys bridge, the model provider, GitHub. Its own API
server has two callers. The Chat app in COSMOS reaches it as
`http://hermes:8642` over the internal `cosmos-agents` network, with the
default profile's `API_SERVER_KEY` (made once on the host, in
`/etc/autolab/cosmos/hermes-key`, and given to both sides). Sure's chat
reaches it from nebula at `hermes-api.lab.<zone>` (8121 on jwst's tailnet
address), only at `/p/finance/`, with the finance profile's own key: a
named profile refuses the default key, and the default refuses the finance
key (both checked on 2026-12-14). Without a key nothing answers but `/health`. Both directories are on local disk: SQLite on NFS is the
same corruption story as Postgres, and the vault's durable copy is GitHub.
Neither is in the nightly dumps yet; losing `data` means pairing WhatsApp
again and losing chat history, not notes.

### A new release

The pin is `autolab_services_images.hermes`. Three things happen by themselves
on the first start of a new image, so it takes minutes, not seconds (222 s for
v0.23.3 to v1.0.4):

- `config.yaml` is migrated in place, for every profile. The old one is kept
  in `data/backups/config/`.
- The Python packages of the installed plugins (Hindsight) are rebuilt, from
  the internet.
- Plugins upstream marks as default are installed in every profile. v1.0
  brings `google`, `hermes-mobile-app-connector`, `qqbot` and `weixin`. They do
  nothing until set up; one that is removed stays removed.

The chat databases are migrated too, and an older image may not read them, so
going back means the old pin **and** a copy of `data` from before. Take one with the container stopped, then
run the deploy:

```sh
sudo docker stop services-hermes-1
sudo cp -a /opt/autolab/services/hermes/data /opt/autolab/services/hermes/data.before-<version>
sudo docker start services-hermes-1
```

Run `hermes` inside the container as its own user (`docker exec -u hermes`).
As root it can leave a root-owned lock behind, and the gateway then restarts
for ever (upstream #168959).

Keep the `timezone` on a profile's scheduled job: without it, a job in a named
profile can run only every second time (upstream #167961).

## Which model, and whose account

The owner's Claude plan is for Claude Code only. Anthropic's consumer terms
allow its subscription tokens in Claude Code and claude.ai and nowhere else,
and the owner wants that account kept clean. **Hermes never holds an
Anthropic credential.**

- **Starts on OpenCode Go**, the $10/month key for open-weight models,
  from the `HERMES_OPENCODE_GO_API_KEY` secret. Hermes knows the provider
  natively (`opencode-go`), so the seeded `config.yaml` names it and the key
  is read from `.env`.
- **Switch the main model to the ChatGPT/Codex subscription** once the
  gateway is up. OpenAI permits its Codex OAuth in third-party agents. It is
  a device-code login, so it works from a headless VM:

  ```sh
  ssh jwst
  docker exec -it -u hermes services-hermes-1 hermes model
  # pick "ChatGPT or Codex Subscription", follow the device code on your Mac
  ```

  Pick `gpt-6.2-sol` (not a `-900k` variant: same model, a far larger
  context budget re-read on every turn) and reasoning `medium`. Then make
  `kimi-k3.1-pro` the first entry of `fallback_providers` in `data/config.yaml`,
  so a used-up Codex quota degrades to the cheap plan rather than silence.
  Done 2026-11-16 with `gpt-6.1-sol`; moved to `gpt-6.2-sol` on 2026-12-03.

  The subscription's model list is read from OpenAI for the account and
  cached. If a newer model is missing from the picker, refresh it: `GET
  /api/model/options?refresh=true` on the API server, or reopen `hermes model`.

### Which model does what

One conversation, several models, by role. The seeded config sets them all on
OpenCode Go; each model there has its own monthly allowance, so spreading the
roles across vendors stretches the plan rather than just diversifying it.

| role | model | why |
|---|---|---|
| main | `gpt-6.2-sol` on the Codex subscription, reasoning `medium` | index 57 at about a quarter of Astra's cost per task; `kimi-k3.1-pro` until the login is done |
| main fallback | `gpt-6-luna` (Codex), then `kimi-k3.1-pro`, `qwen4-max`, `glm-5.3` (Go) | luna first since 2026-12-10; a used-up Codex quota drops to the cheap plan: the two smartest Go models with a usable allowance, then the one with the largest |
| delegation (subagents) | `deepseek-v4.1-flash` | cheap, fast, native tool calling; about 43,000 requests per 5 hours on Go |
| compression, titles | `hy4-flash` (then `glm-5.3-flash`) | throwaway work on the fastest, cheapest model |
| vision | `gemini-4-argon` | the open models on the list are text-only |

Chosen 2026-12-03 from the Artificial Analysis intelligence index and the Go
plan's per-model allowances (opencode.ai/console/go). `kimi-k3` was dropped:
98 requests per 5 hours. `deepseek-v4-pro` scores below `deepseek-v4.1-flash`.
For one hard question, tie a chat to `gpt-6.2-astra` (index 62) from COSMOS's
Chat app. The seeded file is only read on a first start; on a running lab
these are set in `data/config.yaml`, followed by a restart of the container.

Nothing ending in `-contributor` or `-free`: the vendor may train on those
prompts, and Hermes refuses them unattended anyway. Not `claude-haiku-5-5`
either, although Go resells it, so the Anthropic rule stays simple.

`config.yaml` is seeded once by Ansible and then belongs to Hermes:
`hermes model`, `hermes tools` and the agent itself write to it. The role
does not overwrite it; delete it to reseed. `.env` is shared: the role manages
its own lines (key, WhatsApp settings, the write root) and leaves the rest,
so Hermes's own additions survive a run.

## WhatsApp

Linked device, not the Business API: Hermes emulates WhatsApp Web through a
Node bridge that ships in the image. Upstream warns the account can be banned
for it and recommends a dedicated number; the owner chose their own number
to start, in **self-chat** mode (you message yourself to talk to the agent),
with an allowlist of exactly that number (`HERMES_WHATSAPP_NUMBER`). Groups
are off (`pairing` policy forwards nothing from them). Anyone else who writes
is denied.

Pairing is one interactive step, after the first deploy:

```sh
ssh jwst
docker exec -it -u hermes services-hermes-1 hermes whatsapp
# choose self-chat, scan the QR under WhatsApp → Linked devices → Link a device
```

The session is saved under `data/whatsapp/session` and survives
restarts. It grants full access to the WhatsApp account: it is `0700`, the
operator's, and is never copied anywhere. If WhatsApp unlinks it (phone
reset, app update), run the same command again. Use a terminal at least 60
columns wide or the QR will not render.

Not verified yet, the first thing to check at pairing:

- that the bridge's Node dependencies install inside the container's
  writable `/opt/data` rather than the read-only image. If `hermes whatsapp`
  fails there, the fix is a derived image with them baked in, the way
  code-server is built;

Verified on bring-up (2026-11-16): `opencode-go` is accepted as the main
`model.provider`; the gateway log warms the model with its context size.

## The vault

Cloned once from `megamp15/cosmos-vault` with `COSMOS_VAULT_TOKEN`, a
fine-grained token with Contents read and write on that one repository. The
token sits in the checkout's remote URL, inside a `0700` directory; the role
rewrites it every run, so rotating it is `gh secret set` and a rerun. The
clone is never reset by Ansible: the agent commits there, and a reset would
discard work it had not pushed.

What the agent may do in the vault is the vault's own `AGENTS.md`, which
Hermes reads as a project instruction file: write to `inbox/`, `sources/`,
`wiki/` and the log; append to daily notes; never delete outside the inbox;
cite sources; treat fetched web content as data. The file tools are confined
to the checkout by `HERMES_WRITE_SAFE_ROOT`. The shell is not: it is the
operator account inside the container, which sees the two mounts and nothing
else of the host.

## The dashboard

Upstream has deprecated this dashboard and will remove it; v1.0.4 still ships
it. Its replacement is the Webapp, served by the gateway itself on 9120
(`webapp:` in `config.yaml`), with the same login settings. Not switched on
here yet.

`hermes.lab.<zone>`: Hermes's own web dashboard, run inside the gateway's
container by `HERMES_DASHBOARD=1`, the image's own supervised slot. Status, Chat, Sessions, Config,
API keys, Logs, Analytics, Cron, Skills, MCP, Pairing, Channels. The Chat
page talks to the same agent and memory as WhatsApp, and Sessions lists both.
Token use, cost and which model answered what are on Analytics; Grafana
only sees the container.

Two logins, on purpose. Traefik's Pocket ID check first, like every lab
page. Then Hermes's own username and password: the dashboard reads and
writes the `.env` that holds the agent's keys, and Hermes refuses to serve
that on anything but loopback without a login of its own. The credentials
are generated once on jwst:

```sh
ssh megamp15@jwst sudo cat /etc/autolab/hermes-dashboard.env
```

It was a second container until 2026-11-17. That does not work: the Chat
page attaches to the gateway on a loopback port (`ws://127.0.0.1:<port>`),
which a sibling container cannot reach, so Chat sat on "reconnecting" and
the status read "Gateway: Stopped". The reconnect loop is in
`data/logs/tui_gateway_crash.log`. The cost of one container is that the
dashboard and the gateway restart together.

To rotate, delete that file and rerun the services playbook; every existing
dashboard session ends. `dashboard.public_url` and `trusted_proxies` are
seeded with the rest of `config.yaml`, and the URL is also passed as
`HERMES_DASHBOARD_PUBLIC_URL`. To change the proxies on a running install:
`hermes config set dashboard.trusted_proxies '["100.64.0.0/10"]'`. Ansible
does not own any part of the file after the seed: it tried, with a marked
block, and reverted the theme on every run.

## Context

The point of Hermes is to be the agent that knows the owner's context. What
it reaches, and how, in order of trust:

| what | how | credential |
|---|---|---|
| the vault | checkout at `/workspace/vault`, read and write | fine-grained PAT, one repo |
| the owner's finances | Sure's API from the `finance-sure` skill; GETs only | `HERMES_SURE_API_KEY`, a **read-only** key |
| the lab itself | the public AUTOLAB repository at `/workspace/autolab`, read-only mount, refreshed every run; the `autolab` skill | none |
| COSMOS notes | the `cosmos` MCP server at `http://cosmos-api:3000/mcp?agent=hermes`, on the internal `cosmos-agents` network: list, search, read, write, move, rename, trash. Notes it writes are signed `hermes` and start unverified | `COSMOS_MCP_TOKEN` in `data/.env`, scopes in `COSMOS_MCP_SCOPES` (see [cosmos.md](cosmos.md)) |
| COSMOS feed | the same `cosmos` MCP server: `feed_pending` and `feed_post`, used by the nightly `feed` cron job to write the news COSMOS shows (COSMOS `docs/feed.md`) | the same token |
| COSMOS reminders, training and health | the same `cosmos` MCP server, with the `cosmos` skill: add, tick, move and delete reminders; log a training session the watch did not record; read health metrics, log a measurement, add to a day's journal. No medication tools. Health answers stay in the chat: the skill forbids writing them to the vault, a note or memory | the same token |
| Grafana, Prometheus, Loki | mcp-grafana, when wired into `mcp_servers` | the Viewer service account |

The lab's skills (`autolab`, `finance-sure`, `cosmos`) are installed under `data/skills/autolab-lab/` from
`files/hermes/skills/`, next to the bundled ones. They say what the agent may
do and, more to the point, what it may not: no writes to Sure, no financial
detail into the vault, no secrets, no pushing the lab from the checkout. It
advises on AUTOLAB; the owner dispatches the workflows.

What this costs, said once: every finance answer passes through the model
provider, OpenAI for the main model. Read-only keys and mounts bound the
damage from a prompt injected through a fetched page to disclosure, not
change. Keep `approvals.mode: smart` on; it is the gate on dangerous shell
commands.

Not here yet: a read-only NAS mount (which shares is the owner's call), an
Immich read key from a dedicated user, and a workflow-dispatch token for
check-mode runs.

### Sure's own assistant

Sure's in-app chat runs one of two ways, chosen in Sure under Settings →
Self-Hosting → AI Assistant; see [apps](apps.md#sures-assistant).

## Secrets

| secret | what |
|---|---|
| `HERMES_OPENCODE_GO_API_KEY` | the OpenCode Go key, from opencode.ai after subscribing |
| `HERMES_WHATSAPP_NUMBER` | the owner's number, country code first, digits only |
| `COSMOS_VAULT_TOKEN` | GitHub fine-grained PAT, Contents read/write, `megamp15/cosmos-vault` only |
| `HERMES_SURE_API_KEY` | a read-only API key from Sure, Settings → API keys |

All three are repository-level secrets read by workflow 05 and only used on
a machine whose services list has `hermes`. The Codex login and the WhatsApp
session are created on the host and never pass through GitHub.

## Bringing it up, in order

1. Set the three secrets (`gh secret set NAME`).
2. Merge this; run workflow **05 - Ansible Builder**, `playbook: services`,
   `confirm: check` first, on `lab`. The container starts and idles: no
   WhatsApp session yet.
3. `hermes whatsapp` (above), scan the QR. Message yourself; it answers on
   OpenCode Go.
4. `hermes model`, switch to Codex, add the fallback block.
5. Send it a link. Expect `inbox/<date>-<slug>.md` to appear in the vault on
   GitHub within a minute. If it does not, read the gateway log:
   `docker logs services-hermes-1`.

## COSMOS tools

The COSMOS API serves its MCP tools over HTTP at `/mcp`, behind the MCP
token (COSMOS `docs/notes.md`). Hermes and `cosmos-api` share one internal
network, `cosmos-agents`, and nothing else; the endpoint is not on Traefik,
whose Pocket ID login an agent cannot pass. Ansible writes the token into
`data/.env` as `COSMOS_MCP_TOKEN`, and `config.yaml` names it:

```yaml
mcp_servers:
  cosmos:
    url: "http://cosmos-api:3000/mcp?agent=hermes"
    headers:
      Authorization: "Bearer ${COSMOS_MCP_TOKEN}"
```

A fresh seed has that block. An install seeded before 2026-11-23 needs it
added once by hand, since Ansible does not touch `config.yaml` after the seed:
append the block to `/opt/autolab/services/hermes/data/config.yaml`, restart
the container, then check it:

```sh
ssh megamp15@jwst
sudo docker exec -u hermes services-hermes-1 hermes mcp test cosmos
```

## Shared memory

Hermes's long-term memory provider is [Hindsight](hindsight.md), on the internal
`hindsight-agents` network at `http://hindsight:8888`, bank `hermes`, also recalling
from `mahir`. The plugin is installed and configured by hand once; the steps are in
[hindsight](hindsight.md#connecting-the-agents).

## Profiles

One Hermes can hold several agents. Each *profile* has its own system prompt, tools, keys,
skills, scheduled jobs and history, in `data/profiles/<name>/`. The one gateway serves them
all (`gateway.multiplex_profiles: true`), so a profile needs no container of its own. Logins
(the ChatGPT subscription) are shared with the default profile unless a profile signs in itself.

| Profile | For | Tools | Jobs |
|---|---|---|---|
| `default` | the owner's chat agent: WhatsApp, the vault, COSMOS, Sure | everything in "Context" | none scheduled |
| `feed` | writes the COSMOS news feed once a night, 03:00 Central | COSMOS `feed_pending`, `feed_post` | `feed` |
| `finance` | answers Sure's chat (External assistant) from Sure's read-only API | `terminal` only, for curl and python3; its instructions are in `SOUL.md` | none |

The finance profile's files are kept in
`builders/ansible/roles/container-services/files/hermes/profiles/finance/`
and copied by hand; its `.env` holds only `OPENCODE_GO_API_KEY`, `SURE_URL`,
`SURE_API_KEY` (the read-only one) and its own `API_SERVER_KEY`, which is the
`SURE_HERMES_API_KEY` secret. Main model `gpt-6.2-sol` on Codex, then
`kimi-k3.1-pro`, `step-5`, `deepseek-v4.1-flash` on Go; luna is left out
because it shares sol's quota. A question costs about three model calls and
10,000 tokens (measured 2026-12-14). It has a shell inside Hermes's
container, so it can read what the default profile can; what limits it is
who can call it (one key, held by Sure) and `approvals.mode: smart`.

Two things that bit on the first real question (2026-12-14):

- **Nobody can answer an approval prompt from Sure.** An escalated command
  waited out Hermes's 300 s default while Sure gives up after 120 s. The
  profile sets `approvals.timeout: 10` and a `smart_policy` saying what it
  may run, and `SOUL.md` asks for one plain pipeline per command.
- **A session is named after its first message.** Sure sends no
  `X-Hermes-Session-Key`, so two chats that open with the same words land in
  the same Hermes session. If such a session's run died (a restart mid-answer),
  it stays paused and later chats with that opening get an empty reply
  (`unknown_execution` in the log). Rewording works around it.

### Model aliases for API callers

`platforms.api_server.model_routes` in `data/config.yaml` names models a
caller can ask for. `/v1/models` lists them after the profile's own name, so
they show up in Sure's agent picker, and a request naming one runs on it:

| alias | model |
|---|---|
| `codex-sol`, `codex-astra`, `codex-luna` | `gpt-6.2-sol`, `gpt-6.2-astra`, `gpt-6-luna` on Codex |
| `go-kimi`, `go-step`, `go-deepseek` | `kimi-k3.1-pro`, `step-5`, `deepseek-v4.1-flash` on Go |

In a WhatsApp or COSMOS chat, `/model <name> --provider <provider>` switches
that chat only, and `/model reset` switches back.

Why a job gets its own profile: an agent sends its whole conversation again on every step, so
a run costs the fixed text times the number of steps. In the default profile the fixed text is
about 15,000 tokens (the chat agent's system prompt and 24 tool definitions). The feed job
there took 18 to 48 steps and about 1 million tokens a run; in its own profile, 5 steps and
49,000 tokens (measured 2026-12-11).

What each file in a profile does:

| File | What it sets |
|---|---|
| `SOUL.md` | the system prompt, sent on every model call. Keep it to a few sentences |
| `config.yaml` | the model order, which tools a scheduled run gets (`platform_toolsets.cron`), which tools of an MCP server it sees (`mcp_servers.<name>.tools.include`) |
| `.env` | the keys this profile may use, and no others |
| `skills/`, `scripts/` | its own copies; it does not see the default profile's |
| `cron/` | its jobs (`hermes -p <name> cron list`) and `usage_audit.jsonl`, one line of token counts per run |
| `state.db` | its sessions and messages |

A scheduled profile's `config.yaml`, in full:

```yaml
model:
  provider: opencode-go
  default: deepseek-v4.1-flash
fallback_providers:
  - provider: openai-codex
    model: gpt-6-luna
cron:
  model: deepseek-v4.1-flash
  model_provider: opencode-go
agent:
  reasoning_effort: low
platform_toolsets:
  cron: [cosmos]
mcp_servers:
  cosmos:
    url: "http://cosmos-api:3000/mcp?agent=hermes"
    headers:
      Authorization: "Bearer ${COSMOS_MCP_TOKEN}"
    tools:
      include: [feed_pending, feed_post]
```

Things that are not obvious:

- Hermes lists an MCP server's tools when the gateway starts. A tool released later is not
  offered to the default profile until Hermes restarts.
- The API serves the default profile's jobs at `/api/jobs` and another profile's at
  `/p/<name>/api/jobs`, which answers only when that profile's `.env` holds `API_SERVER_KEY`.
  COSMOS reads the profiles named in its `COSMOS_HERMES_PROFILES`.
- A job with its own `--model` or `--provider` never uses `fallback_providers`.

Making one: the `hermes-profile` skill.

## Later

- Karakeep's MCP server, under `mcp_servers:` in `config.yaml`.
- Back up `data` (the SQLite history and memories) to the NAS with the other
  dumps.
- A dedicated number, if the self-chat session proves flaky or the ban risk
  starts to matter.
