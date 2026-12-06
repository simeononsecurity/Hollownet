# One cloned guest with one or more NICs. Clone from a cloud-init Debian template.
terraform {
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = ">= 0.66"
    }
  }
}

resource "proxmox_virtual_environment_vm" "this" {
  node_name = var.node
  vm_id     = var.vm_id
  name      = var.name

  clone {
    vm_id = var.template_id
    full  = true
  }

  cpu { cores = var.cores }
  memory { dedicated = var.memory }
  agent { enabled = true }

  dynamic "network_device" {
    for_each = var.bridges
    content { bridge = network_device.value }
  }

  initialization {
    dynamic "ip_config" {
      for_each = var.ip_addresses
      content {
        ipv4 {
          address = ip_config.value
          gateway = ip_config.key == 0 && var.gateway != "" ? var.gateway : null
        }
      }
    }
    user_account {
      username = "lab"
      keys     = [var.ssh_key]
    }
  }
}

output "name" { value = var.name }
