output "cluster" { value = google_container_cluster.main.name }
output "zone" { value = var.zone }
output "ingress_ip" { value = google_compute_address.ingress.address }
output "base_domain" { value = local.base_domain }
output "db_host" { value = google_sql_database_instance.main.private_ip_address }
output "registry" { value = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.main.repository_id}" }

output "db_password" {
  value     = random_password.database.result
  sensitive = true
}

output "admin_token" {
  value     = random_password.admin_token.result
  sensitive = true
}
