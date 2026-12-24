terraform {
  required_version = ">= 1.6"
  required_providers {
    google = { source = "hashicorp/google", version = "~> 7.0" }
    random = { source = "hashicorp/random", version = "~> 3.7" }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
  # Bütçe API'si, Cloud Shell oturumunda hangi projenin kotasını kullanacağını bilmek ister
  user_project_override = true
  billing_project       = var.project_id
}

data "google_project" "main" {}

# Silinen bir Cloud SQL adının yeniden kullanılması bir süre engellenir; ek bunu aşar
resource "random_string" "suffix" {
  length  = 5
  special = false
  upper   = false
}

resource "random_password" "database" {
  length  = 32
  special = false
}

resource "random_password" "admin_token" {
  length  = 32
  special = false
}

locals {
  # Alan adı yoksa nip.io kullanılır: <ad>.<ip>.nip.io adresi o IP'ye çözülür
  base_domain = var.dns_domain != "" ? var.dns_domain : "${google_compute_address.ingress.address}.nip.io"
}

# --- Ağ: veritabanının herkese açık adresi yoktur ---
resource "google_compute_network" "main" {
  name                    = "anketbulut"
  auto_create_subnetworks = false
}

resource "google_compute_subnetwork" "gke" {
  name                     = "gke"
  network                  = google_compute_network.main.id
  ip_cidr_range            = "10.20.0.0/20"
  private_ip_google_access = true

  secondary_ip_range {
    range_name    = "podlar"
    ip_cidr_range = "10.24.0.0/16"
  }
  secondary_ip_range {
    range_name    = "servisler"
    ip_cidr_range = "10.30.0.0/20"
  }
}

resource "google_compute_global_address" "database" {
  name          = "veritabani-araligi"
  network       = google_compute_network.main.id
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  address       = "10.40.0.0"
  prefix_length = 20
}

resource "google_service_networking_connection" "database" {
  network                 = google_compute_network.main.id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.database.name]
  deletion_policy         = "ABANDON" # Cloud SQL silindikten sonra bağlantı bir süre meşgul kalabilir
}

# --- Yönetilen veritabanı ---
resource "google_sql_database_instance" "main" {
  name                = "anketbulut-${random_string.suffix.result}"
  region              = var.region
  database_version    = "POSTGRES_16"
  deletion_protection = false # ders projesi: tek komutla silinebilmeli

  settings {
    edition         = "ENTERPRISE"
    tier            = "db-f1-micro"
    disk_size       = 10
    disk_autoresize = false

    ip_configuration {
      ipv4_enabled    = false
      private_network = google_compute_network.main.id
      ssl_mode        = "ENCRYPTED_ONLY"
    }
    backup_configuration { enabled = true }
    database_flags {
      name  = "max_connections" # bu boyutun varsayılanı (25) on müşteriye yetmez
      value = "100"
    }
  }
  depends_on = [google_service_networking_connection.database]
}

resource "google_sql_database" "saas" {
  name            = "saas"
  instance        = google_sql_database_instance.main.name
  deletion_policy = "ABANDON" # sunucuyla birlikte silinir
}

resource "google_sql_user" "platform" {
  name            = "platform_admin"
  instance        = google_sql_database_instance.main.name
  password        = random_password.database.result
  deletion_policy = "ABANDON"
}

# --- İmaj deposu ---
resource "google_artifact_registry_repository" "main" {
  repository_id = "anketbulut"
  location      = var.region
  format        = "DOCKER"
}

# --- Kubernetes ---
# Düğümler, geniş yetkili varsayılan hesap yerine yalnızca gerekli iki role sahiptir
resource "google_service_account" "nodes" {
  account_id   = "gke-dugum"
  display_name = "GKE düğümleri"
}

resource "google_project_iam_member" "nodes" {
  project = var.project_id
  role    = "roles/container.defaultNodeServiceAccount" # log ve metrik yazma
  member  = google_service_account.nodes.member
}

resource "google_artifact_registry_repository_iam_member" "nodes" {
  repository = google_artifact_registry_repository.main.name
  location   = var.region
  role       = "roles/artifactregistry.reader"
  member     = google_service_account.nodes.member
}

resource "google_container_cluster" "main" {
  name                     = "anketbulut"
  location                 = var.zone # tek bölgeli (zonal) küme ücretsiz katmana girer
  network                  = google_compute_network.main.id
  subnetwork               = google_compute_subnetwork.gke.id
  remove_default_node_pool = true
  initial_node_count       = 1
  deletion_protection      = false

  # NetworkPolicy kuralları ancak bir politika motoru varsa uygulanır (Dataplane V2 = Cilium)
  datapath_provider = "ADVANCED_DATAPATH"

  ip_allocation_policy {
    cluster_secondary_range_name  = "podlar"
    services_secondary_range_name = "servisler"
  }

  # Podlar düğümün Google hesabını kullanamaz
  workload_identity_config { workload_pool = "${var.project_id}.svc.id.goog" }

  addons_config {
    # Ağ kuralları DNS'e yalnızca kube-system üzerinden izin verir
    dns_cache_config { enabled = false }
    http_load_balancing { disabled = true } # ingress için Traefik kullanılır
  }

  logging_config { enable_components = ["SYSTEM_COMPONENTS", "WORKLOADS"] }
  monitoring_config {
    enable_components = ["SYSTEM_COMPONENTS"]
    managed_prometheus { enabled = false }
  }

  node_config {
    machine_type    = var.node_type
    disk_type       = "pd-standard"
    disk_size_gb    = 30
    service_account = google_service_account.nodes.email
  }
  lifecycle { ignore_changes = [node_config] } # geçici ilk havuza aittir, hemen silinir
}

resource "google_container_node_pool" "main" {
  name       = "ana"
  cluster    = google_container_cluster.main.id
  node_count = var.node_count

  node_config {
    machine_type    = var.node_type
    disk_type       = "pd-standard"
    disk_size_gb    = 30
    service_account = google_service_account.nodes.email
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]
    workload_metadata_config { mode = "GKE_METADATA" }
    shielded_instance_config {
      enable_secure_boot          = true
      enable_integrity_monitoring = true
    }
  }
  depends_on = [google_project_iam_member.nodes, google_artifact_registry_repository_iam_member.nodes]
}

# --- Adres ---
resource "google_compute_address" "ingress" {
  name = "ingress"
}

resource "google_dns_managed_zone" "main" {
  count    = var.dns_domain == "" ? 0 : 1
  name     = "anketbulut"
  dns_name = "${var.dns_domain}."
}

# Tek yıldız kayıt bütün müşterileri karşılar; yeni müşteri için DNS beklenmez
resource "google_dns_record_set" "tenants" {
  for_each     = var.dns_domain == "" ? toset([]) : toset(["", "*."])
  name         = "${each.key}${var.dns_domain}."
  managed_zone = google_dns_managed_zone.main[0].name
  type         = "A"
  ttl          = 300
  rrdatas      = [google_compute_address.ingress.address]
}

# --- Bütçe uyarısı ---
# Deneme kredisi düşülmeden hesaplanır: kredi harcanırken de uyarı gelir.
# Tutar faturalama hesabının para birimindedir; e-posta hesap yöneticilerine gider.
resource "google_billing_budget" "main" {
  billing_account = var.billing_account
  display_name    = "anketbulut"

  budget_filter {
    projects               = ["projects/${data.google_project.main.number}"]
    credit_types_treatment = "EXCLUDE_ALL_CREDITS"
  }
  amount {
    specified_amount { units = tostring(var.budget_amount) }
  }
  threshold_rules { threshold_percent = 0.5 }
  threshold_rules { threshold_percent = 0.9 }
}
