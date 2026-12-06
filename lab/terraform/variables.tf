variable "pve_endpoint" {
  type = string
}
variable "pve_insecure" {
  type    = bool
  default = true
}
variable "node" {
  type = string
}
variable "base_vmid" {
  type    = number
  default = 210
}
variable "client_bridge" {
  type    = string
  default = "vmbr11"
}
variable "transit_bridge" {
  type    = string
  default = "vmbr12"
}
# Existing bridge on a network the Ansible controller can reach. Each guest gets
# a NIC here for provisioning only; the simulated topology stays on the isolated
# client and transit bridges. Set to "" to omit (fully isolated, no SSH reach).
variable "mgmt_bridge" {
  type    = string
  default = "vmbr1"
}
variable "debian_template_id" {
  type = number
}
variable "ssh_public_key" {
  type = string
}
