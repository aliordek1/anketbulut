"""Müşteri paketleri: her paket bir kaynak kotasına karşılık gelir."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Plan:
    name: str
    replicas: int
    cpu_request_m: int      # pod başına, milicore
    memory_request_mi: int  # pod başına, MiB
    cpu_limit_m: int
    memory_limit_mi: int

    @property
    def max_pods(self) -> int:
        # Kesintisiz güncelleme sırasında bir fazladan pod açılabilmeli
        return self.replicas + 1

    @property
    def quota(self) -> dict[str, str]:
        n = self.max_pods
        return {
            "requests.cpu": f"{self.cpu_request_m * n}m",
            "requests.memory": f"{self.memory_request_mi * n}Mi",
            "limits.cpu": f"{self.cpu_limit_m * n}m",
            "limits.memory": f"{self.memory_limit_mi * n}Mi",
            "pods": str(n),
            "services": "1",
            "services.loadbalancers": "0",
            "services.nodeports": "0",
            "persistentvolumeclaims": "0",
        }


PLANS = {
    "baslangic": Plan("Başlangıç", 1, 50, 96, 250, 192),
    "profesyonel": Plan("Profesyonel", 2, 100, 128, 500, 256),
}
