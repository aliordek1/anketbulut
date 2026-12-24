variable "location" {
  description = "Azure bölgesi. Öğrenci aboneliği yalnızca birkaç bölgeye izin verir."
  type        = string
  default     = "denmarkeast"
}

variable "node_size" {
  type    = string
  default = "Standard_B2s_v2"
}

variable "node_count" {
  type    = number
  default = 1
}

variable "dns_zone_name" {
  description = "Sahip olunan alan adı. Boşsa <tireli-ip>.nip.io kullanılır."
  type        = string
  default     = ""
}

variable "budget_amount" {
  description = "Aylık bütçe (abonelik para biriminde)"
  type        = number
  default     = 30
}

variable "budget_start" {
  description = "Bütçe başlangıcı: içinde bulunulan ayın ilk günü, ör. 2027-01-01T00:00:00Z"
  type        = string
}

variable "alert_email" {
  description = "Bütçe uyarılarının gideceği adres"
  type        = string
}
