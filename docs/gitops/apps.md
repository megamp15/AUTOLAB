---
tags: [gitops, apps, nebula, pocket-id, karakeep, sure]
status: draft
audience: operator
---

# The self-hosted apps

Two apps on [nebula](nebula.md), beside [AdventureLog](adventurelog.md) and
[Forgejo](forgejo.md). Each is `<name>.lab.<zone>`, tailnet only, signs people in
with its own Pocket ID client and keeps its files on the NAS. Sure's Postgres is
dumped nightly and restore-tested weekly; [Karakeep](karakeep.md) is on SQLite
and is not in the dumps yet.

| app | for | database | files on the NAS | idle RAM |
|---|---|---|---|---|
| `karakeep` 0.35.0 | bookmarks that fetch and tag themselves, see [karakeep](karakeep.md) | **SQLite**, local volume | `karakeep/assets` | not measured yet; limits 1 GB + 768 MB browser + 384 MB search |
| `sure` 2026.11.14-alpha | accounts, budgets, net worth | Postgres | `sure/storage` | web and worker ~375 MB each |

Tandoor (recipes) and AirTrail (flights) were removed on 2026-11-24, to give
aurora the memory for Jellyfin. Their database volumes (`services_tandoor-db`,
`services_airtrail-db`, `services_tandoor-static`), `/etc/autolab/tandoor*.env`
and `/etc/autolab/airtrail*.env` were left on nebula, and their files on the NAS
(`tandoor/`, `airtrail/`). Delete them by hand once nothing in them is wanted.

Karakeep took LinkAce's place on 2026-11-17. LinkAce's containers are gone;
its MariaDB volume (`services_linkace-db`) and `/etc/autolab/linkace*.env`
were left on nebula, and its Pocket ID client was left in Pocket ID. Remove
them by hand once nothing in it is wanted.

**Sure holds financial data.** It is the one app whose sign-in page you should
not hand out. No bank aggregator is configured. Its chat is (below). Sure's docs
mention product analytics that is on by default; I could not confirm the switch
that turns it off, so check its release notes (`POSTHOG_*`) before relying on it
being silent.

### Sure's assistant

Sure's chat has one mode at a time for the whole household, picked in Sure:
Settings → Self-Hosting → AI Assistant → Assistant type. Both are configured
from `/etc/autolab/sure-ai.env`, so switching is that one dropdown.

| type | answers with | costs | secret |
|---|---|---|---|
| Builtin | Sure's own finance tools on `deepseek-v4.1-flash` (`autolab_services_sure_ai_model`), OpenCode Go | the Go plan, which Hermes and Hindsight share | `SURE_OPENCODE_GO_API_KEY` |
| External | Hermes's `finance` profile at `hermes-api.lab/p/finance/`, on `gpt-6.2-sol` | the Codex plan | `SURE_HERMES_API_KEY` |

In External mode the "Agent" dropdown is read from Hermes's `/v1/models`:
`finance` uses the profile's own model order, and the aliases in
[hermes](hermes.md#model-aliases-for-api-callers) pin one model. The choice
applies to every chat. Builtin speaks chat-completions only, so on Go it can
use DeepSeek, Kimi, GLM or Step, not the GPT, Claude, MiniMax or Qwen models
(those need the `responses` or `messages` API there).

Every question sends the figures it reads to that model's provider. Sure
also offers "None in app": no chat, and its MCP server at `/mcp` for outside
agents. That MCP asks for the `read_write` scope, which is why Hermes reads
the REST API with a read-only key instead.

### Sure upgrade (0.7.6-hotfix.1 to 2026.11.14-alpha)

Rehearsed on a scratch Sure built like this one (same pinned Postgres and
Redis, 768 MB limits, explicit `ACTIVE_RECORD_ENCRYPTION_*` keys), loaded with
four loans and 96 balances on 0.7.6-hotfix.1, then switched to the new image
over the same volumes. Up in 14 s, all 487 migrations applied, balances
unchanged, about 380 MB per container.

Sure's upgrade notes say to keep `SECRET_KEY_BASE` and the encryption keys.
`sure.env` is generated once (`autolab-gen-credentials`) and kept, so an image bump leaves them alone.

The new image logs a `[SECURITY]` warning until its encryption backfill has
run once. It is not an outage. Run it after the deploy, dry run first, and only
write if the dry run ends in `"failed_count":0`:

```bash
docker exec services-sure-1 bin/rails "security:backfill_encryption[100,1]"   # dry run
docker exec services-sure-1 bin/rails "security:backfill_encryption[100,0]"   # writes
docker restart services-sure-1 services-sure-worker-1
```

Take the dump first (`systemctl start autolab-db-backup`). Migrations do not
reverse, so going back to 0.7.6-hotfix.1 means restoring that dump.

## Pocket ID clients

The edge `services` playbook creates a client for each app with the callback
URLs below, restricts sign-in to Pocket ID's `admins` group, and configures the
apps. Generated client credentials are stored in root-only state on nebula;
see [AdventureLog](adventurelog.md#setting-it-up) for recovery and backup notes.
Local password login remains available until SSO is verified.

| app | callback URL |
|---|---|
| karakeep | `https://karakeep.lab.<zone>/api/auth/callback/custom` |
| sure | `https://sure.lab.<zone>/auth/openid_connect/callback` |

## First administrators

| app | account that exists from the start | after the first Pocket ID sign-in |
|---|---|---|
| karakeep | none: the **first account created is the admin** | sign in with Pocket ID first, before anyone uses the password form |
| sure | none: the first user becomes super admin on a new install | sign in once; then Settings → Self-Hosting → Onboarding → Closed |

Read a break-glass password with `ssh megamp15@nebula sudo grep <KEY> /etc/autolab/<app>.env`.

When a Pocket ID sign-in works for an app, set
`autolab_services_<app>_password_login: false` in the role defaults, in a pull
request, to remove the password form (for Sure that sets
`AUTH_LOCAL_LOGIN_ENABLED=false`).

## What the playbook checks, and what it cannot

| app | proof after deploy |
|---|---|
| karakeep | only that `/api/health` answers. Sign in once to prove Pocket ID |
| sure | its sign-in page carries the *Sign in with Pocket ID* button |

## Changing an app

Each runs the project's own image at a pinned version. To ship a change, fork it
(`apps/<name>` in [Forgejo](forgejo.md)) and set `autolab_services_sources.<name>`
to `mode: fork`. That mechanism is built and proven for AdventureLog; the other
four need a `sources` entry and a `build:` stanza in their service template in the
same shape, added when the first change is made.
