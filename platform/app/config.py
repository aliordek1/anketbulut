"""Platformun tüm ayarları ortam değişkenlerinden okunur; kodda şifre yoktur."""
import os
from dataclasses import dataclass, field


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    # Yönetici bağlantısı: kiracı rolü ve şeması açabilen kullanıcı
    db_host: str = field(default_factory=lambda: _env("DB_HOST", "localhost"))
    db_port: int = field(default_factory=lambda: int(_env("DB_PORT", "5432")))
    db_name: str = field(default_factory=lambda: _env("DB_NAME", "saas"))
    db_user: str = field(default_factory=lambda: _env("DB_USER", "platform_admin"))
    db_password: str = field(default_factory=lambda: _env("DB_PASSWORD"), repr=False)
    db_sslmode: str = field(default_factory=lambda: _env("DB_SSLMODE", "require"))

    # Kiracı podlarının veritabanına çıkış izni: bulutta CIDR, yerelde namespace
    db_egress_cidr: str = field(default_factory=lambda: _env("DB_EGRESS_CIDR"))
    db_namespace: str = field(default_factory=lambda: _env("DB_NAMESPACE", "veritabani"))

    admin_token: str = field(default_factory=lambda: _env("ADMIN_TOKEN"), repr=False)
    tenant_image: str = field(default_factory=lambda: _env("TENANT_IMAGE", "anket:dev"))
    base_domain: str = field(default_factory=lambda: _env("BASE_DOMAIN", "localhost"))
    public_scheme: str = field(default_factory=lambda: _env("PUBLIC_SCHEME", "http"))
    public_port: str = field(default_factory=lambda: _env("PUBLIC_PORT"))
    ingress_namespace: str = field(default_factory=lambda: _env("INGRESS_NAMESPACE", "kube-system"))
    ingress_class: str = field(default_factory=lambda: _env("INGRESS_CLASS", "traefik"))
    cert_resolver: str = field(default_factory=lambda: _env("CERT_RESOLVER"))
    # Ortam "hazır" denmeden önce adres, ingress'in küme içi servisi üzerinden denenir
    ingress_probe_url: str = field(default_factory=lambda: _env("INGRESS_PROBE_URL", "http://traefik.kube-system.svc"))
    # Kayıt ekranı herkese açık olduğu için maliyete üst sınır koyar
    max_tenants: int = field(default_factory=lambda: int(_env("MAX_TENANTS", "10")))
    ready_timeout: int = field(default_factory=lambda: int(_env("READY_TIMEOUT", "180")))
    sample_interval: int = field(default_factory=lambda: int(_env("SAMPLE_INTERVAL", "60")))

    def tenant_url(self, slug: str) -> str:
        port = f":{self.public_port}" if self.public_port else ""
        return f"{self.public_scheme}://{slug}.{self.base_domain}{port}"
