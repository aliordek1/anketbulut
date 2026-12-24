"""Bir kiracının Kubernetes nesnelerini üreten saf fonksiyonlar (yan etkisiz)."""
from .config import Settings
from .naming import namespace_of
from .plans import Plan

APP_PORT = 8000
LABELS = {"app": "anket"}


def _object(api: str, kind: str, name: str, slug: str, **body) -> dict:
    metadata = {
        "name": name,
        "labels": {"app.kubernetes.io/managed-by": "anketbulut", "anketbulut/tenant": slug},
    }
    if kind != "Namespace":
        metadata["namespace"] = namespace_of(slug)
    metadata["labels"].update(body.pop("labels", {}))
    metadata.update(body.pop("metadata", {}))
    return {"apiVersion": api, "kind": kind, "metadata": metadata, **body}


def namespace(slug: str) -> dict:
    # "restricted" profili root, privileged ve hostPath kullanan podları reddeder
    return _object("v1", "Namespace", namespace_of(slug), slug,
                   labels={"pod-security.kubernetes.io/enforce": "restricted"})


def resource_quota(slug: str, plan: Plan) -> dict:
    return _object("v1", "ResourceQuota", "kota", slug, spec={"hard": plan.quota})


def network_policies(slug: str, cfg: Settings) -> list[dict]:
    api = "networking.k8s.io/v1"

    def ns(name: str) -> dict:
        return {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": name}}}

    db_peer = {"ipBlock": {"cidr": cfg.db_egress_cidr}} if cfg.db_egress_cidr else ns(cfg.db_namespace)
    return [
        # 1) Önce her şey kapatılır
        _object(api, "NetworkPolicy", "hepsini-reddet", slug,
                spec={"podSelector": {}, "policyTypes": ["Ingress", "Egress"]}),
        # 2) İçeriye yalnızca ingress denetleyicisi girebilir
        _object(api, "NetworkPolicy", "ingress-izni", slug, spec={
            "podSelector": {"matchLabels": LABELS},
            "policyTypes": ["Ingress"],
            "ingress": [{"from": [ns(cfg.ingress_namespace)],
                         "ports": [{"protocol": "TCP", "port": APP_PORT}]}],
        }),
        # 3) Dışarıya yalnızca DNS ve veritabanı
        _object(api, "NetworkPolicy", "dns-ve-veritabani-izni", slug, spec={
            "podSelector": {"matchLabels": LABELS},
            "policyTypes": ["Egress"],
            "egress": [
                {"to": [ns("kube-system")],
                 "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}]},
                {"to": [db_peer], "ports": [{"protocol": "TCP", "port": cfg.db_port}]},
            ],
        }),
    ]


def secret(slug: str, cfg: Settings, db_role: str, db_password: str, key_hash: str) -> dict:
    return _object("v1", "Secret", "anket-gizli", slug, type="Opaque", stringData={
        "DB_HOST": cfg.db_host, "DB_PORT": str(cfg.db_port), "DB_NAME": cfg.db_name,
        "DB_SSLMODE": cfg.db_sslmode, "DB_USER": db_role, "DB_PASSWORD": db_password,
        "MANAGER_KEY_HASH": key_hash,
    })


def deployment(slug: str, title: str, plan: Plan, cfg: Settings, revision: str) -> dict:
    def probe(path: str, **extra) -> dict:
        return {"httpGet": {"path": path, "port": APP_PORT}, **extra}

    container = {
        "name": "anket",
        "image": cfg.tenant_image,
        "imagePullPolicy": "IfNotPresent",
        "ports": [{"containerPort": APP_PORT}],
        "envFrom": [{"secretRef": {"name": "anket-gizli"}}],
        "env": [{"name": "TENANT_TITLE", "value": title}],
        "resources": {
            "requests": {"cpu": f"{plan.cpu_request_m}m", "memory": f"{plan.memory_request_mi}Mi"},
            "limits": {"cpu": f"{plan.cpu_limit_m}m", "memory": f"{plan.memory_limit_mi}Mi"},
        },
        "startupProbe": probe("/healthz", periodSeconds=2, failureThreshold=60),
        "readinessProbe": probe("/readyz", periodSeconds=5),
        "livenessProbe": probe("/healthz", periodSeconds=15, failureThreshold=4),
        "securityContext": {
            "allowPrivilegeEscalation": False,
            "readOnlyRootFilesystem": True,
            "capabilities": {"drop": ["ALL"]},
        },
    }
    return _object("apps/v1", "Deployment", "anket", slug, spec={
        "replicas": plan.replicas,
        "selector": {"matchLabels": LABELS},
        "strategy": {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 1, "maxUnavailable": 0}},
        "template": {
            # Şifre yenilenince revizyon değişir ve podlar yeni Secret ile açılır
            "metadata": {"labels": LABELS, "annotations": {"anketbulut/revision": revision}},
            "spec": {
                "automountServiceAccountToken": False,
                "enableServiceLinks": False,
                "securityContext": {"runAsNonRoot": True, "runAsUser": 10001,
                                    "seccompProfile": {"type": "RuntimeDefault"}},
                "containers": [container],
            },
        },
    })


def service(slug: str) -> dict:
    return _object("v1", "Service", "anket", slug,
                   spec={"selector": LABELS, "ports": [{"port": 80, "targetPort": APP_PORT}]})


def ingress(slug: str, cfg: Settings, attempt: int = 1) -> dict:
    """attempt değişince yönlendirme önceliği değişir; Traefik alamadığı sertifikayı ancak o zaman yeniden ister."""
    host = f"{slug}.{cfg.base_domain}"
    spec = {
        "ingressClassName": cfg.ingress_class,
        "rules": [{"host": host, "http": {"paths": [{
            "path": "/", "pathType": "Prefix",
            "backend": {"service": {"name": "anket", "port": {"number": 80}}}}]}}],
    }
    annotations = {}
    if cfg.cert_resolver:
        prefix = "traefik.ingress.kubernetes.io/router."
        annotations = {prefix + "entrypoints": "websecure", prefix + "tls": "true",
                       prefix + "tls.certresolver": cfg.cert_resolver, prefix + "priority": str(attempt)}
    return _object("networking.k8s.io/v1", "Ingress", "anket", slug,
                   metadata={"annotations": annotations}, spec=spec)


def all_for(slug: str, title: str, plan: Plan, cfg: Settings, *, db_role: str,
            db_password: str, key_hash: str, revision: str) -> list[dict]:
    """Sıra önemlidir: kota ve ağ kuralları, uygulama podundan önce uygulanır."""
    return [
        namespace(slug),
        resource_quota(slug, plan),
        *network_policies(slug, cfg),
        secret(slug, cfg, db_role, db_password, key_hash),
        service(slug),
        ingress(slug, cfg),
        deployment(slug, title, plan, cfg, revision),
    ]
