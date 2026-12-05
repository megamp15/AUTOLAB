# Autolab — Domain Context

This file defines the domain language for the Autolab project. Use these terms consistently in code, docs, ADRs, and conversations.

## Project

**Autolab** — a custom, learning-first homelab scaffold: versioned docs and bash automation for a Proxmox hypervisor, leading into infrastructure-as-code, CI/CD, and reusable Linux server configuration.

## Core Concepts

### Bootstrap

The phase where a bare-metal host gets online manually: ISO install, local console, copy scripts via `scp`, run the network wizard. Bootstrap happens **before** GitOps. The host must have a working uplink before any automation can reach it.

- **Bootstrap scripts** — bash scripts in `docs/proxmox/scripts/` that run directly on the Proxmox host
- **Network env** — the file `/etc/default/proxmox-network.env` containing per-host network config (SSIDs, IPs, interface names). Not committed to git; each host has its own.
- **Network env schema** — `docs/proxmox/config/network-env-schema.yaml`, the single source of truth for network env fields. Adapters are generated from it, and bootstrap scripts iterate its generated key list to apply defaults and render config.

### GitOps

The practice of declarative config in git with a controller that applies it. In Autolab, GitOps starts **after** bootstrap — once the host can reach GitHub Actions via Tailscale.

- **Stack** — a Terramate-managed OpenTofu environment directory under `infra/stacks/`. Each stack defines one environment (e.g., `lab`).
- **GitOps lifecycle** — the planned path from an ephemeral `template-validation` candidate, through persistent `integration-test`, to long-lived `lab`; see `docs/gitops/template-lifecycle.md`.
- **Integration test** — the persistent canary environment for later server layers such as Ansible, Docker, Kubernetes, or monitoring; it is not a builder-only smoke test.
- **Machine** — a VM or LXC resource defined in a stack's `machines` variable. `infra/stacks/lab/machines.auto.tfvars` is committed desired state and includes the running `lab-01` VM. Each machine has a `type` (`vm` or `lxc`), a `provisioning_class` (`builder_target` or `cluster_os`), and type-specific config.
- **Provisioning class** — how a Machine is configured after Proxmox creates it. `builder_target` currently supports cloud-init-capable VMs; LXC Builder targets are deferred until they meet the same reachable-host contract. `cluster_os` is reserved for disposable Talos-style experiments configured through `talosctl`.
- **Device cleanup hook** — destroy-time `terraform_data` local-exec per VM that deletes the machine's Tailscale device record before the disk is destroyed. Resolution is by deterministic hostname + `tag:autolab-vm`, never a stored device ID: join is asynchronous, so the device ID is unknowable at plan time. Implemented by `scripts/tailscale-device-delete.sh`; see `docs/gitops/tailscale-device-lifecycle.md`.
- **Orphaned device** — a Tailscale device record whose VM no longer exists (destroys predating the cleanup hook, or lost/renamed state). Cleaned manually with `scripts/tailscale-device-delete.sh <hostname>` or the admin console.
- **Tenant** — an owner of VMs who is not the provider. A tenant is a Stack (`infra/stacks/<tenant>/`) with `tenant = "<name>"`, its own R2 state, and a GitHub Environment of the same name carrying that tenant's tailnet OAuth client under the provider's secret names. Its VMs enrol on the tenant's tailnet; the tenant reaches them there and owns everything from the VM up. See ADR-0006 and `docs/gitops/tenants.md`.
- **Provider** — whoever holds root on the hypervisors: this repo's operator. Owns everything from the VM down. The provider's own Stack is `lab` (`tenant = null`).
- **Management plane** — the node's private bridge (`vmbr1`, `10.42.0.0/24`), the provider's network. The Builder reaches tenant VMs here, by declared address, through the hypervisor (`ProxyJump`), with the Builder keypair (`BUILDER_SSH_*`). Backups and provider-side monitoring belong here too.
- **Access plane** — the tailnet a VM enrols on: the tenant's for tenant VMs, the provider's for its own. Tailscale SSH, the owner's people and CI, the owner's services.

### Provider Tracks

The provisioning layer is provider-specific. Proxmox is the first and primary track because Autolab starts as a real homelab on owned hardware. VPS providers can use the same later layers once they return reachable Linux hosts.

- **Proxmox track** — manual Proxmox install, bootstrap scripts, Packer VM templates, and OpenTofu-managed VMs/LXCs.
- **VPS track** — future cloud-provider OpenTofu stacks for providers such as Hetzner, DigitalOcean, or Vultr. VPS hosts replace the Proxmox host, Packer template build, and Proxmox VM creation pieces.
- **Server baseline** — provider-neutral Linux hardening and configuration applied after a host exists.

### Connection

The Proxmox API connection concept: endpoint URL, API token, TLS mode, node name. Defined once in `infra/connection-schema.yaml` and adapted to OpenTofu, Packer, and CI.

- **Connection adapter** — a generated file that satisfies the connection interface for a specific consumer (OpenTofu module, Packer variables, CI environment variables). Generated by `scripts/generate-connection-adapters.sh`.
- **Connection CI vocabulary** — schema fields use `ci_env` for the GitHub Actions name and `ci_source` (`secret` or `variable`) for whether workflows read `secrets.NAME` or `vars.NAME`. See `docs/gitops/github-secrets-variables-reference.md` for the wired list.
- **Connection schema** — `infra/connection-schema.yaml`, the single source of truth for Proxmox connection fields. All adapters are generated from it.

### Infrastructure Modules

- **proxmox-connection** — validates and normalises Proxmox connection config. Does NOT create resources; provides plan-time validation and derived values.
- **machine-normalization** — merges per-machine config with stack defaults; partitions `builder_target` vs `cluster_os`. The lab stack only provisions `builder_target`; `cluster_os` fails at plan time until Talos is wired.
- **proxmox-compute** — creates VMs (`type = "vm"`) or LXCs (`type = "lxc"`). Shared concepts (network, CPU, memory, disk, SSH, IP, tags) are defined once; type-specific fields branch internally.
- **cloud-init** — composes cloud-init user-data from base config and optional modules (Tailscale, monitoring, etc.).

### CI Pipeline

- **Preflight** — validates the stack directory exists and computes paths.
- **Pipeline setup** — connects Tailscale, configures Proxmox/R2 env vars, installs OpenTofu + Terramate, inits the stack.
- **Plan** — runs `tofu plan` and uploads the plan artifact.
- **Apply** — applies the saved plan artifact once with `tofu apply tfplan`; a retry must produce a fresh plan (ADR-0005).

### R2 Backend

Cloudflare R2 (S3-compatible) bucket for OpenTofu state. Setup scripts in `scripts/` create the bucket and API token.

### Packer

Builds VM templates from ISOs on the running Proxmox host. Connection variables are generated from the Connection schema; template-specific Packer variables are hand-maintained, while their GitHub CI vocabulary is generated from `infra/packer/template-schema.yaml`.

- **Packer template schema** — `infra/packer/template-schema.yaml`, the source of truth for template-specific GitHub CI variable names and secret/variable sources.
- **Packer template adapter** — `.github/actions/configure-packer-template/action.yml`, generated by `scripts/generate-packer-template-adapters.sh`; maps GitHub workflow inputs to `PKR_VAR_*`.
- **Packer pipeline setup** — `.github/actions/setup-packer-pipeline/action.yml`; resolves the template, joins Tailscale, emits Connection and template variables, and installs Packer.
- **Template experiment matrix** — `docs/gitops/template-lab-matrix.md`, the disposable OS and cluster target menu used to test the Proxmox provisioning framework before promoting anything into a supported project path.
- **Packer template catalog** — `infra/packer/template-catalog.yaml`, the implemented Packer templates plus documented experiment targets. Only `status: implemented` entries are buildable from CI.
- **Cluster OS** — a special-purpose operating system such as Talos that is provisioned as a VM but configured through its own control plane (`talosctl` and Kubernetes), not through SSH and Ansible.

### Builder

The provider-neutral configuration phase that runs after provisioning. Current Builder targets are cloud-init-capable Proxmox VMs. LXC Builder targets are deferred until they meet the same reachable-host contract; future provider-neutral reachable Linux hosts, including VPS hosts, remain intended. Autolab's first builder implementation is Ansible.

- **Workstation** — a Linux environment on a machine a person sits at (WSL2 on a desktop) that is in the lab only while that machine is on. Committed inventory `inventories/workstations`, never in `linux_servers`, tag `tag:autolab-ws`, configured by workflow 13 by hand. Off is its normal state. It may run container services (its `autolab_builder` in that inventory, also named in `autolab_remote_services`): jwst routes to them, and they show red, never alert, while it is off. See `docs/gitops/workstations.md`.
- **Builder inventory** — groups hosts by environment/provider (for example `lab` or `vps`) while keeping secrets and real IPs outside git.
- **Builder role** — an idempotent unit of server configuration such as SSH hardening, firewall defaults, updates, Docker, or a `gitops` deploy user. Cloud-init solely owns VM Tailscale install, join, and retry; the `tailscale-update` role owns post-provision Tailscale upgrades through the official apt repo.
- **Server baseline** — the common roles every Autolab-managed Linux host should receive before project-specific services.

## Key Files

| Path | Role |
|------|------|
| `infra/connection-schema.yaml` | Single source of truth for Proxmox connection fields |
| `infra/packer/template-schema.yaml` | Single source of truth for Packer template CI vocabulary |
| `infra/packer/template-catalog.yaml` | Implemented Packer templates and documented experiment targets |
| `docs/gitops/template-lab-matrix.md` | Disposable template and Talos virtual cluster experiment matrix |
| `docs/gitops/tailscale-device-lifecycle.md` | Tailscale enrollment/cleanup lifecycle, ephemeral-vs-persistent rationale, failure matrix |
| `docs/proxmox/config/network-env-schema.yaml` | Single source of truth for network env fields |
| `scripts/generate-connection-adapters.sh` | Generates OpenTofu and Packer adapters from connection schema |
| `scripts/generate-packer-template-adapters.sh` | Generates the Packer template CI adapter from template schema |
| `scripts/generate-network-env-adapters.sh` | Generates env example and bash validation from network schema |
| `infra/_base/*.tm.hcl` | Terramate code generation for providers and backend |
| `infra/stacks/lab/` | First homelab environment; the provider's own Stack |
| `infra/stacks/qnta/` | First tenant Stack: business VMs on the shared hypervisor, on the tenant's tailnet |
| `docs/gitops/tenants.md` | The tenancy model, the two planes, and how to wire a tenant |
| `infra/modules/machine-normalization/` | Default merge and provisioning_class filter |
| `infra/modules/proxmox-connection/` | Connection validation module |
| `infra/modules/proxmox-compute/` | Unified VM/LXC resource module |
| `infra/packer/` | Packer VM template builds |
| `builders/ansible/` | Provider-neutral Linux server configuration scaffold |
| `docs/proxmox/scripts/` | Bootstrap-phase bash scripts |
| `docs/proxmox/scripts/lib/` | Shared bash libraries (pure functions) |
| `.github/actions/` | Reusable composite actions for CI |
| `.github/workflows/` | Numbered workflows: private VM network bootstrap, Packer build, plan, apply, Ansible Builder, scripts CI, OpenTofu CI, destroy |

## Phases

| Phase | What | Status |
|-------|------|--------|
| 1 — Bootstrap | Bare-metal install, network wizard, failover | Alpha (usable) |
| 2A — GitOps | OpenTofu VMs/LXCs via GitHub Actions + Tailscale | Alpha (scaffold) |
| 2B — Packer | Automated VM template builds | Alpha (scaffold) |
| 2C — Builder | Ansible hardening roles for Proxmox-created hosts and future VPS hosts | Alpha (usable via workflow 05) |
