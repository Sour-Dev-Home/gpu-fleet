# Read by the Ansible inventory (ADR 0036): name -> address, without the prefix length.
output "workers" {
  description = "Each worker VM's name and its static IPv4 address."
  value       = { for name, vm in local.vms : name => split("/", vm.ipv4)[0] }
}
