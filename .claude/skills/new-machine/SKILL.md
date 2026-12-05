---
name: new-machine
description: Add any new machine to AUTOLAB and finish it completely - a VM, a server, a workstation (WSL on a desktop), a tenant's VM or a tenant's machine elsewhere, an appliance. Use first whenever the owner asks for a new VM, server, machine, box, workstation or tenant host, whatever its kind; it routes to the kind's skill and closes with the checklist every machine needs.
---

# A new machine, of any kind

A machine is not done when it boots. It is done when the owner can **see it**
(home's Services and Architecture tabs), **watch it** (Grafana), **be told
about it** (ntfy alerts), and **read about it** (docs). That is true for every
kind; the kind only changes *how*. The surface list with paths is
`docs/gitops/definition-of-done.md` ("Surfaces of a machine or node",
"Surfaces of a workstation").

quasar (#413) and paradigm-ws were added without most of this and the owner
found them missing from home with no monitoring. Do not repeat it.

## 1. Classify it

Ask the owner only what the request leaves open: **whose** is it (AUTOLAB's, or
a tenant's: qnta, Paradigm Prints, …) and **where** does it run.

| kind | owner | build it with |
|---|---|---|
| Proxmox VM in `lab` or `edge` | AUTOLAB | `new-vm` |
| Proxmox VM in a tenant's Stack | tenant | `tenant`, then `new-vm` for the entry |
| a new hypervisor | AUTOLAB | `proxmox-node` |
| workstation: WSL on a desktop | AUTOLAB | `docs/gitops/workstations.md` (inventory, workflow `13`) |
| a tenant's machine *not* on our hypervisors (a distro on our desktop, their Pi, their VPS) | tenant | the tenant's own repo builds it (Paradigm: `paradigmprints/infra`); here it is only *shown* |
| appliance (the NAS) | AUTOLAB | `nas` |

Before copying anything from another repo or an older machine: `git pull`,
read the matching cosmos-vault note, search Hindsight.

## 2. Build it

Follow the kind's skill to a reachable, configured host. Its own proof
(`ssh` works, baseline applied) is the done-when of this step.

## 3. The closing checklist: every machine, every kind

Walk all of it. A row that does not apply gets a one-line reason in the PR
body, never silence.

| # | what | AUTOLAB machine | tenant machine | done when |
|---|---|---|---|---|
| 1 | **home → Services**, Machines rows | Proxmox guests appear by themselves; a workstation or appliance needs its entry (`autolab_obs_homepage_workstations`) | Proxmox tenant guests appear under "tenant machines" by themselves; a tenant machine elsewhere needs an entry with `tenant:` and `repo:` | the row is on home.lab with the right state |
| 2 | **home → Architecture** | Proxmox guests appear in their node's card; a workstation needs its desktop's card | a tenant block (dashed, "own tailnet"), "managed by <repo>, not here" | visible on the Architecture tab, screenshot in the PR |
| 3 | **dash** | a tile for anything it serves (`surfaces`) | nothing of the tenant's linked | `test_every_page_is_listed` passes |
| 4 | **observability**: Alloy → Prometheus/Loki on jwst, Grafana host views | the agent through the workflow that configures it (`05 observability`, or `13` for a workstation); `observe` | provider-side only as `docs/gitops/tenants.md` "Monitoring" allows; a tenant machine elsewhere: its own repo's monitoring, or a health check from a host that can reach it (state "not watched" otherwise) | Grafana shows its CPU, real available memory, disk |
| 5 | **alerts → ntfy**: RAM, disk, CPU, containers | the lab's rules cover it; prove one notification arrives (`prove`) | per the tenant's arrangement; never page the owner for the tenant's own services unless agreed | a test notification arrived, naming the host |
| 6 | **down/stale alerts** | always-on: yes. Often-off (workstation): **never**, exclude it from down, absent and stale rules | same rule | the rule expressions exclude it, read and quoted in the PR |
| 7 | **backups** | Proxmox: the node's nightly job; otherwise say what holds its state and where it is copied | the tenant's own (Paradigm: its NAS share) | a restore was tried once, or the reason none is needed |
| 8 | **ingress / names** | `route` for anything it serves | the tenant's own names | the name answers |
| 9 | **docs** | `docs/gitops/naming.md` ("In use"), its page when it hosts more than one thing, `CONTEXT.md` for a new term | the tenant's repo documents it; `tenants.md` or `workstations.md` here says it exists | `git grep -n <name>` finds it in each |
| 10 | **vault** | cosmos-vault `areas/homelab/` note | the tenant's vault (Paradigm: paradigm-vault), never cosmos-vault | the note is pushed |

`surfaces` walks rows 1–3 and 9; `observe` row 4; `prove` row 5.

## Proof

- home.lab: the machine is on the Services tab **and** the Architecture tab.
- Grafana: its host view has data from the last 5 minutes (while it is on).
- ntfy: one test notification naming it arrived on the owner's phone.
- An often-off machine switched off raises nothing.

## Guardrails

- Never widen a tenant's network into the lab, or the lab's into a tenant's,
  to make a row green: show "not watched" and ask.
- A tenant's secrets, logins and apps are never linked from home.
