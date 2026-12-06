# Builds a cloud-init Debian 13 template on Proxmox for the lab guests.
# Needs the Debian netinst ISO already on the node's storage.
# Run: packer init . && packer build -var-file=debian.auto.pkrvars.hcl .
packer {
  required_plugins {
    proxmox = {
      source  = "github.com/hashicorp/proxmox"
      version = ">= 1.2.0"
    }
  }
}

variable "pve_url" { type = string }
variable "pve_node" { type = string }
variable "pve_insecure" {
  type    = bool
  default = true
}
variable "pve_username" {
  type    = string
  default = "root@pam"
}
variable "pve_token" {
  type        = string
  description = "Proxmox API token, e.g. user@pve!packer=SECRET. Pass with PKR_VAR_pve_token, not in a file."
  sensitive   = true
}
variable "iso_file" { type = string }       # e.g. cephfs:iso/debian-13.1.0-amd64-netinst.iso
variable "template_id" {
  type    = number
  default = 9000
}
variable "storage" {
  type    = string
  default = "local-lvm"
}
variable "ssh_password" {
  type    = string
  default = "lab"
}

source "proxmox-iso" "debian" {
  proxmox_url              = var.pve_url
  insecure_skip_tls_verify = var.pve_insecure
  username                 = var.pve_username
  token                    = var.pve_token
  node                     = var.pve_node
  vm_id                    = var.template_id
  vm_name                  = "hollownet-debian-template"
  template_description     = "Hollownet lab base, Debian 13 cloud-init"

  boot_iso {
    type         = "scsi"
    iso_file     = var.iso_file
    iso_storage_pool = "local"
    unmount      = true
  }

  cores  = 2
  memory = 2048
  scsi_controller = "virtio-scsi-single"

  disks {
    disk_size    = "16G"
    storage_pool = var.storage
    type         = "scsi"
  }
  network_adapters {
    bridge = "vmbr0"
    model  = "virtio"
  }
  cloud_init              = true
  cloud_init_storage_pool = var.storage

  boot_command = [
    "<esc><wait>auto preseed/url=http://{{ .HTTPIP }}:{{ .HTTPPort }}/preseed.cfg<enter>"
  ]
  http_directory = "http"
  boot_wait      = "5s"

  ssh_username = "lab"
  ssh_password = var.ssh_password
  ssh_timeout  = "20m"
  qemu_agent   = true
}

build {
  sources = ["source.proxmox-iso.debian"]
  provisioner "shell" {
    inline = [
      "sudo apt-get update",
      "sudo apt-get install -y qemu-guest-agent python3 ca-certificates",
      "sudo systemctl enable qemu-guest-agent",
      "sudo cloud-init clean",
    ]
  }
}
