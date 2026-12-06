# Lab build

Infrastructure as code for a Hollownet lab on Proxmox VE, plus a standalone routed topology. Every network here is isolated: no bridge has an uplink, so the lab never reaches the real internet. That isolation is what makes real-address mode safe.

## Pieces

| Folder | Tool | Builds |
| --- | --- | --- |
| `packer/` | Packer | A cloud-init Debian 13 template on the node |
| `terraform/` | OpenTofu | Two isolated bridges and guests: service, edge router, Linux client (needs a cloud-init template) |
| `ansible/` | Ansible | Configures the service, the edge router (DHCP, DNS, BGP), and client trust |
| `router/` | Docker + FRR | A standalone routed topology with BGP, generated from an address plan |

## Prerequisite: a cloud-init template

OpenTofu clones a cloud-init enabled Debian template so it can inject the SSH key and IP. Either build one with Packer (step 1 below), or convert an existing template on the node:

```sh
# On the Proxmox node, as root: source template, new id, storage
lab/prepare-template.sh 107 9000 local-lvm
```

Then set `debian_template_id` to the new id in `terraform.tfvars`.

## Order

```sh
# 1. One base template on the node
cd packer && cp debian.auto.pkrvars.hcl.example debian.auto.pkrvars.hcl   # edit it
export PKR_VAR_pve_token='user@pve!packer=SECRET'                        # never in a file
packer init . && packer build -var-file=debian.auto.pkrvars.hcl .

# 2. Bridges and guests
cd ../terraform && cp terraform.tfvars.example terraform.tfvars            # edit it
export PROXMOX_VE_API_TOKEN='user@pve!token=SECRET'
tofu init && tofu apply

# 3. Configure everything
cd ../ansible && cp inventory.ini.example inventory.ini                    # edit it
ansible-playbook site.yml
```

A client on the isolated bridge then gets an address and DNS from the edge router, trusts the lab root, and browses the simulated internet.

## Routed topology (R3)

Generate FRR configs from an address plan and run them as containers:

```sh
hollownet plan --mode reserved --out state/address-plan.json
hollownet router --plan state/address-plan.json --out lab/router/generated --transit 3 --content 4
docker compose -f lab/router/compose.yaml up -d
```

The generator builds one edge router, several transit routers, and several content routers, with eBGP between them in the private AS range starting at 64512. The edge router originates a default route; each content router advertises the site prefixes it owns and routes them to the Hollownet service. A traceroute from a client then crosses several hops and distinct autonomous systems before reaching a site.

On Proxmox, point the `edge_router` role at the generated configs (`frr_config_dir`) to run FRR on the edge guest instead of containers. The same configs drive both.

## Security notes

- API tokens for OpenTofu (`PROXMOX_VE_API_TOKEN`) and Packer (`PKR_VAR_pve_token`) come from the environment, never a file. Scope each to a dedicated role and resource pool.
- The service host runs the authority without the root key (`pki init --discard-root-key`).
- Real-address mode (`address_plan_mode: real`) is safe only because no bridge has an uplink. Confirm isolation before you apply it.
- These files are templates. Fill the `.example` copies; the real ones are git-ignored.
