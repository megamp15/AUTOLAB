---
tags: [gitops, observability, grafana, prometheus, loki, alloy, proxmox]
status: draft
audience: operator
---

# Observability

Every Builder host runs a collection agent; one host runs the backends it
reports to. Which host is decided by machine policy, not by hostname.

## At a glance

```mermaid
flowchart LR
    subgraph hosts["every Builder host"]
        A1["Grafana Alloy<br/><small>metrics + logs</small>"]
    end
    subgraph stack["jwst · observability.stack = true"]
        P["Prometheus<br/><small>local disk</small>"]
        L["Loki<br/><small>local disk</small>"]
        G["Grafana<br/><small>dashboards from git</small>"]
        X["pve-exporter<br/><small>scrapes the Proxmox API</small>"]
    end
    A1 -- "remote_write" --> P
    A1 -- "push" --> L
    X --> P
    P --> G
    L --> G
    P -- "scrapes itself,<br/>Loki and Grafana" --> P
    P -. "snapshot" .-> N["NAS<br/><small>durable copy</small>"]
    PVE["Proxmox API"] --> X
    G -- "alerts, by severity" --> NT["ntfy<br/><small>outbound HTTPS,<br/>off the tailnet</small>"]
    NT --> PH["phone"]
```

Alert delivery does not use the tailnet. It is an outbound POST to a third
party, so it still arrives when the tailnet or `jwst` itself is what broke. An
alert path that shares a failure domain with the thing it watches is not an
alert path.

Grafana is reached over the tailnet at `http://<stack-host>:3000`. Nothing is
published to the LAN.

## Why Alloy

[Grafana Alloy](https://grafana.com/docs/alloy/latest/) is a **distribution of
the OpenTelemetry Collector**, not an alternative to it. It wraps upstream
Collector components and adds native Prometheus scrape and service discovery,
which matters because every exporter here is Prometheus-native.

One agent covers metrics, logs, traces and profiles. Tempo and Pyroscope later
are a config addition to this agent, not a re-architecture — which is why the
collection layer was settled before choosing backends.

It also embeds the node exporter, so there is no second package to install or
keep current.

## Why Prometheus and not Mimir

Mimir **requires object storage**. The NAS is the primary storage point and R2
is reserved for the irreplaceable minimum, so running Mimir would mean running
MinIO purely to back a metrics database. Its scale and multi-tenancy solve
problems two VMs do not have.

Metrics stay on **local disk**. A TSDB does heavy random I/O with `mmap` and
file locking; Prometheus documents non-POSIX filesystems as unsupported and a
possible cause of unrecoverable corruption, so the NAS holds *snapshots* rather
than the live database. Snapshots are taken through the admin API — rsyncing a
live TSDB captures half-written blocks and restores to corruption.

If retention ever outgrows local disk, that is the point where MinIO plus Mimir
starts earning its complexity. Because Alloy does the collecting either way,
that migration is a config change.

## Enabling it on a machine

Agents install everywhere automatically. The backends follow machine policy in
`infra/stacks/lab/machines.auto.tfvars`:

```hcl
builder = {
  docker_enabled = true
  observability = {
    stack = true
  }
}
```

Then run workflow **05 - Ansible Builder** with `playbook: observability`.
Use `confirm: check` first.

The stack needs Docker, so `docker_enabled` must be true on the same machine;
the role asserts this rather than failing obscurely later.

## The Proxmox read-only token

Host and guest metrics come from the agents. **Hypervisor** metrics — per-VM
usage as Proxmox accounts it, storage pools, cluster state, backup job status —
come from `prometheus-pve-exporter`, which scrapes the Proxmox **API**. It runs
on the stack host; nothing is installed on Proxmox.

That last category is the gap worth closing: without it, a VM that is powered
off and an agent that has crashed look identical, because both simply stop
reporting.

### Why not reuse `PROXMOX_API_TOKEN`

That token creates and destroys VMs — OpenTofu uses it to do exactly that. Two
reasons to keep the exporter separate:

- **Different lifetimes.** The OpenTofu token exists for the seconds a workflow
  runs. The exporter's sits on disk in a long-running container indefinitely.
- **Different lifecycles.** Rotating or narrowing the OpenTofu token would
  silently break monitoring, and the failure would look like a broken exporter
  rather than a rotated credential.

The exporter is not network-exposed — only Prometheus reaches it, inside the
compose network — so this is defence in depth rather than a live hole. It also
costs about three minutes.

### Create it

On the Proxmox host:

```bash
# 1. A user that exists only to be read from
pveum user add pve-exporter@pve

# 2. A token under it. Prints the secret once — copy it now.
pveum user token add pve-exporter@pve monitoring --privsep 1

# 3. Read-only across the datacenter — BOTH the user and the token
pveum acl modify / --users  'pve-exporter@pve'            --roles PVEAuditor
pveum acl modify / --tokens 'pve-exporter@pve!monitoring' --roles PVEAuditor
```

**Both grants are required, and this is the step that will waste your
afternoon.** With `--privsep 1` a token's effective permissions are the
*intersection* of the user's and the token's. Granting only the token leaves
that intersection empty, so the token authenticates successfully and is then
denied everything:

```
403 Forbidden: Permission check failed (/, Sys.Audit)
```

The ACL looks correct in `pveum acl list` while this is happening, which is what
makes it confusing — the grant is real, it is just being intersected with
nothing.

Privilege separation is still worth keeping. It means the token can never exceed
the user, so narrowing the user later narrows the token automatically. The
alternative, `--privsep 0`, makes the token inherit everything the user has —
exactly the property worth avoiding.

`PVEAuditor` is Proxmox's built-in read-only role: it lists and reads every
node, VM, storage pool and backup job, and changes nothing.

Through the UI instead, all three under **Datacenter → Permissions**:

| Screen | Action |
|---|---|
| **Users** → Add | User name `pve-exporter`, realm `Proxmox VE authentication server`. The form requires a password; token auth ignores it. |
| **API Tokens** → Add | User `pve-exporter@pve`, Token ID `monitoring`, **leave Privilege Separation checked**. Copy the secret. |
| **Permissions** → Add → *User Permission* | Path `/`, user `pve-exporter@pve`, role `PVEAuditor`, Propagate checked |
| **Permissions** → Add → *API Token Permission* | Path `/`, token `pve-exporter@pve!monitoring`, role `PVEAuditor`, Propagate checked |

Both rows, for the intersection reason above.

### Verify it is actually read-only

Check the grant rather than trusting the role name:

```bash
pveum acl list
```

Two lines on `/` with `PVEAuditor` — one `type: user`, one `type: token`. One
alone is not enough; see the intersection rule above.

Then confirm the token resolves to actual permissions rather than an empty set:

```bash
curl -sk -H "Authorization: PVEAPIToken=pve-exporter@pve!monitoring=SECRET" \
  https://<pve-host>:8006/api2/json/access/permissions
```

`{"data":{}}` means the intersection is empty — the user grant is missing.
A populated object listing `Sys.Audit`, `VM.Audit` and friends is correct.

`/nodes` is a poor test here: Proxmox filters that endpoint by permission rather
than denying it, so it returns HTTP 200 with a plausible-looking body even when
the token can see nothing.

### Where the values go

| Name | Kind | Value |
|---|---|---|
| `PVE_EXPORTER_TOKEN_ID` | **variable** | `pve-exporter@pve!monitoring` |
| `PVE_EXPORTER_TOKEN_SECRET_<NODE>` | **secret**, one per node | the UUID from step 2 on that node: `_XPS_PVE`, `_PVE`, `_ZIMA_PVE`. To create the token and set the secret in one go without the UUID ever being printed, see [adding a node](../proxmox/07-add-a-node.md#4-tokens-straight-into-github) |

The ID is a **variable**, not a secret: it is an identifier, and knowing it
grants nothing without the secret. Secrets are also masked in run logs, so
storing an identifier as one means a failed authentication shows `***` exactly
where you need to see which token was used.

Every node in `builders/ansible/inventories/hypervisors/hosts.yml` whose secret
is set is scraped at `<node>.<TAILNET_DOMAIN>`, with its own credentials (a
module per node in `pve.yml`). The nodes are not clustered, so the token is
created on each node separately; its id is the same everywhere. The alert rules
join guests on `instance` as well as VMID, so two nodes that reuse a VMID never
cross. A new node needs its secret line in workflow 05's env: a workflow cannot
list secrets.

Leaving these unset is supported — the exporter container is omitted rather
than shipped broken, and everything else works.

## How the secret reaches the host

Workflow 05 renders the values into a `0600` JSON file and passes it with
`--extra-vars @file`. Deliberately not inline: `--extra-vars` on the command
line lands in the runner's process list, and shell interpolation risks the value
reaching the run log. The file is written by Python from environment variables,
so no secret is ever part of a shell string, and removed in an `always()` step.

On the host the token lands in `/opt/autolab/observability/pve.yml` at mode
`0600`, mounted read-only into the container — rather than an environment
variable, which would be visible in `docker inspect` and the container's
process list.

## Dashboards as code

Two mechanisms exist, and they pull in opposite directions. Which one owns a
resource is a decision, not a detail.

| Resource | Owned by | Direction |
|---|---|---|
| Datasources, alert rules, contact points, notification policies | File provisioning, written by Ansible | git to Grafana |
| Dashboards | Git Sync | both ways |

**File provisioning** renders files into Grafana's provisioning directory on
each deploy. It is one-way and authoritative: Grafana reads, never writes.
That suits things nobody edits by hand. An alert rule wants review before it
changes, not a drag-and-drop.

**Git Sync** is new in Grafana 13 and runs the other way as well. Grafana holds
a GitHub credential, reads dashboards from a repository path, and commits UI
edits back. It costs a token stored on the stack host, and it buys the thing
file provisioning cannot: editing a dashboard by looking at it. Hand-writing
panel JSON is miserable and produces worse dashboards, because you cannot see
what you are building.

Dashboards live in `grafana/dashboards/` and are owned by Git Sync. Grafana
wraps each one in a resource envelope rather than storing the bare dashboard
JSON:

```
apiVersion: dashboard.grafana.app/v1
kind: Dashboard
metadata:
  name: autolab-proxmox      # the dashboard UID, kept stable across the move
spec:                        # the dashboard itself, minus id/uid/version
```

That envelope is why the two mechanisms cannot collide on a file: the shapes
differ, so a file-provisioned dashboard is never mistaken for a Git Sync one.

Grafana generates a random `metadata.name` for dashboards created through the
UI. The migrated four set it explicitly to the UID they already had, so links
and bookmarks keep working.

### Setting up Git Sync

The `provisioning` feature toggle is on by default in Grafana 13 OSS, so no
configuration is needed to reach the page.

1. GitHub → Settings → Developer settings → **Fine-grained personal access
   tokens**
2. Scope it to the Autolab repository only, with **Contents: Read and write**.
   Nothing else. A classic token would carry access to every repository on the
   account, which this does not need.
3. Grafana → Administration → **Provisioning** → add the repository URL, the
   token, a branch, and a path such as `grafana/dashboards`
4. Confirm a change made in the UI lands as a commit before moving any existing
   dashboard across

The token lets whoever holds Grafana admin write to the repository. That is the
trade, and it is why the admin password stopped being `admin` first.

### Dynamic dashboards

Tabs, conditional panels and auto grid became generally available in Grafana
13.2 and use the v2 dashboard schema, enabled through the
`kubernetesDashboards` and `dashboardNewLayouts` toggles that
`autolab_obs_grafana_feature_toggles` sets. Dashboards written against the v1
schema are migrated when loaded, so the existing four keep working.

## Network exposure

Container ports bind to the **tailnet address only**, discovered at deploy time.
This is not merely belt-and-braces: Docker writes its own iptables rules ahead
of ufw's, so a port published on `0.0.0.0` is reachable from the LAN **despite**
the baseline's default-deny firewall.

Grafana allows anonymous viewing, which is deliberate — reaching it at all
already required passing the tailnet SSH/ACL policy, and a second password to
lose helps nobody in a single-operator lab. Editing still requires a login.

The **admin account is a different matter**. It can rewrite dashboards, add
datasources, and change where alerts are delivered, so on the default
`admin`/`admin` all of that belongs to anyone who can reach the tailnet. Set
`GF_SECURITY_ADMIN_PASSWORD` as a repository secret; the role enforces it.

## Tenant guests, over the management plane

A tenant VM (see [tenants](./tenants.md)) is on a tailnet this stack is not,
so `http://jwst:9090` means nothing to it. It reaches the stack the way it
reaches the NAS: over the hypervisor's private bridge, by address.

```mermaid
flowchart LR
    subgraph tenant["qnta-mgmt · 10.42.0.201"]
        TA["Alloy<br/><small>same config, different endpoint</small>"]
    end
    subgraph stack["jwst · 10.42.0.10 on the bridge"]
        SA["Alloy<br/><small>receive_http :9009<br/>source.api :3101</small>"]
        P["Prometheus<br/><small>tailnet address only</small>"]
        L["Loki<br/><small>tailnet address only</small>"]
    end
    TA -- "bridge, ufw-scoped" --> SA
    SA --> P
    SA --> L
```

Alloy on the stack host grows two listeners bound to its declared bridge
address — `prometheus.receive_http` on `9009` and `loki.source.api` on
`3101` — and forwards what arrives into the same `remote_write` and
`loki.write` its own telemetry takes. Prometheus and Loki stay bound to the
tailnet address. A guest on the bridge can therefore push and nothing else:
not query its own series, not read another tenant's, not touch Grafana.

The ports are distinct from `9090`/`3100` on purpose. A ufw rule reading
`9090/tcp from 10.42.0.0/24` says "Prometheus is open to every tenant", and
it would not be true; the rule should say what it means.

Three declarations make it work, and the role checks for each:

| Declaration | Where | Fails how if missing |
|---|---|---|
| Static `ipv4_address` on the stack host | `infra/stacks/lab/machines.auto.tfvars` | no listeners are rendered; tenant agents retry forever and the not-reporting alert fires for them |
| `firewall_rules` for `9009/tcp` and `3101/tcp` from the bridge | same entry | listeners bind, ufw drops the packets — same symptom, see `sudo ufw status` |
| `OBSERVABILITY_STACK_ADDRESS` repository variable | GitHub → Variables | the tenant Builder run asserts before installing anything |

The address is declared twice — in the machines map and in the variable —
because the two readers cannot share a source: the stack binds to what its
own map says, and a tenant Builder run has an inventory the stack host is
not in. `NAS_SERVER` is the same shape for the same reason.

How the agent decides which route to take is the inventory: a host with a
jump host is on the management plane. That is the only signal available at
Builder time, and it is the right one — a host reached through the
hypervisor is by definition one the provider's tailnet cannot name.

`use_incoming_timestamp = true` on the log listener is not optional. The
default restamps every line at receipt, which puts a tenant's journal on the
stack host's clock and reorders anything that arrives after a retry.

## Alerting

Five rules ship in `roles/observability-stack/templates/alert-rules.yml.j2`,
provisioned as files for the same reason dashboards are.

| Rule | Fires when | `for` | severity |
|---|---|---|---|
| Guest is stopped but set to start on boot | Proxmox reports a guest down that is flagged `onboot` | 5m | critical |
| Backup is missing | a running guest the nightly should cover has no backup on PBS newer than 26 h — excluded guests come from the job itself | 30m | critical |
| Backup collector is stale | the stack host's PBS collector has not written backup ages for over an hour — counted from its last write, so a deleted textfile counts as stale, not as healthy | 15m | warning |
| Tunnel is down | cloudflared on the ingress host holds no connection to Cloudflare's edge, or its container is gone: every public hostname is Cloudflare's 530 — [ingress](./ingress.md#watching-the-tunnel) | 5m | critical |
| Container is restart-looping | a container restarted more than three times in fifteen minutes: the restart policy is keeping it alive rather than the container staying alive | 10m | warning |
| Container has vanished | a container that was running ten minutes ago is gone while its host's cAdvisor still reports — the container left, not the collector; one-off `docker compose run` containers (`…-run-<id>`) are left out | 10m | warning |
| Agent is not reporting | Proxmox says the guest runs, but no node metrics arrive | 10m | critical |
| Root filesystem almost full | `/` above `autolab_obs_alert_disk_pct` | 15m | warning |
| Memory nearly exhausted | available memory below `autolab_obs_alert_memory_pct` | 15m | warning |
| Workstation CPU busy for a long time | a `role="workstation"` host (quasar) above `autolab_obs_alert_workstation_cpu_pct` CPU; never fires while it is off — [workstations](./workstations.md#observability-since-2026-12-05) | 15m | warning |
| Proxmox storage almost full | a PVE datastore above `autolab_obs_alert_pve_storage_pct` | 15m | warning |

Thresholds are deliberately loose. An alert that fires routinely is one people
learn to close without reading, which is worse than no alert.

### Delivery

Rules decide *that* something is wrong. Delivery decides who finds out — and
without it "alerting" means a page you must already be looking at.

`notifications.yml.j2` provisions two contact points and a routing tree:

- **critical** → ntfy priority 5 (long vibration, pop-over), repeats hourly
- **warning** → ntfy priority 3 (normal), repeats every 6h
- **resolved** → priority 2 (silent), on both

The split is the entire point. A channel that interrupts you for a disk at 86%
is a channel you mute, and a muted channel delivers nothing when the thing it
was for finally happens.

Routing is on the `severity` label the rules already set, and the tree is
shallow on purpose: everything lands on *warning* unless explicitly labelled
critical, so a new rule that forgets its label still reaches you — quietly,
which is the safe direction to fail.

**Delivery does not use the tailnet.** It is an outbound HTTPS POST to a third
party, so it still arrives when the tailnet, or `jwst` itself, is the thing that
broke. An alert path sharing a failure domain with the thing it watches is not
an alert path. The cost is that alert *text* — hostnames like `sputnik` — leaves
your network. No IPs, credentials, or metric data do.

### Setting up ntfy

ntfy has no account and no API key. **The topic string is the entire
credential**: anyone who knows it can read your alerts *and publish to them*.
Hence random entropy rather than a memorable name, and hence a secret rather
than a variable.

```bash
# 1. Generate a topic. The random half is what makes it a credential.
echo "autolab-pulsar-$(openssl rand -hex 5)"

# 2. Store it. Never commit it.
gh secret set NTFY_TOPIC

# 3. Subscribe on the phone, then confirm the path end to end from the host.
curl -X POST https://ntfy.sh -H 'Content-Type: application/json' \
  -d '{"topic":"<topic>","title":"test","message":"delivery check","priority":5}'
```

On iOS, prefer the **PWA** — open `https://ntfy.sh` in Safari and Add to Home
Screen — over the App Store app. Upstream describes the native iOS app as
["very bare bones and quite frankly a little buggy"](https://docs.ntfy.sh/faq/)
and iOS development as paused.

### What ntfy cannot do

It has **no iOS Critical Alerts entitlement** ([issue
#1235](https://github.com/binwiederhier/ntfy/issues/1235), open since December
2024), so a priority-5 alert still obeys silent mode, Do Not Disturb, and Focus.
It will not wake you at 3am if your phone is set not to be woken.

That is acceptable while the lab holds nothing you would lose by sleeping
through, and not acceptable after it does. The migration is one file: rules,
severity labels, routing, and dashboards all reference a *receiver name*, not a
service. [Pushover](https://pushover.net/api) has held the Critical Alerts
entitlement since 2020 and supports emergency priority that re-notifies until
acknowledged; swapping to it means rewriting `notifications.yml.j2` and changing
one secret.

### Verifying an alert actually fires

A rule that has never fired is a rule you are trusting on its appearance. Stop
the agent on a VM that Proxmox still sees running — which exercises the whole
chain, including the PromQL join between hypervisor and guest data:

```bash
ssh <vm> sudo systemctl stop alloy
# ~5 min  : Prometheus lookback expires, rule -> pending
# ~10 min : `for: 10m` elapses, rule -> firing, notification sent
ssh <vm> sudo systemctl start alloy   # clears within one evaluation
```

Watch it without guessing:

```bash
curl -s http://<stack-host>:3000/api/prometheus/grafana/api/v1/rules \
  | jq -r '.data.groups[].rules[] | "\(.state)\t\(.name)"'
```

Recorded run: stopped 01:46:05Z, `pending` 01:51:59Z, `firing` 02:02:03Z,
`inactive` 20s after restart. Firing is slow and clearing is instant, by design
— sustained badness pages, a single healthy evaluation clears.

**All five rules have been fired deliberately and confirmed delivered**, not
merely reviewed. That exercise found one rule that could never fire at all, and
one whose notification body repeated its own title whenever more than one host
was affected. Both looked correct in the file. Thresholds for the two rules that
cannot be reached safely — memory and datastore capacity — were lowered
temporarily rather than driving a host to 90% memory or filling a datastore;
that exercises the query, the threshold, the `for` duration, the routing and the
delivery, leaving only a number that can be read.

### Verifying a snapshot restores

The timer copying files to the NAS proves a copy happened, not that the copy is
usable. `scripts/verify-prometheus-snapshot.sh`, run on the stack host, copies
the blocks into a throwaway Prometheus on a loopback-only port, queries inside
the block's own time window, and removes everything afterwards.

```
blocks restored: 2
restore instance ready: 200
block window: 00:01:06Z .. 04:06:25Z
  restored series for node_load1: 1
  restored series for pve_up: 8
  restored series for up: 3
```

Non-zero series counts are the result. The container runs as `nobody`, so the
script chowns the copied blocks to uid 65534 — a root-owned data directory is
unreadable to it and Prometheus starts with an empty database rather than
failing, which would read as a lost snapshot.

## The homepage

`http://jwst.<tailnet>:8080` — the Singularity design (`docs/design/`), a
scroll-driven monochrome page: scroll through the black hole and the lab's
services and guests appear, each with a live dot, plus a three-line feed.
Static files served by nginx from the observability compose, bound to the
tailnet address like everything else here. The data is one file:
`status.json`, written every minute by `autolab-obs-digest --status` from
the same Proxmox, PBS and Grafana sources the digest reads.

Rows: the links declared in `autolab_obs_homepage_links` (a `check` gives
a link its dot: `http` counts any answer below 500, `tcp` a connect) and
every non-template guest from Proxmox with its newest backup age. Feed:
the last vzdump, alerts firing, hosts reporting. A `status.json` older than
five minutes is called out on the page itself rather than shown as current.

## The morning digest

Alerts say what is broken. The digest says what did not happen: one ntfy
message a day, 06:00 stack-host time, from `/usr/local/bin/autolab-obs-digest`
on a systemd timer.

```text
AUTOLAB · Sun 21 Sep                        ← "· N to look at" when anything is ✗
Backup · last vzdump Sun 02:00 OK (41 min)
  sputnik 4h · jwst 4h · ark 4h · qnta-mgmt 4h · qnta-test 4h
  ✗ stale (>26h): …        ✗ never backed up: …
Storage · ark 12% of 1.8T · local-lvm 61% of 200G
Hosts · 5 reporting · jwst /16% m22% · ark /9% m31% · …
Alerts · none firing
```

Sources: the read-only Proxmox token (last `vzdump` task, storage usage),
**PBS itself** for the backups (newest snapshot per guest, its verification
state, failed verify jobs) through a `digest@pbs!obs` token holding only
`DatastoreAudit`, Prometheus (root disk and memory per host), and Grafana's
alert list. PBS is asked directly because Proxmox's own listing of backup
volumes demands `Datastore.AllocateSpace` and `VM.Backup` — write-capable
privileges a monitoring token should not hold. The PBS token is generated
by PBS on the backup host, kept there root-only, and handed to the stack
host by the backup playbook; the digest pins ark's certificate fingerprint.
No GitHub secret. Priority 2 (silent) when everything is fine, 3 with a ⚠️ tag
when a line has a ✗; tap-through opens Grafana. Each section fails on its
own and says so in the message — a digest that reports "backups:
unavailable" is the point, a digest that does not arrive is the failure
nobody notices.

`autolab_obs_digest_*` in `roles/observability-stack/defaults` sets the
time, the backup storage name and the staleness threshold (26 h: a nightly
plus two hours of slack). A changed script sends one digest immediately,
echoed into the play, so a deploy proves itself.

## Containers

Every Docker host collects two more streams, and only Docker hosts do:

| | what | where it lands |
|---|---|---|
| logs | each container's stdout, read through the Docker API | Loki, `{job="docker"}`, labelled `container`, `project`, `service`, `host` |
| metrics | per-container CPU, memory and network | Prometheus, the `container_*` series |

The labels are Compose's project and service rather than the container id,
because those survive a container being recreated and the id does not. The
logs go to Loki, so they outlive the container: a crash loop is still
readable after the fifth restart, and on the stack host it sits beside the
journal for the same minute.

cAdvisor runs as a container on each Docker host, publishing on loopback for
that host's Alloy alone. Alloy's embedded cAdvisor exporter was tried first
and is the wrong tool here: as the sandboxed `alloy` service it could read
systemd's cgroups but not Docker's, so it produced 25 units and 680 series
without a single container. The container is privileged and mounts the
host's cgroup tree, which is what reading container accounting actually
requires.

`--docker_only` keeps the systemd cgroups out, twelve metric groups are
disabled, and `store_container_labels` is off with two labels named
instead — on, every Compose config hash becomes a metric label and each
redeploy orphans a whole series set. This Prometheus has a 2 GB cap to live
within.

Alloy reaches the daemon socket by being in the `docker` group, the same way
it reads the journal through `systemd-journal`. The socket's mode is
unchanged and nothing else on the host gains access.

**Container logs are bounded at the source too.** Docker's json-file driver
does not rotate by default, so one chatty container fills the disk and the
first symptom is the host rather than the container. `docker-host` writes
`max-size` and `max-file` into `daemon.json`; the daemon is reloaded rather
than restarted, because the options are read when a container is created and
a restart would stop every container on the host to achieve nothing.

### The container dashboard

*Autolab — Containers* shows CPU, memory, network and restarts per
container, with that selection's logs underneath from Loki. Two variables:
host and container, both multi-select, the second narrowed by the first.

The restarts panel is the one worth watching. A container appearing there
repeatedly is crash-looping, and its logs are in the panel below it — which
they would not be without collecting them off the host, because a recreated
container takes its own logs with it.

## Things that will mislead you

**Editing a dashboard in the UI rewrites it as schema v2.** With dynamic
dashboards enabled, Grafana converts a v1 dashboard to
`dashboard.grafana.app/v2` on save, so a one-word title change arrives as a
thousand-line diff and the file no longer resembles what was committed. Nothing
is lost and the panels are unchanged; review these diffs by opening the
dashboard rather than by reading the JSON.

**A change to the Builder workflow deploys nothing.** The push trigger is
filtered to `builders/ansible/**`, so a fix to the deploy mechanism itself sits
on main doing nothing until some unrelated change triggers a run. That is mostly
right — CI edits should not reconfigure the fleet — but it means a broken
workflow change is not exercised at merge time. Dispatch the workflow manually
after changing it.

**The readiness gate is scoped to the run, and that is deliberate.** It once
checked every host in the inventory regardless of `--limit`, so one powered-off
VM blocked deploys to every healthy one and `--limit` could not route around it.
The failure was backwards: a host going down is when you most need to push
changes to the rest. It now resolves the limit through ansible itself, and fails
loudly when a pattern matches nothing rather than checking zero hosts and
reporting success.

**A new guest paged for a missing backup three times on its first evening.**
"No backup newer than 26 h" is also true of a guest created four hours
ago. The rule now also requires the exporter to have seen the guest for at
least the threshold, so a first nightly gets to happen before anyone is
paged about it.

**Anonymous off means the digest is logged out too.** The morning digest
and the homepage's status writer read Grafana's alert list, anonymously
until Grafana went public. The role now makes a Viewer service account and
one token through the API with the admin password, kept in
`/etc/autolab/obs-digest-grafana.env` next to the PBS token; the first
digest after the switch read `alerts: unavailable (HTTP Error 401)`.

**A rule that remembers for exactly as long as it waits cannot fire.**
"Container has vanished" compared the containers seen ten minutes ago
against the containers seen now, and then required that difference to hold
for ten minutes — so the evidence expired at the moment the rule was
finally allowed to act on it. Tested by removing a container: the
expression matched, the alert never fired. The comparison now looks back an
hour, which is long enough to page and to notice the page. A `for` duration
is a floor on how long the *condition* must remain true, so whatever
supplies that condition has to outlast it comfortably.

**`container_start_time_seconds` is creation time, not start time.** The
obvious way to count container restarts does not count them: cAdvisor
reports when the container was created, and Docker restarting a container
does not recreate it, so the value never moves. Proven with a deliberate
crash-looper — Docker's own `RestartCount` reached 35 while
`changes(container_start_time_seconds[15m])` read 0 throughout. A restart
does recreate the container's cgroup, which resets its CPU counter, so
`resets(container_cpu_usage_seconds_total[15m])` is the signal that works.
It undercounts a little (10 against roughly 20 real restarts in the window,
because restarts between two scrapes merge), which is fine for a threshold
and would not have been fine for a number anyone quoted.

**A container that dies faster than the scrape interval is invisible.** The
first version of that crash-looper exited every 4 seconds, and cAdvisor at a
15-second interval mostly caught it stopped: 2 samples in 20 minutes, no
usable series at all. Anything that restarts faster than the scrape cannot
be measured by the scrape; it shows up as a gap, not as a count.

**The homepage was a scene before it was a page.** Its intro is driven by
scroll position inside a sticky `100vh` stage with `overflow: hidden`, which
is fine while the list fits: once it does not, the rows past the fold cannot
be reached at all, and scrolling up to look for them rewinds the animation
instead. On a phone that is the whole experience. It now becomes a plain
scrolling document when the viewport is narrow, when the reader asks for
less motion, or when the list outgrows the screen — and the scene still
plays, on a clock rather than on scroll, because the animation was the point
of the page and losing it was not an acceptable fix.

**A timestamp written on the server is in the server's timezone.** The
homepage's feed read an hour ahead of the person looking at it: the stack
host keeps Eastern time, the person holding the phone is in Central, and the
lines were formatted where they were written. Times now travel as epoch
seconds and are rendered in the browser, which is the only place that knows
where the reader is. The clock in the corner was always right, which is what
made the mismatch look like a bug in the feed rather than in the timezone.

**A fixed canvas swallows every click beneath it.** Pinning the starfield
behind a scrolling page needs more than `position: fixed`: a positioned
element paints above static content, so the sky covered the list and nothing
on the page could be clicked — noticed first on the theme button, true of
every link. `z-index` on both, and `pointer-events: none` on the canvas.

**A staggered reveal with a fixed step stops revealing.** The same page
scrambled each label in turn at `r - i * 0.045`, which reaches 1 only for
the first fourteen nodes: every row after that stayed scrambled permanently,
and the lab grew past fourteen without anyone connecting the two. The step
is now derived from the number of nodes, so the last one always lands.

**Ansible renders templates with `trim_blocks`, a bare Jinja environment
does not.** A compose file assembled from one included fragment per service
parsed cleanly locally and arrived on the host with every service glued onto
the previous line: Ansible trims the newline after a block tag, and Jinja
drops each included template's trailing newline, so the two together leave
nothing between fragments. Rendering checks are worth running with
`trim_blocks=True` — or, as here, with the separator before the fragment
rather than after, which holds whatever the settings are.

**A loopback scrape labels every host the same.** A target's address becomes
its `instance`, and `127.0.0.1:8081` is the same string on every machine, so
each host's containers arrived indistinguishable from the next host's and
joined to nothing — node_exporter's series use the host name. Targets
written by hand name their `instance`.

**`docker_compose_v2` with `state: restarted` creates nothing.** Restart acts
on containers that already exist, so the first run on a host — where the
project has never been up — restarts nothing, creates nothing, and reports
`ok`. cAdvisor was declared, templated and absent for a deploy because of
it. `state: present` runs `up -d`, which also recreates a service whose
config changed, so the conditional was pointless as well as broken.

**Cloudflare answers a bare Python client with 403, and 403 reads as "up".**
The homepage probes count any status below 500 as reachable, which is right
for a login page and wrong for Cloudflare's browser-integrity check, which
rejects Python's default User-Agent before the tunnel is consulted. The
first tunnel fire test showed the *Pocket ID* row green while every public
name was serving 530. The probe now sends `autolab-status/1.0`.

**Anonymous viewing ends when Grafana goes public.** It was deliberate while
the tailnet was the only way in. Once `GRAFANA_OIDC_CLIENT_ID` is set the
ingress phase routes `grafana.<zone>` through the tunnel, and the same
switch turns anonymous viewing off everywhere and turns Pocket ID login on.
See [ingress](./ingress.md#grafana).

**`noDataState` defaults to firing when healthy.** Grafana treats an empty
result as a fault. Most of these rules return series *only* when something is
wrong, so the default fires them precisely when nothing is. They set
`noDataState: OK`; genuinely missing metrics are caught by "Agent is not
reporting", whose whole job that is.

**`inactive` means healthy.** Grafana's rule list shows every rule's state, and
five rules sitting at `inactive` is the correct steady state, not five silent
failures.

**HTTP 200 from ntfy does not mean your phone buzzed.** It means ntfy accepted
the message. APNs delivery, the iOS app's known flakiness, and your own Focus
settings all sit downstream of that 200. Confirm on the device.

**Provisioning the policy tree replaces all of it.** Grafana treats the
notification policy tree as one resource, so this file overwrites the default
email policy entirely. Deleting the file does not restore what it replaced —
Grafana keeps the last provisioned tree. That is why no topic means the file is
*removed* rather than rendered empty: an empty tree would route nowhere while
looking configured.

**A container-readable file is not a root-readable file.** Grafana runs as uid
472 and the Proxmox exporter as uid 101. A `0600` root-owned file looks like
the careful choice for something holding a credential, and neither process can
read it. For Grafana this is not a degraded feature — provisioning failure is
fatal, so it crash-loops on startup:
`Failed to provision alerting: ... permission denied`.

**A green deploy does not mean the stack is up.** `docker_compose_v2` with
`state: present` succeeds once containers are *created*, not once they are
healthy, so a crash-looping Grafana leaves a passing workflow behind it. The
role waits on `/api/health` for exactly this reason. `docker logs <name>` is
no safety net either — with the wrong container name it prints
`No such container` to stderr, and a grep for error patterns filters that away
into a clean-looking result.

**Grafana custom webhook payloads accept basic Go text/template control flow,**
but the payload parser rejects variable declarations and assignment. Keep the
multi-alert fallback explicit and pipe every string value through `data.ToJSON`
for correct escaping; do not rely on unsupported or unverified helpers such as
`sub`.

**Setting `GF_SECURITY_ADMIN_PASSWORD` does not change an existing password.**
Grafana consults it only when it *creates* the admin user, so on any host that
has already run, the variable is set, ignored, and `admin`/`admin` keeps
working. The environment looks configured and the login is unchanged. Only
`grafana cli admin reset-admin-password` alters an existing account, which is
why the role runs it rather than trusting the variable.

**A tailnet IP is not a stable link.** Addresses belong to devices, so
destroying and recreating a VM produces a new one. A notification whose click
target was baked with the IP still opens, still shows no error, and reaches
nothing. Anything a human follows later uses the MagicDNS name; only container
port bindings use the address, because those are evaluated at deploy time.

**A GitHub release tag is not a registry tag.** `grafana/grafana-oss` stopped
publishing after 13.0.2 while GitHub kept tagging releases, so a version that
plainly exists upstream fails the pull with `manifest unknown`. Images come
from `grafana/grafana`, which is the same OSS build and is current. Check the
registry before bumping a pin, not the release page.

**`loki.source.journal` names the job after itself.** The component sets `job`
to `loki.source.journal.journal` and its own `labels` block cannot override it,
so `{job="journald"}` matches nothing while logs arrive normally under a label
nothing queries. The value only sticks if it is relabelled downstream. `unit` needs the opposite treatment. It comes from `__journal__systemd_unit`,
and `__journal_*` labels exist only *inside* the journal source — they are
stripped before entries reach anything downstream. So `job` must be set after
the component and `unit` must be extracted within it, using a `loki.relabel`
block that exports rules rather than receiving entries.

Grouping by a label that does not exist returns one series rather than none, so
a dashboard panel drew a single meaningless line and a query validator counted
it as returning data.

**A PromQL comparison keeps the value it matched.** `pve_up == 0` filters to
stopped guests and returns `0` for each, so a `gt 0.5` threshold on top of it
can never fire. The rule selected exactly the right guest and then evaluated it
as healthy, and nothing about the query, the series count or the rule listing
looked wrong. Assert on a metric whose matching value is truthy — here
`pve_onboot_status == 1 unless on(id) pve_up == 1`, which returns 1.

**A rename is a duplicate series, and a query error is an alert.** A restore
test creates its guest as `VM 102` and renames it `sputnik-restore-test`; both
`pve_guest_info` series sit in the staleness window under one `id`, so every
rule that joins guest names fails with *many-to-many matching not allowed* for
the whole run. `max by (id, name)` cannot fold two names. With
`execErrState: Error`, a failure that outlasts the rule's `for` pages as
`DatasourceError`, so a monthly restore-all would have paged monthly. Observed
live during the first `all` run: two rules at `health=error`, both `pending`.
The joins now drop names no managed guest has
(`autolab_obs_transient_guest_names`).

**A textfile that is deleted is not a textfile that is stale.** With the
metrics gone, `time() - max(collector_timestamp)` returns nothing, and
`noDataState: OK` calls nothing healthy — the stale warning could only fire
when the file stayed behind with an old value. Meanwhile `Backup is missing`
lost `autolab_backup_excluded` along with everything else and paged for ark
too. Observed live in the fire test. Both rules now read the textfile through
`last_over_time(...[7d])`, so they judge the collector's last facts until it
writes again.

**`CommonAnnotations` is empty whenever instances disagree.** Grafana populates
it only with annotations identical across every alert in the group, so a rule
firing for one host carries its summary and the same rule firing for three
carries nothing. A notification built on it degrades exactly when the situation
is worst. The template now falls back to listing the alerts' own summaries,
capped at six, so "2 instances affected, open Grafana" became two lines saying
which two. Nothing in that fallback uses a function outside Go's builtins —
`sub` was in the first draft and was removed unshipped, because a notification
template that fails to render is an alert that never arrives. Observed live: "Proxmox storage almost full" arrived as
*"storage/xps-pve/local is 19% full"* while "Memory nearly exhausted", firing
for two hosts, arrived as *"Memory nearly exhausted"* and nothing else.

**Git Sync can record a commit as synced without importing it.** The sync is
incremental: it applies the diff between the last synced ref and the new one.
Restart Grafana inside that window — a deploy will do it — and the ref advances
while the resources do not land. Every poll afterwards logs *"skip sync on
interval as the latest ref matches the last synced ref"*, and the status reads
`state: success`, `healthy: true`, with a resource count quietly lower than the
number of files. The file listing under `/files/` still shows everything,
because that reads the repository rather than what was imported. Force a full
resync from the folder's sync control, or make the files differ so the next
diff contains them.

**Agents must start after the backends.** `prometheus.remote_write` retries
indefinitely and recovers on its own; `loki.write` gives up — *"no retries left,
dropping data"* — and does not resume when the backend appears later. The
failure is asymmetric, so metrics look healthy while logs are silently absent.
The playbook runs the stack play first and waits for both backends to report
ready.

**`cache_valid_time` can skip the refresh you just needed.** It means "skip the
update if the cache is younger than this", and `harden.yml` refreshes the cache
minutes earlier in a normal run. A repository added immediately before a package
install is therefore never fetched, and the package appears not to exist. After
adding a repository the refresh has to be unconditional.

**`docker.io` ships no Compose.** Debian packages Compose v2 separately as
`docker-compose`, installed at the CLI plugin path. Without it
`community.docker.docker_compose_v2` refuses to run at all.

**A Proxmox token can authenticate and still be denied everything.** With
privilege separation its permissions are the intersection of the user's and the
token's, so granting only the token yields an empty set. The failure is
`403 Sys.Audit` while `pveum acl list` shows a correct-looking grant. Check
`/access/permissions` — `{"data":{}}` is the tell.

**`apt_repository` needs gpg.** It shells out to `gpg` or `apt-key`, neither
present on a minimal Debian 13 image, and `apt-key` is removed from Debian
entirely. `deb822_repository` writes the sources file directly and is the native
format on this release.

**Docker autostarts the stack before the tailnet address exists.** `restart:
unless-stopped` containers are started by dockerd at boot, and every published
port binds to the tailnet address, which tailscaled has not configured yet — so
a reboot leaves Grafana, Prometheus and Loki exited with
`cannot assign requested address` while pve-exporter, which publishes no host
ports, keeps running and makes the outage look partial.
`autolab-observability.service` owns the boot path instead: it waits for the
address on `tailscale0` and runs `docker compose up -d`, which is a no-op when
the stack is already up; the restart policy stays the crash backstop. A
`docker.service` drop-in would not fix it — `After=tailscaled` orders on the
daemon running, not on the address being configured.

## Related docs

- [NAS storage](./nas-storage.md) — where snapshots land
- [Naming](./naming.md) — why the stack host is called `jwst`
- [GitHub secrets & variables](./github-secrets-variables-reference.md)
