# Change plan: Hollownet lab on pve2

Status: ready. Scope: build a Hollownet lab on an isolated test cluster. These are personal test nodes. No change touches existing guests, vmbr0, vmbr1, Ceph, or Tailscale.

## Scope and hosts

- pve2: two isolated bridges (vmbr11 client, vmbr12 transit), and lab guests cloned from an existing Debian template.
- pve3: LXC 116 is the control box (already present).

## Risk

Low to medium. The one host-level change is adding two bridges with no ports on pve2, the same kind of change as the existing Deskwork bridges vmbr9 and vmbr10. Guest creation is additive. Everything is reversible.

## Pre-checks (read-only)

- Cluster quorate, Ceph not in error for the pool, free space on pve2 local-lvm.
- vmbr11 and vmbr12 do not already exist. VMIDs 210 to 213 are free.
- An existing Debian template to clone (104, 107, or 115).

## Steps

1. Create a scoped Proxmox API user, role, and token for the IaC tools. Role limited to VM and SDN audit plus VM and network config on pve2. Secret in a root-only file on LXC 116 and in the environment, never on disk in the repo.
2. Create vmbr11 and vmbr12 on pve2 via the Proxmox API (bridge-ports none, no address), then reload. Verify both appear and existing bridges are unchanged.
3. OpenTofu clones three guests from an existing Debian template: service (210) on vmbr12, edge router (211) on vmbr11 and vmbr12, Linux client (212) on vmbr11.
4. Ansible configures them: Hollownet as a service with the address plan, the edge router with DHCP and DNS pointing at the service, and the client trusting the lab root.
5. Validate: the client gets DHCP, trusts the root, and loads a site with a valid certificate; the connectivity probes report online.

## Rollback

- `tofu destroy` removes the guests.
- Remove the bridges via the API.
- Delete the token, user, and role: `pveum user delete`, `pveum role delete`.
- LXC 116 is removed separately with `pct stop 116 && pct destroy 116`.

## Decisions applied

- Clone an existing template first (D-017); Packer build is validated and available for a reproducible rebuild later.
- Real-address mode is safe only because no bridge has an uplink; confirm isolation before applying it.
