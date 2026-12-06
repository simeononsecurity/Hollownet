# Lab topology for Hollownet on Proxmox VE. Builds an isolated client bridge and
# guests for the service, an edge router, and clients. Nothing here reaches the
# real internet: the client bridge has no uplink.
#
# This is a template. Fill terraform.tfvars, then: tofu init && tofu apply
terraform {
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = ">= 0.66"
    }
  }
}

provider "proxmox" {
  endpoint = var.pve_endpoint
  insecure = var.pve_insecure
  # Read the API token from the environment: export PROXMOX_VE_API_TOKEN=...
}

# Isolated bridges. bridge-ports none means no physical uplink: traffic stays in the lab.
resource "proxmox_virtual_environment_network_linux_bridge" "client" {
  node_name = var.node
  name      = var.client_bridge
  comment   = "Hollownet client network, isolated"
}

resource "proxmox_virtual_environment_network_linux_bridge" "transit" {
  node_name = var.node
  name      = var.transit_bridge
  comment   = "Hollownet transit network, isolated"
}

module "service" {
  source       = "./modules/guest"
  node         = var.node
  vm_id        = var.base_vmid + 0
  name         = "hollownet-service"
  template_id  = var.debian_template_id
  cores        = 4
  memory       = 4096
  bridges      = compact([var.mgmt_bridge, var.transit_bridge])
  ip_addresses = compact([var.mgmt_bridge != "" ? "dhcp" : "", "10.9.1.2/24"])
  gateway      = ""
  ssh_key      = var.ssh_public_key
}

module "edge" {
  source       = "./modules/guest"
  node         = var.node
  vm_id        = var.base_vmid + 1
  name         = "hollownet-edge"
  template_id  = var.debian_template_id
  cores        = 2
  memory       = 2048
  bridges      = compact([var.mgmt_bridge, var.client_bridge, var.transit_bridge])
  ip_addresses = compact([var.mgmt_bridge != "" ? "dhcp" : "", "10.9.0.1/24", "10.9.1.1/24"])
  gateway      = ""
  ssh_key      = var.ssh_public_key
}

module "client_linux" {
  source       = "./modules/guest"
  node         = var.node
  vm_id        = var.base_vmid + 2
  name         = "hollownet-client-linux"
  template_id  = var.debian_template_id
  cores        = 2
  memory       = 2048
  bridges      = compact([var.mgmt_bridge, var.client_bridge])
  ip_addresses = compact([var.mgmt_bridge != "" ? "dhcp" : "", "dhcp"])
  gateway      = ""
  ssh_key      = var.ssh_public_key
}

output "service_ip" { value = "10.9.1.2" }
output "edge_client_ip" { value = "10.9.0.1" }
output "edge_transit_ip" { value = "10.9.1.1" }
