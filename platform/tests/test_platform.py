"""Küme gerektirmeyen birim testleri."""
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from app import manifests  # noqa: E402
from app.config import Settings  # noqa: E402
from app.cost import Prices, allocate  # noqa: E402
from app.kube import Kube, object_path, parse_cpu, parse_memory  # noqa: E402
from app.naming import InvalidSlug, db_name_of, validate_slug  # noqa: E402
from app.plans import PLANS  # noqa: E402
from app.provisioner import Provisioner  # noqa: E402

CFG = Settings(base_domain="ornek.com")


def objects(plan="baslangic", cfg=CFG):
    return manifests.all_for("acme", "Acme", PLANS[plan], cfg, db_role="t_acme",
                             db_password="p", key_hash="h", revision="1")


@pytest.mark.parametrize("bad", ["", "ab", "Acme", "1abc", "a_b", "abc-", "a--b", "admin", "x" * 31,
                                 "a;drop table", "a.b.c", "çiçek", "abc\ndef",
                                 "kafe-1-2-3-4", "a1-2-3-4-b"])
def test_invalid_slugs_are_rejected(bad):
    with pytest.raises(InvalidSlug):
        validate_slug(bad)


def test_valid_slug():
    assert validate_slug(" acme-2 ") == "acme-2"
    assert db_name_of("acme-2") == "t_acme_2"


def test_every_object_stays_in_tenant_namespace():
    first, *rest = objects()
    assert first["kind"] == "Namespace" and first["metadata"]["name"] == "tenant-acme"
    assert {o["metadata"]["namespace"] for o in rest} == {"tenant-acme"}


def test_isolation_is_applied_before_workload():
    kinds = [o["kind"] for o in objects()]
    assert kinds[-1] == "Deployment"
    assert "NetworkPolicy" in kinds and "ResourceQuota" in kinds


def test_network_is_closed_by_default():
    deny = next(o for o in objects() if o["metadata"]["name"] == "hepsini-reddet")
    assert deny["spec"] == {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]}


def test_cloud_database_is_limited_to_cidr():
    policy = objects(cfg=Settings(db_egress_cidr="10.20.2.0/28"))[4]
    assert policy["spec"]["egress"][1]["to"] == [{"ipBlock": {"cidr": "10.20.2.0/28"}}]


@pytest.mark.parametrize("name", PLANS)
def test_quota_leaves_room_for_rolling_update(name):
    plan = PLANS[name]
    assert int(plan.quota["pods"]) == plan.replicas + 1
    assert plan.quota["limits.memory"] == f"{plan.memory_limit_mi * (plan.replicas + 1)}Mi"


def test_costs_add_up_to_the_bill():
    base = {"cpu_request_m": 50, "memory_request_mi": 96, "cpu_m": 2, "memory_mi": 60}
    result = allocate([base, {**base, "cpu_m": 400}], Prices())
    assert sum(t["total_usd"] for t in result) == pytest.approx(Prices().total_month, abs=0.03)
    assert result[1]["total_usd"] > result[0]["total_usd"]
    assert allocate([], Prices()) == []


def test_total_matches_the_report():
    assert Prices().total_month == pytest.approx(93.32, abs=0.01)


def test_metric_units():
    assert parse_cpu("1500000n") == 1.5 and parse_cpu("12m") == 12 and parse_cpu("2") == 2000
    assert parse_memory("2048Ki") == 2 and parse_memory("1Gi") == 1024


def test_apply_uses_server_side_apply():
    seen = []
    client = httpx.Client(base_url="http://k", transport=httpx.MockTransport(
        lambda r: seen.append(r) or httpx.Response(200, json={})))
    Kube(client).apply(manifests.service("acme"))
    assert seen[0].method == "PATCH" and seen[0].url.path == "/api/v1/namespaces/tenant-acme/services/anket"
    assert seen[0].headers["content-type"] == "application/apply-patch+yaml"
    assert object_path(manifests.namespace("acme")) == "/api/v1/namespaces/tenant-acme"


class FakeDb:
    def __init__(self, status="provisioning"):
        self.row = {"slug": "acme", "title": "Acme", "plan": "baslangic", "status": status, "key_hash": "h"}
        self.schemas, self.removed = set(), False

    def get(self, slug): return self.row
    def list(self): return [self.row]
    def set_status(self, slug, status, message=""): self.row["status"] = status
    def remove(self, slug): self.removed = True
    def create_tenant_schema(self, name, password): self.schemas.add(name)
    def drop_tenant_schema(self, name): self.schemas.discard(name)


class FakeKube:
    def __init__(self, fail_on=None, unreachable=0):
        self.applied, self.deleted, self.fail_on, self.unreachable = [], [], fail_on, unreachable

    def apply(self, obj):
        if obj["kind"] == self.fail_on:
            raise RuntimeError("API hatası")
        self.applied.append(obj["kind"])

    def wait_deployment(self, *args): pass

    def wait_reachable(self, *args, verify):
        self.verify = verify
        self.unreachable -= 1
        if self.fail_on == "address" or self.unreachable >= 0:
            raise TimeoutError

    def delete_namespace(self, name, timeout): self.deleted.append(name)


class Inline:
    def submit(self, fn, *args): fn(*args)


def test_create_and_delete():
    db, kube = FakeDb(), FakeKube()
    p = Provisioner(CFG, db, kube, Inline())
    p.create("acme")
    assert db.row["status"] == "ready" and db.schemas == {"t_acme"}
    p.submit_delete("acme")
    assert db.removed and not db.schemas and kube.deleted == ["tenant-acme"]


@pytest.mark.parametrize("resolver,verify", [("le", True), ("", False)])
def test_https_tenant_is_ready_only_with_valid_certificate(resolver, verify):
    kube = FakeKube()
    Provisioner(Settings(base_domain="ornek.com", cert_resolver=resolver), FakeDb(), kube, Inline()).create("acme")
    assert kube.verify is verify


@pytest.mark.parametrize("failures,status,requests", [(0, "ready", 1), (2, "ready", 3), (4, "failed", 4)])
def test_failed_certificate_is_requested_again(failures, status, requests):
    db, kube = FakeDb(), FakeKube(unreachable=failures)
    Provisioner(Settings(base_domain="ornek.com", cert_resolver="le"), db, kube, Inline()).create("acme")
    assert db.row["status"] == status and kube.applied.count("Ingress") == requests


@pytest.mark.parametrize("step", ["Namespace", "Deployment", "address"])
def test_failed_setup_is_rolled_back(step):
    db, kube = FakeDb(), FakeKube(fail_on=step)
    Provisioner(CFG, db, kube, Inline()).create("acme")
    assert db.row["status"] == "failed" and not db.schemas and kube.deleted == ["tenant-acme"]


@pytest.mark.parametrize("status,expected", [("provisioning", "ready"), ("ready", "ready")])
def test_interrupted_work_resumes(status, expected):
    db, kube = FakeDb(status), FakeKube()
    Provisioner(CFG, db, kube, Inline()).resume()
    assert db.row["status"] == expected
    assert bool(kube.applied) == (status == "provisioning")
