# Read by the Ansible inventory (ADR 0036): name -> address, without the prefix length.
output "workers" {
  description = "Each worker VM's name and its static IPv4 address."
  value       = { for name, vm in local.vms : name => split("/", vm.ipv4)[0] }
}

# Read by Ansible's backup inventory (ADR 0060): the container's address without the prefix length; null when off.
output "backup" {
  description = "The backup container's IPv4 address, or null when it is not built."
  value       = var.backup_ipv4 == null ? null : split("/", var.backup_ipv4)[0]
}
