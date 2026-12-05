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
 browser ── code-server.lab.<zone> ── Traefik on jwst (passkey) ── tailnet ──┐
                                                                            ▼
 quasar ─ Docker ─ code-server  :8443  workspace/paradigm-prints/
```

| service | what | see |
|---|---|---|
| `code-server` | browser VS Code, 8 GB and 8 threads of the desktop | [services](services.md#code-server) |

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

### The paradigm-prints workspace

The run makes `workspace/paradigm-prints/` and a
`paradigm-prints.code-workspace` listing `printing_website` and
`paradigm-vault`. The clones are made by hand, once, because the run holds no
GitHub login. In code-server's terminal:

```sh
gh auth login                 # GitHub.com, HTTPS, log in with a browser
gh auth setup-git
cd ~/workspace/paradigm-prints
gh repo clone paradigmprints/printing_website
gh repo clone paradigmprints/paradigm-vault
```

Then File → Open Workspace from File →
`~/workspace/paradigm-prints/paradigm-prints.code-workspace`. The login lives
in the mounted home (`/opt/autolab/services/code-server/home`), so it
survives the container being rebuilt.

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
