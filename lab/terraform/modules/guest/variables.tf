variable "node" {
  type = string
}
variable "vm_id" {
  type = number
}
variable "name" {
  type = string
}
variable "template_id" {
  type = number
}
variable "cores" {
  type    = number
  default = 2
}
variable "memory" {
  type    = number
  default = 2048
}
variable "bridges" {
  type = list(string)
}
variable "ip_addresses" {
  type = list(string)
}
variable "gateway" {
  type    = string
  default = ""
}
variable "ssh_key" {
  type = string
}
