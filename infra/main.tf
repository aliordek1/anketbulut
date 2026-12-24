terraform {
  required_version = ">= 1.6"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 4.50" }
    random  = { source = "hashicorp/random", version = "~> 3.7" }
  }
}

provider "azurerm" {
  # Gerekli servisleri scripts/azure.sh etkinleştirir; varsayılan, onlarca gereksiz servisi de açar
  resource_provider_registrations = "none"
  features {
    resource_group { prevent_deletion_if_contains_resources = false }
  }
}

resource "random_string" "suffix" {
  length  = 6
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
  name = "anketbulut-${random_string.suffix.result}"
  tags = { proje = "anketbulut", ders = "bulut-bilisim" }
  # Alan adı yoksa nip.io kullanılır: <ad>.9-205-253-143.nip.io adresi o IP'ye çözülür.
  # IP noktalı yazılmaz: "kafe-5.9.205.253.143" içinde nip.io 5.9.205.253'ü, yani yabancı bir sunucuyu bulur.
  base_domain = var.dns_zone_name != "" ? var.dns_zone_name : "${replace(azurerm_public_ip.ingress.ip_address, ".", "-")}.nip.io"
}

resource "azurerm_resource_group" "main" {
  name     = "rg-anketbulut"
  location = var.location
  tags     = local.tags
}

# --- Ağ: veritabanının herkese açık adresi yoktur ---
resource "azurerm_virtual_network" "main" {
  name                = "vnet-anketbulut"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  address_space       = ["10.20.0.0/16"]
  tags                = local.tags
}

resource "azurerm_subnet" "aks" {
  name                 = "aks"
  resource_group_name  = azurerm_resource_group.main.name
  virtual_network_name = azurerm_virtual_network.main.name
  address_prefixes     = ["10.20.0.0/23"]
}

resource "azurerm_subnet" "database" {
  name                 = "veritabani"
  resource_group_name  = azurerm_resource_group.main.name
  virtual_network_name = azurerm_virtual_network.main.name
  address_prefixes     = ["10.20.2.0/28"]
  service_endpoints    = ["Microsoft.Storage"]
  delegation {
    name = "postgres"
    service_delegation {
      name    = "Microsoft.DBforPostgreSQL/flexibleServers"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

resource "azurerm_private_dns_zone" "database" {
  name                = "anketbulut.private.postgres.database.azure.com"
  resource_group_name = azurerm_resource_group.main.name
}

resource "azurerm_private_dns_zone_virtual_network_link" "database" {
  name                  = "vnet"
  resource_group_name   = azurerm_resource_group.main.name
  private_dns_zone_name = azurerm_private_dns_zone.database.name
  virtual_network_id    = azurerm_virtual_network.main.id
}

# --- Yönetilen veritabanı ---
resource "azurerm_postgresql_flexible_server" "main" {
  name                          = "pg-${local.name}"
  resource_group_name           = azurerm_resource_group.main.name
  location                      = azurerm_resource_group.main.location
  version                       = "16"
  sku_name                      = "B_Standard_B1ms"
  storage_mb                    = 32768
  backup_retention_days         = 7
  administrator_login           = "platform_admin"
  administrator_password        = random_password.database.result
  delegated_subnet_id           = azurerm_subnet.database.id
  private_dns_zone_id           = azurerm_private_dns_zone.database.id
  public_network_access_enabled = false
  tags                          = local.tags
  depends_on                    = [azurerm_private_dns_zone_virtual_network_link.database]
  lifecycle { ignore_changes = [zone] }
}

resource "azurerm_postgresql_flexible_server_database" "saas" {
  name      = "saas"
  server_id = azurerm_postgresql_flexible_server.main.id
}

# --- İzleme ve imaj deposu ---
resource "azurerm_log_analytics_workspace" "main" {
  name                = "log-${local.name}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  sku                 = "PerGB2018"
  retention_in_days   = 30
  daily_quota_gb      = 0.5 # log kaynaklı maliyet sürprizini önler
  tags                = local.tags
}

resource "azurerm_container_registry" "main" {
  name                = "acr${replace(local.name, "-", "")}"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  sku                 = "Basic"
  admin_enabled       = false
  tags                = local.tags
}

# --- Kubernetes ---
resource "azurerm_user_assigned_identity" "aks" {
  name                = "id-aks-anketbulut"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
}

# Kümenin statik IP'yi yük dengeleyiciye bağlayabilmesi için
resource "azurerm_role_assignment" "aks_network" {
  scope                = azurerm_resource_group.main.id
  role_definition_name = "Network Contributor"
  principal_id         = azurerm_user_assigned_identity.aks.principal_id
}

resource "azurerm_kubernetes_cluster" "main" {
  name                = "aks-anketbulut"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  dns_prefix          = local.name
  sku_tier            = "Free"

  default_node_pool {
    name           = "sistem"
    vm_size        = var.node_size
    node_count     = var.node_count
    vnet_subnet_id = azurerm_subnet.aks.id
    upgrade_settings { max_surge = "1" }
  }

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.aks.id]
  }

  # NetworkPolicy kuralları ancak bir politika motoru (Cilium) varsa uygulanır
  network_profile {
    network_plugin      = "azure"
    network_plugin_mode = "overlay"
    network_data_plane  = "cilium"
    network_policy      = "cilium"
    pod_cidr            = "10.244.0.0/16"
    service_cidr        = "10.30.0.0/16"
    dns_service_ip      = "10.30.0.10"
  }

  oms_agent {
    log_analytics_workspace_id      = azurerm_log_analytics_workspace.main.id
    msi_auth_for_monitoring_enabled = true
  }

  tags       = local.tags
  depends_on = [azurerm_role_assignment.aks_network]
}

# Düğümler imajları parola olmadan, kendi kimlikleriyle çeker
resource "azurerm_role_assignment" "acr_pull" {
  scope                            = azurerm_container_registry.main.id
  role_definition_name             = "AcrPull"
  principal_id                     = azurerm_kubernetes_cluster.main.kubelet_identity[0].object_id
  skip_service_principal_aad_check = true
}

# --- Adres ---
resource "azurerm_public_ip" "ingress" {
  name                = "pip-ingress"
  resource_group_name = azurerm_resource_group.main.name
  location            = azurerm_resource_group.main.location
  allocation_method   = "Static"
  sku                 = "Standard"
  tags                = local.tags
}

resource "azurerm_dns_zone" "main" {
  count               = var.dns_zone_name == "" ? 0 : 1
  name                = var.dns_zone_name
  resource_group_name = azurerm_resource_group.main.name
}

# Tek yıldız kayıt bütün müşterileri karşılar; yeni müşteri için DNS beklenmez
resource "azurerm_dns_a_record" "tenants" {
  for_each            = var.dns_zone_name == "" ? toset([]) : toset(["@", "*"])
  name                = each.key
  zone_name           = azurerm_dns_zone.main[0].name
  resource_group_name = azurerm_resource_group.main.name
  ttl                 = 300
  records             = [azurerm_public_ip.ingress.ip_address]
}

# --- Bütçe uyarısı ---
resource "azurerm_consumption_budget_resource_group" "main" {
  name              = "butce-anketbulut"
  resource_group_id = azurerm_resource_group.main.id
  amount            = var.budget_amount
  time_grain        = "Monthly"
  time_period { start_date = var.budget_start }

  dynamic "notification" {
    for_each = [50, 90]
    content {
      operator       = "GreaterThan"
      threshold      = notification.value
      contact_emails = [var.alert_email]
    }
  }
}
