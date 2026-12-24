"""Müşteri başına aylık maliyet dağıtımı.

Doğrudan pay  : ayrılan (request) ve gerçekten kullanılan miktarın büyüğü.
                Kaynak ayıran müşteri onu kullanmasa da başkası kullanamaz.
Ortak pay     : faturanın geri kalanı (boş kapasite, veritabanı, yük
                dengeleyici) kiracılara eşit bölünür.
Böylece müşteri maliyetlerinin toplamı her zaman toplam faturaya eşittir.
"""
import os
from dataclasses import dataclass, field

HOURS = 730  # bir aydaki ortalama saat


def _price(name: str, default: float):
    return field(default_factory=lambda: float(os.environ.get(name, default)))


@dataclass(frozen=True)
class Prices:
    """USD, Google Cloud Iowa (us-central1) liste fiyatları, 24.12.2026."""
    node_hour: float = _price("PRICE_NODE_HOUR", 0.06701142)   # e2-standard-2
    node_count: float = _price("NODE_COUNT", 1)
    node_cpu_m: float = _price("NODE_CPU_M", 2000)
    node_memory_mi: float = _price("NODE_MEMORY_MI", 8192)
    node_ip_hour: float = _price("PRICE_NODE_IP_HOUR", 0.005)  # düğümün dış IPv4 adresi
    database_hour: float = _price("PRICE_DB_HOUR", 0.0105)     # Cloud SQL db-f1-micro
    database_disk_gb_hour: float = _price("PRICE_DB_DISK_GB_HOUR", 0.000232877)
    database_disk_gb: float = _price("DB_DISK_GB", 10)
    balancer_hour: float = _price("PRICE_LB_HOUR", 0.025)      # yönlendirme kuralı
    cluster_hour: float = _price("PRICE_CLUSTER_HOUR", 0.10)   # GKE yönetim ücreti
    cluster_credit_month: float = _price("CLUSTER_CREDIT_MONTH", 74.40)  # GKE ücretsiz katmanı

    @property
    def node_month(self) -> float:
        return self.node_hour * self.node_count * HOURS

    @property
    def total_month(self) -> float:
        cluster = max(self.cluster_hour * HOURS - self.cluster_credit_month, 0)
        shared_hour = (self.node_ip_hour * self.node_count + self.database_hour + self.balancer_hour
                       + self.database_disk_gb_hour * self.database_disk_gb)
        return self.node_month + shared_hour * HOURS + cluster


def direct_cost(cpu_m: float, memory_mi: float, p: Prices) -> float:
    """Düğüm ücretinin yarısı CPU'ya, yarısı belleğe yazılır."""
    cpu_share = cpu_m / (p.node_cpu_m * p.node_count)
    memory_share = memory_mi / (p.node_memory_mi * p.node_count)
    return p.node_month * (cpu_share + memory_share) / 2


def allocate(tenants: list[dict], p: Prices) -> list[dict]:
    """tenants: slug, cpu_request_m, memory_request_mi, cpu_m, memory_mi içeren kayıtlar."""
    if not tenants:
        return []
    direct = [direct_cost(max(t["cpu_request_m"], t["cpu_m"]),
                          max(t["memory_request_mi"], t["memory_mi"]), p) for t in tenants]
    shared = max(p.total_month - sum(direct), 0) / len(tenants)
    return [{**t, "direct_usd": round(d, 2), "shared_usd": round(shared, 2), "total_usd": round(d + shared, 2)}
            for t, d in zip(tenants, direct)]
