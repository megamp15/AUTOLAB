---
tags: [gitops, workstation, wsl, tailscale]
status: draft
audience: operator
---

# Workstations

A **workstation** is a Linux environment on a machine a person sits at — today
WSL2 Ubuntu on the owner's desktop, `quasar` — that is part of the lab while
that machine is on and simply absent while it is off. It is where editing and
heavy builds happen: it has the desktop's CPU, memory and GPU, which no VM
here can spare.

It is declared in `builders/ansible/inventories/workstations/hosts.yml`,
configured by `playbooks/workstation.yml` through workflow **13 -
Workstation**, and tagged `tag:autolab-ws` on the tailnet.

## How it differs from a VM

| | VM (`tag:autolab-vm`) | workstation (`tag:autolab-ws`) |
|---|---|---|
| created by | OpenTofu | a person, by hand |
| inventory | generated from OpenTofu output, `linux_servers` | committed, `workstations`, **not** in `linux_servers` |
| configured by | `05`, on merge for observability | `13`, dispatched by hand while it is on |
| off | an outage | normal |
| baseline | `harden.yml` | `workstation.yml`: base-linux, gitops-user, admin-users, motd |
| Docker and container services | `05` `docker`, `services`, from the machines map | the same roles, in `workstation.yml`, from `autolab_builder` in the inventory |
| monitored | yes: metrics, logs, every alert rule | yes: metrics, logs, threshold alerts (memory, disk, CPU, containers) only **while it is on**; nothing alerts when it is off |
| backed up | yes | no: its code lives in git |

Left out of the baseline, on purpose:

- **ssh-hardening, fail2ban** — no sshd listens. Access is Tailscale SSH only.
- **firewall** — WSL2 in its default NAT mode is not reachable from the LAN at
  all, and inbound traffic arrives only on `tailscale0`. ufw inside WSL2 is
  untested here.
- **updates-report** — a host that is off for a day would raise "Updates
  report is stale" every night.
- **reboot** — rebooting a WSL distro stops it, and nothing inside it brings it
  back; the desktop's keep-alive task does, at the next logon.

Not in `linux_servers` because `05` deploys observability to `limit=all` on
every merge and fails on any host it cannot reach.

## Observability (since 2026-12-05)

The owner wanted the workstation in Grafana and on ntfy like the rest of the
lab, which reverses the earlier "no observability here" choice. The same
`observability-agent` role a VM gets runs from `workstation.yml` (tag `obs`):
Alloy ships host metrics, the journal and Docker's containers (cAdvisor) to
jwst. It ships to `jwst` by name (`autolab_builder.observability.ship_to`),
as the edge machines do, because the stack host is not in this inventory.

Every series and log line carries `role="workstation"`
(`autolab_obs_external_labels` in the inventory).

| on | what happens |
|---|---|
| Grafana | quasar appears in *Autolab / Hosts* and *Containers* by itself (`label_values(node_uname_info, instance)`). Memory there is `MemAvailable`, so Linux's file cache is not counted as used. A monitor that shows "96% RAM" on quasar counts the cache. |
| memory, root disk | the lab's rules (*Memory nearly exhausted*, *Root filesystem almost full*) cover it like any host |
| CPU | *Workstation CPU busy for a long time*: above 90% for 15 minutes, `role="workstation"` only |
| containers | *Container is restart-looping* and *Container has vanished* cover its Docker |
| off | no alert. The rules above treat no data as OK; *Agent is not reporting* only reads Proxmox guests; *Container has vanished* needs cAdvisor up on that host; there is no updates report to go stale |

A change to the agent applies with `13`, `tags=obs`, `confirm=check` then
`apply`, while the desktop is on; `05 observability` never reaches it.

## The Kanban board in code-server

The *Kanban Markdown* extension keeps its board as plain files in the
repository open in the editor: `.devtool/features/<status>/<card>.md`, one
markdown file per card with YAML front matter (`id`, `status`: backlog, todo,
in-progress, review, done; `priority`, `assignee`, `dueDate`, `labels`,
`order`, `created`, `modified`) and the card's text under a heading. Claude
Code, Codex and OpenCode read and edit those files like any other: moving a
card is changing its `status` (and its folder). The board refreshes when a
file changes.

## What runs on quasar

```text
 browser ── code-server.lab.<zone> ── Traefik (passkey) ──┐
 T3 apps ── t3.lab.<zone> ─────────── Traefik (no passkey) ┤ tailnet
                                                          ▼
 quasar ─ Docker ─ code-server :8443 ┐ one image, one home (~/.t3, logins),
                 └ t3          :3773 ┘ one workspace:
                                       ~/workspace/{AUTOLAB,COSMOS,QNTA,PARADIGM}/<repo>

 Immich on the NAS ── quasar:3003 (tailnet) ── immich-ml ── the GPU
```

| service | what | see |
|---|---|---|
| `code-server` | browser VS Code, 6 GB and 8 threads of the desktop | [services](services.md#code-server) |
| `t3` | T3 Code's server: threads run by Claude Code, Codex and OpenCode in the same home and workspace, 4 GB and 6 threads | [below](#t3-code) |

| `immich-ml` | Immich's machine learning on the GPU, for Immich on the NAS, 4 GB | [below](#immich-machine-learning) |

Paradigm Prints' own services (its Hindsight, its Hermes) do **not** run here:
they run on Paradigm's own infrastructure, a separate WSL distro on the same
desktop managed by `paradigmprints/infra`. quasar only holds checkouts of
Paradigm repositories in the editor, as it would any repository.

Its services are declared twice, and `scripts/test_remote_services.py` keeps the two
equal: `autolab_builder.services` in the workstations inventory says what the
workstation runs, and `autolab_remote_services` in `group_vars/all.yml` tells
jwst's ingress, home and dash where to find them.

**On home** quasar has its own row under "workstations" (on while
code-server's health path answers), and the Architecture tab draws its
desktop, mahir-pc, beside the Proxmox nodes with a tailnet wire only. Paradigm's
distro is shown there too, as a tenant row ("not watched": jwst cannot reach
Paradigm's tailnet) and a dashed block on the desktop, because it shares the
desktop with quasar. Both come from `autolab_obs_homepage_workstations`.

**While the desktop is off** the name answers 502, and its row on home and
its tile on dash are red. Nothing else happens: no alert rule reads those
rows, and no rule alerts on quasar's metrics stopping (see Observability), so
a desktop that sleeps pages no one.

Docker comes from the same `docker-host` role a VM uses. WSL has no UFW, so
its DOCKER-USER rules are skipped (they are written into UFW's `after.rules`,
which does not exist here); the services publish on the tailnet address only,
as everywhere, and WSL's NAT keeps the LAN out.

To apply: workflow `13`, `tags=docker,services` (or none for everything),
`confirm=check`, then `apply`, while the desktop is on. Then `05`,
`playbook: ingress`, `environment: lab`, for the names.

### The projects

`autolab_services_code_server_projects` (quasar's inventory) lays out the
owner's projects as on the Mac, one folder each, with a
`<NAME>.code-workspace` that opens its repositories together (File → Open
Workspace from File):

| folder | repositories |
|---|---|
| `AUTOLAB/` | megamp15/AUTOLAB, megamp15/novaflix |
| `COSMOS/` | megamp15/COSMOS, megamp15/cosmos-vault |
| `QNTA/` | the 16 qnta360 repositories |
| `PARADIGM/` | paradigmprints/infra, printing_website, paradigm-vault |

The run clones a repository only when its folder is missing and never touches
an existing clone. It clones with the owner's own GitHub login in the editor,
so the first time, in code-server's terminal:

```sh
gh auth login                 # GitHub.com, HTTPS, log in with a browser
```

then workflow `13` again (`tags=services`, check, then apply). Without a login
the run says "waiting for gh auth" and goes on. The login is in the mounted
home (`/opt/autolab/services/code-server/home`), so it survives rebuilds. The
first layout's `paradigm-prints/` folder is removed by the run while it holds
only its workspace file. The Kanban board's `.devtool/` at the workspace root
stays.

**The agents' instructions.** The run seeds `~/.claude/CLAUDE.md`,
`~/.codex/AGENTS.md` and `~/.config/opencode/AGENTS.md` once
(`templates/code-server/agents.md.j2`): cosmos-vault rules for AUTOLAB, COSMOS
and QNTA (the vault at `~/workspace/COSMOS/cosmos-vault`), paradigm-vault
rules for PARADIGM. After that they are the owner's to edit.

**The agents' memory.** The hindsight-coding-agents plugin is installed in the
editor's home for Claude Code, Codex and OpenCode, and
`~/.hindsight/coding-agent.json` routes each project folder to a bank:
`AUTOLAB/` → `autolab`, `COSMOS/` → `cosmos`, `QNTA/` → `qnta` on the lab's
Hindsight, with the key workflow `13` reads from jwst (masked, in a file the
run deletes). Only missing keys are written, so edits survive.

`PARADIGM/` → `paradigm` on **Paradigm Prints' own Hindsight**. Two things
are different there:

- quasar cannot reach Paradigm's tailnet (the share is to the owner's account,
  not to tagged machines). Paradigm's distro shares this machine's network,
  so a relay (`autolab-relay-paradigm-hindsight`, socat) carries the editor's
  containers from `host.docker.internal:18120` to `127.0.0.1:8120`. It listens
  on the Docker bridge's gateway only: not the tailnet, not the LAN.
- Its key is the business's and is never held by this repository or its
  secrets. The run writes a disabled placeholder for the folder; the owner
  writes the key in once, in code-server's terminal, with the key from the
  business Bitwarden item "Paradigm Hindsight API key":

  ```sh
  read -rs K && jq --arg k "$K" \
    '.paths["/home/coder/workspace/PARADIGM"] = {"apiUrl": "http://host.docker.internal:18120", "apiToken": $k}' \
    ~/.hindsight/coding-agent.json > /tmp/c.json && mv /tmp/c.json ~/.hindsight/coding-agent.json \
    && chmod 600 ~/.hindsight/coding-agent.json && unset K
  ```

  The run never overwrites that entry. Check:
  `node ~/.hindsight/coding-agents/dist/status.js --repo ~/workspace/PARADIGM/infra`
  shows `"bank":"paradigm"`.

### T3 Code

`t3` runs `t3 serve` from code-server's image with the same home and
workspace, so its threads use the same agent logins and clones, and the `t3`
command in code-server's terminal talks to this same server (its state is
`~/.t3`). Pinned in `autolab_services_code_server_t3`, checked against the
release's SHA256SUMS. Its health check is `/.well-known/t3/environment`, the
one path that answers JSON without a login (every other path serves the app).

It is reached at `https://t3.lab.<zone>`, through Traefik **without** the
passkey: the T3 apps cannot answer one, and T3's own login is a pairing token
per client. The tailnet is the gate, as for the registry. T3 refuses plain
http, which is why it goes through Traefik and not the bare port.

**Linking the Mac's T3 to it**, once, by the owner:

1. Make a pairing code on quasar (`ssh megamp15@quasar`):

   ```sh
   sudo docker exec -it services-t3-1 t3 pair --label "Mahir's Mac"
   ```

   It prints a pairing URL with `#token=…`, valid for 5 minutes. The server
   also prints one in its log on every start; those are short-lived too.
2. In the Mac's T3: Settings → Environments → Link an environment, address
   `https://t3.lab.<zone>`, the token as the pairing code. Or from the Mac's
   terminal: `t3 environment link https://t3.lab.<zone> --pairing-code <token> --access approval-required`.
3. The environment shows as `quasar`. Linked clients are listed and revoked
   in T3's Settings → Sharing & access on the server.

## Access

```sh
ssh pmahi@quasar          # the WSL account: your code is in ~/code
ssh megamp15@quasar       # the lab's operator account
```

VS Code: Remote-SSH to `pmahi@quasar` from another machine; at the desktop
itself, the WSL extension (`code .` in the distro). Both open the same files.

The tailnet policy allows members as `pmahi`, `megamp15` and `gitops` in
check mode (re-authenticate every 12 h), and CI as `gitops` only. Never root.

## Setting one up

On Windows:

1. Install WSL2 and a distribution. Keep the default NAT networking, **not**
   `networkingMode=mirrored`: the distro needs its own interface to be its own
   tailnet node, separate from the Windows host's.
2. Keep it running while you are logged in: a scheduled task, at logon, that
   runs `conhost.exe --headless wsl.exe -d <distro> -u root --exec /bin/sleep infinity`.
   WSL otherwise stops the distro shortly after the last window closes.

In the distro:

3. Install Tailscale with the official script and join, after this policy is
   on main:

   ```sh
   sudo tailscale up --hostname=quasar --ssh --advertise-tags=tag:autolab-ws
   ```

4. Run the first baseline **by hand, on the machine itself**: it creates
   `gitops`, which is the only account CI uses here, so there is no bootstrap
   account to open and close in the policy.

   ```sh
   sudo apt-get install -y ansible-core
   cd ~/code/AUTOLAB/builders/ansible
   ansible-galaxy collection install -r requirements.yml
   ansible-playbook -i inventories/workstations/hosts.yml playbooks/workstation.yml \
     --limit quasar -c local -e ansible_host=localhost -K
   ```

5. From then on: workflow `13`, `confirm=check`, then `apply`, while it is on.

Adding a second workstation is a line in the inventory and steps 1–5.

## The GPU

WSL2 passes the desktop's NVIDIA GPU through: the Windows driver provides
`/usr/lib/wsl/lib/libcuda.so` and `nvidia-smi` in the distro. Do **not**
install a Linux NVIDIA driver inside WSL. For CUDA builds, install only the
CUDA toolkit (the `wsl-ubuntu` repository); for containers, the NVIDIA
Container Toolkit.

`autolab_docker_nvidia: true` on the host makes the `docker-host` role install
that toolkit from NVIDIA's apt repository (Ubuntu packages only its library)
and restart Docker once so it finds the hook. A service then asks for the GPU
with a `driver: nvidia` device reservation, as `immich-ml` does.

## Immich machine learning

Immich runs on the NAS, which has no GPU. Its machine learning (search by
content, faces, text in photos) is a separate container that the server calls
over HTTP, so that one part runs here.

```text
 singularity (NAS)                      quasar (desktop, GPU)
 immich-server ── 1st: quasar:3003 ───► immich-ml (CUDA)
        └──────── 2nd: its own ML container (CPU), while the desktop is off
```

- **This side** is the `immich-ml` service: the `-cuda` image, the model cache
  in `/opt/autolab/services/immich-ml/cache`, port 3003 on the tailnet address.
  It holds no photos. The endpoint has no login, so it has no name under
  `*.lab.<zone>` and no port in the catalog.
- **The NAS side** is two lines in `/volume1/docker/immich/immich-config.yaml`,
  which is not in this repository (it holds the OAuth secret), then
  `docker restart immich_server`:

  ```yaml
  machineLearning:
    urls: ["http://<quasar's tailnet address>:3003", "http://immich-machine-learning:3003"]
  ```

  Immich tries the addresses in order and checks every 30 s which are up. The
  address, not the name: the container does not resolve tailnet names.
- **Versions move together.** The image here is pinned to the release the NAS
  runs (`autolab_services_images.immich_ml`); the NAS follows the `v3` tag.
  After the NAS pulls a new release, bump the pin and run `13`.
- **Both sides use the same models.** A photo embedded by one model cannot be
  searched with another, so a model change in Immich's settings is followed by
  re-running Smart Search on all photos.
- **Only machine learning moves.** Thumbnails and video transcoding read and
  write the library and the database, which are on the NAS; they stay there.
- The models unload after five idle minutes (`MACHINE_LEARNING_MODEL_TTL`),
  which gives the GPU's memory back to the desktop.

Check it from any tailnet machine: `curl http://quasar.<tailnet>:3003/ping`
answers `pong`; `nvidia-smi` on quasar shows a `python` process while a job runs.

## Docker waits for the tailnet at boot

Container ports are published on the tailnet address, which exists only once
tailscaled is up. On 2026-12-11 dockerd won that race on quasar: Docker 29
started `code-server` and `t3` without their ports and never added them back,
so both were healthy and unreachable after a cold boot until recreated
(`docker compose up -d --force-recreate`). The `docker-host` role now installs
a drop-in on `docker.service` that waits up to 90 s for `tailscale0` to have
an address. Docker 26 on the VMs fails the container instead, and
`autolab-services.service` starts it again; the drop-in covers them too.
