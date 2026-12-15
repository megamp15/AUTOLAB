---
tags: [gitops, docker, dockhand, registry, diun, code-server, services]
status: draft
audience: operator
---

# Container services

The tooling the lab runs for itself: a UI to operate containers, a registry
to hold the images CI builds, and something to say when a pinned image has a
newer tag. Not the applications the lab exists to run — those are a tenant's
business — and not monitoring, which is [observability](./observability.md).

## Choosing what runs

One list in the machines map decides it:

```hcl
builder = {
  docker_enabled = true
  services       = ["dockhand", "registry", "registry-ui", "diun"]
}
```

The role knows its catalog (`autolab_service_catalog`) and refuses a name it does not know,
by name, rather than failing halfway through rendering. Each is its own
template in `roles/container-services/templates/services.d/`, assembled into
one Compose project on the host. Removing a name removes its container on
the next run (`remove_orphans`), and moving the whole set to another machine
is that line in another machine's map.

Pinned versions, like every image in this lab. Diun reports a newer tag; the
bump is a pull request.

| service | what it is for | port on the tailnet |
|---|---|---|
| `dockhand` | operating containers — restart, exec, inspect, volumes, images | 9000 |
| `registry` | images built in CI, pushed and pulled inside the lab | 5000 |
| `registry-ui` | seeing what is in the registry without curl | 8082 |
| `diun` | a notification when a pinned image has a newer tag. Never updates anything | — |
| `code-server` | on the workstation [quasar](workstations.md): browser-based VS Code, up while the desktop is on — see [below](#code-server) | 8443 |
| `t3` | on the workstation [quasar](workstations.md#t3-code): T3 Code's server beside code-server (same image, home and workspace); no passkey, T3's own pairing tokens | 3773 |
| `immich-ml` | on the workstation [quasar](workstations.md#immich-machine-learning): Immich's machine learning on the desktop's GPU, for Immich on the NAS. No name and no login: the NAS reaches the port on the tailnet address | 3003 |
| `adventurelog` | on [nebula](nebula.md): a travel log that pulls its photos from Immich, Pocket ID sign-in — see [adventurelog](adventurelog.md) | 8098 |
| `forgejo` | on [nebula](nebula.md): the lab's git host — mirrors of upstream and our forks, Pocket ID sign-in — see [forgejo](forgejo.md) | 8100 |
| `karakeep` | on [nebula](nebula.md): bookmarks that fetch the page and the video and tag themselves, Pocket ID sign-in — see [karakeep](karakeep.md) | 8107 |
| `sure` | on [nebula](nebula.md): personal finance — see [apps](apps.md) | 8104 |
| `jellyfin` | on aurora: plays the films and shows on the NAS, its own sign-in — see [media](media.md) | 8110 (tailnet), 8096 (home network) |
| `jellyfin-public` | on aurora: Jellyfin's door to the internet for friends (Traefik and dynamic DNS), US only, fail2ban — see [media](media.md) | 443 on the home address, forwarded by the router |
| `prowlarr` | on aurora: the indexers, handed to Sonarr and Radarr, behind the passkey — see [media](media.md) | 8111 |
| `sonarr` | on aurora: finds and files shows, anime and dramas, behind the passkey — see [media](media.md) | 8112 |
| `radarr` | on aurora: finds and files films, behind the passkey — see [media](media.md) | 8113 |
| `bazarr` | on aurora: subtitles for the library, behind the passkey — see [media](media.md) | 8114 |
| `sabnzbd` | on aurora: Usenet downloads, behind the passkey — see [media](media.md) | 8115 |
| `qbittorrent` | on aurora: torrents, out through Mullvad by Gluetun, behind the passkey and its own login — see [media](media.md) | 8116 |
| `lidarr` | on aurora: finds and files music, behind the passkey — see [media](media.md) | 8117 |
| `seerr` | on aurora: browse what is trending and request it, sign-in with Jellyfin accounts — see [media](media.md) | 8118 (tailnet), 5055 (home network) |
| `recyclarr` | on aurora: copies TRaSH Guides' quality profiles into Sonarr and Radarr daily; no page — see [media](media.md) | none |
| `rustdesk` | remote desktop between your own machines, tailnet only, key-enforced — see [rustdesk](rustdesk.md) | 21115-21117 (TCP), 21116 (UDP) |
| `qr` | QR codes whose destination can change after printing; the admin page is public behind the passkey at `qr.<zone>`, with no `*.lab` name — see [qr](qr.md) | 8097 (admin) |
| `paradigm-tunnel` | the connector for the tunnel in the Paradigm Prints Cloudflare account — see [qr](qr.md) | — |
| `cosmos` | the owner's personal hub: gateway, API and Postgres, Pocket ID admins only — see [cosmos](cosmos.md) | 8105 |
| `novaflix` | a private tracker of what a few friends watch, our own app: public gateway, server and Postgres; it signs its own users in, at `novaflix.<zone>` with no `*.lab` name — see [novaflix](novaflix.md) | 8108 |
| `novaflix-admin` | the same app's account management, which the public gateway does not answer; tailnet-only behind the passkey — see [novaflix](novaflix.md) | 8109 |
| `hermes` | the owner's agent on WhatsApp, working in a checkout of the notes vault; 8106 is its dashboard behind the passkey, 8121 its API (`hermes-api`), which Sure's chat calls with the finance profile's key — see [hermes](hermes.md) | 8106, 8121 |
| `hindsight` | shared memory for the owner's agents, one bank per project; 8119 is the control plane behind the passkey, 8120 the API agents call with its key — see [hindsight](hindsight.md) | 8119, 8120 |

## Where they are reachable

Ports bind to the host's tailnet address, nothing else. Docker writes its own
iptables rules ahead of ufw's, so binding `0.0.0.0` would reach the LAN
whatever the host firewall says — the same reason the observability stack
binds this way.

The tailnet is the boundary, exactly as it is for Prometheus and Loki:
reaching these ports at all means being on the tailnet and passing its ACL.
Tenants are on another tailnet and cannot see them. Names under
`*.lab.<zone>` with the passkey login in front are routed automatically.

**Dockhand holds the Docker socket**, which is the whole point and the whole
risk: it can do anything the daemon can. It is for operating what these roles
define, not for defining it. A stack deployed from Dockhand's UI exists
nowhere in git and will be overwritten or orphaned by the next Ansible run.

**The registry has no authentication**, on purpose and for now: the tailnet is
the gate, and `docker login` is not a browser, so it cannot use the passkey
login that fronts everything else. Pushing from CI, or letting a tenant pull
over the management bridge, both need an htpasswd credential first — neither
is true yet.

## Names and the login

Each service with a UI gets `<name>.lab.<zone>`, a real certificate, and the
same passkey session as everything else — Traefik's OIDC middleware, from the
catalog's `login: plugin`. Turning a service on in the machines map is
therefore enough: the route appears with it.

Access details:

- **Dockhand is restricted to Pocket ID admins.** Its backend publishes no
  port. An nginx sidecar accepts traffic only with a random upstream token
  added by Traefik after the Pocket ID check. Direct tailnet requests get 403.
  The old Portainer data volume remains available for rollback. See
  [operations](operations.md#dockhand).
- **The registry answers `docker`, not a browser.** `docker login` and
  `docker push` cannot complete a passkey challenge, so `registry.lab.<zone>`
  skips the middleware. The name still earns its keep: Docker refuses a
  plain-HTTP registry unless every client carries an `insecure-registries`
  entry, and this one has a real certificate. The tailnet is the gate, as it
  is for Prometheus.

The port and the login mode live once, in `playbooks/group_vars/all.yml`,
because two roles on two different machines have to agree on them: the
services host publishes the port, and the ingress host routes to it.

## code-server

**On the workstation quasar**, up while the desktop is on
([workstations](workstations.md#what-runs-on-quasar)). It left jwst on
2026-11-26: capped at 3 GB on a 7.5 GB VM that also holds the observability
stack, it filled its cap on opening. On quasar it has 8 GB and 8 threads (host
variables in the workstations inventory), and a `paradigm-prints` workspace
made by the run, with its clones made by hand. jwst's old state under
`/opt/autolab/services/code-server` is left on disk, not deleted.

What follows holds wherever it runs; the limits named are jwst's defaults.

**code-server is intentionally different from Dockhand.** It is reached at
`code-server.lab.<zone>` through the tailnet-only Traefik listener and Pocket ID
middleware; it binds only its host's tailnet address on port 8443. Its workspace is
`/opt/autolab/services/code-server/workspace`, owned by `megamp15`. The
sibling `home` directory is the container's whole `/home/coder`, where the
CLIs keep their logins (`~/.claude.json`, `~/.codex`, `~/.gitconfig`), and
`config`, `data` and `cache` are mounted over it for settings, extensions and
the rest of the editor's state. Everything is mounted, because the image's own
`/home/coder` belongs to uid 1000 and an unmounted path is both unwritable and
lost on the next image bump. The container runs with megamp15's UID/GID so
files remain normal operator files. It uses `--auth none` because Pocket ID and
the tailnet are the authentication boundary; it does not expose a public
hostname. It deliberately has no Docker socket and does not mount the host's
`/home`: browser editing should not grant daemon control or expose the
operator's real home directory.

**The editor's image is built on its host, not pulled.** The role writes
`code-server/build/Dockerfile` from the stock image plus the tools that should
survive a rebuild: `gh`, Node, the Claude Code, Codex, opencode and pi agent
CLIs, Chromium with a virtual display for the ChromeX browser extension. The
image's tag is a hash of that build context, so a version bump in
`defaults/main.yml` is a new tag and Compose builds it on the next run.
Installing from the terminal still works, but lasts only until the container is
recreated; anything worth keeping belongs in the Dockerfile. Extensions follow
the same rule through `autolab_services_code_server_extensions`, installed from
Open VSX by pinned version. By default the container is capped at 3 GB and 3
cores, sized for jwst, which also runs the observability stack: the editor is
what gets slowed or killed, never the thing that says why. A host gives it more
with `autolab_services_code_server_memory` and `_cpus`.

**Projects.** `autolab_services_code_server_projects`, per host, makes a
folder per project under the workspace, a `<NAME>.code-workspace` listing its
repositories (written once, then the editor's), and clones each missing
repository with the owner's own GitHub login from the editor's terminal;
without one the run says so and clones nothing. The agents' instructions and
memory routing are seeded with it. quasar's layout and the one-time steps:
[workstations](workstations.md#the-projects).

**Agents can read Grafana.** The image carries
[mcp-grafana](https://github.com/grafana/mcp-grafana), and the container's
environment has `GRAFANA_URL` and `GRAFANA_SERVICE_ACCOUNT_TOKEN` from
`/etc/autolab/grafana-agent.env`, which the observability role writes on the
Grafana host (jwst; on quasar the file is absent and the variables are unset): a **Viewer** service account, `autolab-agent`. An agent can
search dashboards, run PromQL and LogQL, and read alert rules and their state,
and change nothing; dashboard changes go through `grafana/dashboards` in git.
Register it once per agent, from the agent's terminal:

```sh
claude mcp add --scope user grafana -- mcp-grafana
codex mcp add grafana -- mcp-grafana
```

From a laptop on the tailnet the same token works:
`ssh jwst sudo cat /etc/autolab/grafana-agent.env`, then run `mcp-grafana`
with those two variables set. To rotate, delete the file and the token under
Grafana → Administration → Service accounts → `autolab-agent`, then rerun
observability and services.

## Diun

It watches every running container on the host and compares the image's tag
against its registry, on a schedule, and publishes to the same ntfy topic as
the alerts. It never pulls and never restarts anything: versions are pinned
in git, and an image that changed underneath you is the thing this lab is
built to avoid. The notification is the input to a pull request.
