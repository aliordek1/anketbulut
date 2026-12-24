variable "project_id" {
  description = "Google Cloud proje kimliği (scripts/gcp.sh doldurur)"
  type        = string
}

variable "billing_account" {
  description = "Projeye bağlı faturalama hesabı (scripts/gcp.sh doldurur)"
  type        = string
}

variable "region" {
  type    = string
  default = "us-central1"
}

variable "zone" {
  type    = string
  default = "us-central1-a"
}

variable "node_type" {
  type    = string
  default = "e2-standard-2"
}

variable "node_count" {
  type    = number
  default = 1
}

variable "dns_domain" {
  description = "Sahip olunan alan adı. Boşsa <ip>.nip.io kullanılır."
  type        = string
  default     = ""
}

variable "budget_amount" {
  description = "Aylık bütçe, faturalama hesabının para biriminde"
  type        = number
  default     = 30
}
