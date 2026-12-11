---
name: hermes-profile
description: Give one job its own Hermes profile on jwst - a short system prompt, only its tools, its own schedule. Use for a new Hermes profile, when a scheduled Hermes job uses too many tokens, or to move a job out of the default profile.
---

# A Hermes profile for one job

A profile is a second agent inside the same Hermes: its own system prompt, tools, keys,
skills and scheduled jobs. What profiles are, which exist and what each file does:
`docs/gitops/hermes.md`, "Profiles". A capability for the chat agent itself is `hermes-agent`.

Every command below runs in the container:
`ssh jwst 'sudo -n docker exec services-hermes-1 hermes …'`, written here as `hermes …`.
The files are on jwst under `/opt/autolab/services/hermes/data/profiles/<name>/`.

## Steps

1. **Decide it earns a profile.** It does when the job is narrow, runs without the owner
   reading along, and needs a handful of tools. It stays a skill in the default profile
   (`hermes-agent`) when it needs the chat agent's memory, the vault or WhatsApp. Done when
   you can name the job in one line and list its tools on one line.
2. **Write the least it needs**, before creating anything: the tools (by exact name), the
   keys those tools need, and the model order. The model order is subscriptions only: the
   OpenCode Go model first, then `gpt-6-luna` on the ChatGPT login. Done when each tool has a
   reason and no key is listed "in case".
3. **Create it empty**: `hermes profile create <name> --no-skills --no-alias --description "<one line>"`.
   `--clone` would copy the chat agent's whole setup, which is what the profile is for avoiding.
   Done when `hermes profile list` shows it with Gateway `running`.
4. **Write its four files**, keeping the originals in the repository that owns the job
   (COSMOS keeps the feed's under `skills/hermes/cosmos-feed/profile/`) and copying them to
   jwst:
   - `SOUL.md`: the system prompt, sent on every model call. Three or four sentences: what it
     is for, that nobody is reading along, which tools it has, when to stop.
   - `config.yaml`: the shape is in the doc's "Profiles" section. `platform_toolsets.cron`
     names only the MCP servers and toolsets from step 2, and each MCP server lists its
     tools under `tools.include`.
   - `.env`: only the keys from step 2, copied from Hermes's own `.env` with
     `grep -E '^(KEY_A|KEY_B)=' … > …` so no value is printed. Mode 600.
   - the skill under `skills/<group>/<name>/SKILL.md`, and any script under `scripts/`.

   Done when `hermes -p <name> mcp test <server>` connects.
5. **Create the job paused, then run it once**:
   `hermes -p <name> cron create "<schedule>" "<prompt>" --name <job> --skill <skill> --deliver local --timezone America/Chicago --paused`,
   then `cron resume <id>` and `cron run <id>` (a paused job refuses to run). Leave `--model`
   and `--provider` off: a job with its own model never falls back when the plan runs out.
   Done when the last line of `profiles/<name>/cron/usage_audit.jsonl` has `"error": null`.
6. **Read what the run cost.** In `profiles/<name>/state.db`, the `sessions` row for the run
   gives `api_call_count`, `input_tokens` and `cache_read_tokens`, and `messages` shows which
   tools it called. Done when the calls are close to the fewest the job can take and every
   tool call is one from step 2. More calls than that means it is working around a missing
   tool: fix the tool list, not the prompt.
7. **Let COSMOS see it.** Add `API_SERVER_KEY` (same value as the default profile's) to the
   profile's `.env`, and the profile's name to `COSMOS_HERMES_PROFILES` in COSMOS. Done when
   `GET /p/<name>/api/jobs` with that key lists the job. Until then the dashboard's failures
   tile, the pause after three failures and Stop jobs do not cover it.
8. **Switch over.** When the job replaces one in the default profile, pause the old one
   (`hermes cron pause <id>`) and keep it for a week as the way back.
9. **Write it down**: a row in the doc's "Profiles" table (`surfaces` for home's AI tab), and
   the vault note for the project it serves.

## Proof

One scheduled run that fired by itself, with `last_status: ok` in `hermes -p <name> cron list`
and the result visible where it was meant to land (for the feed: new stories in COSMOS).

## When it goes wrong

| symptom | cause | fix |
|---|---|---|
| The run reaches an MCP tool with curl, or says the tool does not exist | Hermes lists an MCP server's tools once, at start, per profile. In the default profile a tool released after the last start is never offered | Restart Hermes for the default profile. A new profile lists them fresh |
| A skill on jwst differs from the repository's copy | Hermes's agent can edit its installed skills, and adds its own workarounds | Copy the skill from the repository again, and leave the `skills` toolset out of the profile |
| `/p/<name>/api/jobs` answers 401 | the profile's `.env` has no `API_SERVER_KEY` | step 7 |
| `cron run` prints "Job is paused/disabled" | created with `--paused` | `cron resume <id>` first |
| Every run fails for days with HTTP 429 | the job has its own `--model`, so it cannot fall back | `hermes -p <name> cron edit <id> --unpin` |

## Not proven yet

- A profile the owner talks to (its own WhatsApp number or chat): only scheduled profiles
  have been built. `hermes profile create --help` describes bot tokens per profile.
- Installing a profile's files from this repository with Ansible. Today they are copied by
  hand, and Hermes owns `config.yaml` after that.

## Guardrails

- A profile gets its own keys, each the least it needs. A finance profile reads; it holds no
  key that can move money or place an order.
- Subscriptions only in `model` and `fallback_providers`: no pay-per-token key and no
  OpenCode "use balance".
- Everything a profile reads passes through its model provider. A new source is a disclosure
  decision: say so to the user.
