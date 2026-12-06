#!/bin/bash
# Make a cloud-init-ready Debian template from an existing non-cloud-init template,
# so OpenTofu can inject the SSH key and IP. Run on the Proxmox node as root.
#
#   lab/prepare-template.sh <source-template-id> <new-template-id> <storage>
# Example: lab/prepare-template.sh 107 9000 local-lvm
set -euo pipefail
SRC="${1:?source template id}"; NEW="${2:?new template id}"; STORAGE="${3:-local-lvm}"
qm clone "$SRC" "$NEW" --name hollownet-cloudinit-template --full 1 --storage "$STORAGE"
qm set "$NEW" --ide2 "${STORAGE}:cloudinit"
qm set "$NEW" --ciuser lab --agent enabled=1
qm set "$NEW" --ipconfig0 ip=dhcp
qm set "$NEW" --boot order=scsi0
qm template "$NEW"
echo "Cloud-init template $NEW ready. Set debian_template_id = $NEW in terraform.tfvars."
