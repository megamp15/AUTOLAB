---
tags: [gitops, services, ai, hindsight, memory]
status: draft
audience: operator
---

# Hindsight

One memory shared by the owner's agents. Claude Code, Codex and OpenCode on the
Mac and Hermes on jwst all write what happened in their sessions to it and recall
from it, so switching models in T3 Code keeps the context. Upstream:
[vectorize-io/hindsight](https://github.com/vectorize-io/hindsight), MIT.

```text
 Mac (T3 Code)                          jwst
 Claude Code ─┐                         ┌──────────────────────────────────┐
 Codex ───────┼── tailnet, API key ────►│ hindsight  API :8120 (/mcp)      │
 OpenCode ────┘   hindsight-api.lab     │            UI  :8119 (passkey)   │
                                        │            Postgres (pg0) in the │
 Hermes ──────── hindsight-agents ─────►│            hindsight-data volume │
                 http://hindsight:8888  └──────────────┬───────────────────┘
                                                       │ extraction only
                                                       ▼
                                          OpenCode Go (its own key)
```

## What it is for

It is one of three layers:

| Layer | Holds | Where |
|---|---|---|
| Reviewed knowledge | Hardware, services, decisions, quirks | The vault (`megamp15/cosmos-vault`) |
| Always-loaded rules | Short instructions | Global `CLAUDE.md` / `AGENTS.md`, each repo's AGENTS.md |
| Session memory | What happened, recalled when relevant | **Hindsight** |

**Banks are per project, not per agent:** `autolab`, `qnta`, `cosmos`, plus `mahir`
for preferences that hold everywhere and `hermes` for Hermes's own chats. An agent
working in a project uses that project's bank, whichever model it is. The one
exception is `paradigm`, which lives on its own instance, not on jwst.

Paradigm Prints is a separate business and gets its own instance: it never writes to
jwst's. See [Paradigm instance](#paradigm-instance).

## How it runs

- **One container**, the full image: the API on 8888, the control plane on 9999, and
  Postgres embedded (pg0) in the named volume `hindsight-data`. Embeddings and the
  reranker run locally on jwst's CPU. The first start takes minutes while they warm up.
- **Its own model** only extracts and merges facts: `glm-5.3-flash` on OpenCode Go,
  with `HINDSIGHT_OPENCODE_GO_API_KEY`, or Hermes's key until that exists. Without a key it starts
  but retains nothing. The agents keep their own models.
- **Never an Anthropic credential.** Hindsight offers a Claude Code provider; it is not
  used. The owner's Claude plan is for Claude Code only.
- **Memory:** limited to 2.5 GB. jwst had 3.6 GB free before it (2026-11-25).
- **Three background jobs at once, one reranker thread.** Upstream runs 10 jobs and 4
  reranker threads. On 2026-11-29 a burst of mental-model refreshes took it past 2.5 GB
  in seconds, and it was killed and restarted every 40 s for hours, so the API gave 502.
  Raise the limits only together with `mem_limit`.

## Access

| Who | How | Credential |
|---|---|---|
| The owner, in a browser | `hindsight.lab.<zone>` → control plane | Pocket ID passkey |
| Coding agents on the Mac | `hindsight-api.lab.<zone>`, or `jwst:8120` on the tailnet | API key |
| Hermes | `http://hindsight:8888` on the internal `hindsight-agents` network | API key |

The API key is generated once on jwst in `/etc/autolab/hindsight.env` (root, `0600`)
as `HINDSIGHT_API_TENANT_API_KEY`. The control plane sends the same key. Read it with:

```sh
ssh jwst 'sudo grep TENANT_API_KEY /etc/autolab/hindsight.env | cut -d= -f2'
```

No passkey on the API, for the same reason as the registry: agents cannot answer
one. The tailnet is the gate, and the key is required on every call.

## Connecting the agents

Done once by hand (2026-11-26); not in Ansible yet.

**Hermes.** The plugin lives in Hermes's data volume, dependencies included
(`/opt/data/plugins/hindsight`, `/opt/data/cache/uv`), so it survives the
container being recreated. Enabling it needs a TTY, or it skips the dependency
install:

```sh
ssh -t jwst
sudo docker exec -u hermes services-hermes-1 hermes plugins install hindsight --enable
sudo docker exec -it -u hermes services-hermes-1 hermes plugins enable --no-allow-tool-override hindsight
sudo docker exec -u hermes services-hermes-1 hermes config set memory.provider hindsight
```

- `/opt/data/hindsight/config.json`: `mode: local_external`,
  `api_url: http://hindsight:8888`, `bank_id: hermes`,
  `recall_additional_banks: [mahir, autolab, cosmos]` (read, never written).
- `HINDSIGHT_API_KEY` in `data/.env`. The role edits that file one key at a time,
  so this line survives deploys; `config.yaml` is seeded once and also survives.
- Restart the container, then `hermes memory status` shows `hindsight ← active`.

**Claude Code, Codex, OpenCode on the Mac** (`@vectorize-io/hindsight-coding-agents`):

```sh
npx @vectorize-io/hindsight-coding-agents install claude-code codex opencode \
  --server self-hosted --api-url https://hindsight-api.lab.<zone> --api-token <key>
```

It adds hooks and an MCP server to each agent and writes
`~/.hindsight/coding-agent.json` (keep it `0600`: it holds the key). Banks are
routed by path there, **not** by a file in each repository:

```json
"mapPathToBank": {
  "~/Code/megamp15/AUTOLAB": "autolab",
  "~/Code/megamp15/COSMOS": "cosmos",
  "~/Code/QNTA360": "qnta",
  "~/.t3/scratch": "mahir"
},
"paths": { "~/Code/ParadigmPrints": { "disabled": true } }
```

Write absolute paths in the real file. A repository with no mapping gets its own
`coding-agent::<repo>` bank. Paradigm Prints is switched off by path here, so
nothing from it is written to jwst; once its own instance is up, that entry is
replaced by the one in [Paradigm instance](#paradigm-instance). Check a repository with
`node ~/.hindsight/coding-agents/dist/status.js --repo <path>`.

## Paradigm instance

A second Hindsight, `hindsight-paradigm`, holds Paradigm Prints' memory and
nothing else. It runs on the workstation `quasar`
([workstations](workstations.md#what-runs-on-quasar)), configured by workflow
`13`.

```text
 Mac                                         quasar (up while the desktop is on)
 ~/Code/ParadigmPrints/* ── key P ─────────► hindsight-paradigm  :8122 API
                                                                 :8121 page (passkey)
                                              volume hindsight-paradigm-data
 ~/Code/megamp15/* ──────── key L ─────────► jwst: hindsight (the lab's)
```

- **Separate in everything that holds data:** its own container, its own
  volume (`hindsight-paradigm-data`), its own API key
  (`/etc/autolab/hindsight-paradigm.env` on quasar, generated once). Not on
  `hindsight-agents`, so Hermes cannot reach it.
- **Shared:** the image, the limits and the model key. It extracts with the
  same OpenCode Go key as the lab's (`/etc/autolab/hindsight-llm.env`, the
  same secret through `13`).
- **Names:** `hindsight-paradigm.lab.<zone>` (page, passkey) and
  `hindsight-paradigm-api.lab.<zone>` (API, its key), routed by jwst's
  Traefik. Both answer 502 while the desktop is off, and home and dash show
  them red. No alert is raised: a desktop that sleeps is normal.
- **Backups: none yet.** The volume is on the desktop's disk, which nothing
  backs up. Losing it loses Paradigm's session memory, not its code or notes.

Its key, once the first `13` apply has run:

```sh
ssh megamp15@quasar 'sudo grep TENANT_API_KEY /etc/autolab/hindsight-paradigm.env | cut -d= -f2'
```

On the Mac, route the Paradigm checkouts to it in
`~/.hindsight/coding-agent.json`, replacing `"disabled": true` under `paths`.
A `paths` entry overrides the server and the key for everything under that
folder, and `mapPathToBank` names the bank (the plugin ignores a `bank` inside
`paths`). Both match by prefix, so the parent folder covers every Paradigm
repository; the rest of the file keeps pointing at jwst:

```json
"mapPathToBank": {
  "/Users/<you>/Code/ParadigmPrints": "paradigm"
},
"paths": {
  "/Users/<you>/Code/ParadigmPrints": {
    "apiUrl": "https://hindsight-paradigm-api.lab.<zone>",
    "apiToken": "<the key above>"
  }
}
```

The two entries join the ones already there; nothing else changes.

Check with `node ~/.hindsight/coding-agents/dist/status.js --repo <a Paradigm repo>`.

## Backups

The `hindsight-data` volume is on jwst's disk and in the nightly PBS backup of jwst.
There is no separate database dump yet. The Paradigm instance's volume is on
quasar and has no backup (above).

## Checks

```sh
curl -fsS http://jwst.<tailnet>:8120/health
curl -fsS -H "Authorization: Bearer $KEY" http://jwst.<tailnet>:8120/v1/default/banks
```
