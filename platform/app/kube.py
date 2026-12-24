"""Kubernetes API istemcisi.

Hazır kütüphane yerine doğrudan REST çağrısı yapılır; çünkü ihtiyaç yalnızca
"uygula, sil, durum oku, metrik oku" işlemleridir. Uygulama işlemi server-side
apply ile yapıldığından aynı nesne defalarca gönderilse de sonuç değişmez.
"""
import json
import os
import time
from pathlib import Path

import httpx

SA_DIR = Path("/var/run/secrets/kubernetes.io/serviceaccount")
PLURALS = {
    "Namespace": "namespaces", "ResourceQuota": "resourcequotas", "NetworkPolicy": "networkpolicies",
    "Secret": "secrets", "Service": "services", "Ingress": "ingresses", "Deployment": "deployments",
}


def object_path(obj: dict) -> str:
    api = obj["apiVersion"]
    root = f"/api/{api}" if "/" not in api else f"/apis/{api}"
    namespace = obj["metadata"].get("namespace")
    scope = f"/namespaces/{namespace}" if namespace else ""
    return f"{root}{scope}/{PLURALS[obj['kind']]}/{obj['metadata']['name']}"


class Kube:
    def __init__(self, client: httpx.Client | None = None):
        if client is None:
            host = os.environ["KUBERNETES_SERVICE_HOST"]
            port = os.environ.get("KUBERNETES_SERVICE_PORT", "443")
            import ssl
            client = httpx.Client(base_url=f"https://{host}:{port}", timeout=15,
                                  verify=ssl.create_default_context(cafile=str(SA_DIR / "ca.crt")))
        self.client = client

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        headers = kwargs.pop("headers", {})
        token = SA_DIR / "token"
        if token.exists():  # token düzenli yenilendiği için her istekte tekrar okunur
            headers["Authorization"] = f"Bearer {token.read_text().strip()}"
        return self.client.request(method, path, headers=headers, **kwargs)

    def apply(self, obj: dict) -> None:
        response = self._request(
            "PATCH", object_path(obj), content=json.dumps(obj),
            params={"fieldManager": "anketbulut", "force": "true"},
            headers={"Content-Type": "application/apply-patch+yaml"})
        response.raise_for_status()

    def wait_deployment(self, namespace: str, name: str, timeout: int) -> None:
        path = f"/apis/apps/v1/namespaces/{namespace}/deployments/{name}"
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            response = self._request("GET", path)
            response.raise_for_status()
            obj = response.json()
            status, wanted = obj.get("status", {}), obj["spec"]["replicas"]
            if (status.get("observedGeneration", 0) >= obj["metadata"]["generation"]
                    and status.get("updatedReplicas", 0) == wanted
                    and status.get("availableReplicas", 0) == wanted):
                return
            time.sleep(1)
        raise TimeoutError(f"{name} {timeout} saniyede hazır olmadı")

    def wait_reachable(self, base_url: str, host: str, timeout: int, verify: bool) -> None:
        """Pod hazır olsa da ingress yönlendirmesi 1-2 saniye geç oturabilir.

        Adres art arda üç kez yanıt verene kadar beklenir. verify açıksa
        sertifika da doğrulanır: Let's Encrypt sertifikası gelmeden "hazır" denirse
        müşteri tarayıcıda güvenlik uyarısı görür. Yerelde HTTPS olmadığı için kapalıdır.
        """
        deadline, streak = time.monotonic() + timeout, 0
        with httpx.Client(verify=verify, timeout=3) as client:
            while time.monotonic() < deadline:
                try:
                    response = client.get(f"{base_url}/readyz", headers={"Host": host},
                                          extensions={"sni_hostname": host})
                    streak = streak + 1 if response.status_code == 200 else 0
                except httpx.HTTPError:
                    streak = 0
                if streak == 3:
                    return
                time.sleep(0.3)
        raise TimeoutError(f"{host} {timeout} saniyede yanıt vermedi")

    def delete_namespace(self, namespace: str, timeout: int) -> None:
        """Namespace silinince içindeki tüm nesneler de silinir; bitene kadar beklenir."""
        path = f"/api/v1/namespaces/{namespace}"
        deadline = time.monotonic() + timeout
        response = self._request("DELETE", path)
        while response.status_code != 404:
            if response.status_code != 409:  # 409: silme zaten sürüyor
                response.raise_for_status()
            if time.monotonic() > deadline:
                raise TimeoutError(f"{namespace} {timeout} saniyede silinemedi")
            time.sleep(1)
            response = self._request("GET", path)

    def usage(self, namespace: str) -> tuple[float, float] | None:
        """Namespace'in anlık (milicore, MiB) tüketimi; metrik yoksa None."""
        response = self._request("GET", f"/apis/metrics.k8s.io/v1beta1/namespaces/{namespace}/pods")
        if response.status_code != 200:
            return None
        containers = [c["usage"] for pod in response.json()["items"] for c in pod["containers"]]
        if not containers:
            return None
        return (sum(parse_cpu(c["cpu"]) for c in containers),
                sum(parse_memory(c["memory"]) for c in containers))


def parse_cpu(value: str) -> float:
    """'12m', '1500000n', '2' -> milicore"""
    for suffix, factor in (("n", 1e-6), ("u", 1e-3), ("m", 1.0)):
        if value.endswith(suffix):
            return float(value[:-1]) * factor
    return float(value) * 1000


def parse_memory(value: str) -> float:
    """'2048Ki', '64Mi', bayt -> MiB"""
    for suffix, factor in (("Ki", 1 / 1024), ("Mi", 1.0), ("Gi", 1024.0)):
        if value.endswith(suffix):
            return float(value[:-2]) * factor
    return float(value) / (1024 * 1024)
