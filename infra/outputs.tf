output "resource_group" { value = azurerm_resource_group.main.name }
output "cluster" { value = azurerm_kubernetes_cluster.main.name }
output "acr_name" { value = azurerm_container_registry.main.name }
output "acr_server" { value = azurerm_container_registry.main.login_server }
output "ingress_ip" { value = azurerm_public_ip.ingress.ip_address }
output "base_domain" { value = local.base_domain }
output "db_host" { value = azurerm_postgresql_flexible_server.main.fqdn }
output "db_cidr" { value = azurerm_subnet.database.address_prefixes[0] }

output "db_password" {
  value     = random_password.database.result
  sensitive = true
}

output "admin_token" {
  value     = random_password.admin_token.result
  sensitive = true
}
