"""Müşteri başına aylık maliyet dağıtımı.

Doğrudan pay  : ayrılan (request) ve gerçekten kullanılan miktarın büyüğü.
                Kaynak ayıran müşteri onu kullanmasa da başkası kullanamaz.
Ortak pay     : faturanın geri kalanı (boş kapasite, veritabanı, IP, kayıt
                deposu) kiracılara eşit bölünür.
Böylece müşteri maliyetlerinin toplamı her zaman toplam faturaya eşittir.
"""
import os
from dataclasses import dataclass, field

HOURS = 730  # bir aydaki ortalama saat


def _price(name: str, default: float):
    return field(default_factory=lambda: float(os.environ.get(name, default)))


@dataclass(frozen=True)
class Prices:
    """USD, Azure West Europe liste fiyatları (Azure Retail Prices API, 24.12.2026)."""
    node_hour: float = _price("PRICE_NODE_HOUR", 0.096)        # Standard_B2s_v2
    node_count: float = _price("NODE_COUNT", 1)
    node_cpu_m: float = _price("NODE_CPU_M", 2000)
    node_memory_mi: float = _price("NODE_MEMORY_MI", 8192)
    database_hour: float = _price("PRICE_DB_HOUR", 0.0199)     # PostgreSQL B1ms, disk hariç
    registry_day: float = _price("PRICE_ACR_DAY", 0.1666)      # ACR Basic
    ip_hour: float = _price("PRICE_IP_HOUR", 0.005)            # Standard statik IPv4

    @property
    def node_month(self) -> float:
        return self.node_hour * self.node_count * HOURS

    @property
    def total_month(self) -> float:
        return self.node_month + (self.database_hour + self.ip_hour) * HOURS + self.registry_day * HOURS / 24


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
