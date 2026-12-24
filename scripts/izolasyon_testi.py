"""Kiracı izolasyonunu canlı kümede doğrular.

İki geçici müşteri açılır, biri "saldırgan" gibi davranıp diğerinin verisine
ulaşmaya çalışır. Her "erişemedi" testinin yanında bir de "izinli yol çalışıyor"
kontrolü vardır; böylece bozuk bir ortam yanlışlıkla başarılı görünmez.
"""
import secrets
import sys

from ortak import PLATFORM, admin_headers, create, delete, http, in_pod, kubectl, wait_ready
import time

sys.stdout.reconfigure(encoding="utf-8")
results = []


def check(name, passed, detail=""):
    results.append(passed)
    print(f"| {len(results)} | {name} | {'GEÇTİ' if passed else 'KALDI'} | {detail} |", flush=True)


CONNECT = """
import socket
try:
    socket.create_connection(({host!r}, {port}), timeout=3).close(); print("ACIK")
except OSError as e: print("KAPALI", type(e).__name__)
"""
SQL = """
import os, psycopg
c = psycopg.connect(host=os.environ["DB_HOST"], port=os.environ["DB_PORT"], dbname=os.environ["DB_NAME"],
                    user=os.environ["DB_USER"], password=os.environ["DB_PASSWORD"], sslmode=os.environ["DB_SSLMODE"])
try: print("OKUNDU", c.execute({query!r}).fetchone())
except psycopg.Error as e: print("HATA", type(e).__name__)
"""

suffix = secrets.token_hex(2)
a, b = f"test-a{suffix}", f"test-b{suffix}"
ns_a, ns_b, schema_b = f"tenant-{a}", f"tenant-{b}", "t_" + b.replace("-", "_")
admin = admin_headers()
print("| # | Test | Sonuç | Ayrıntı |\n|---|---|---|---|")
tenant_a, tenant_b = create(a, "Test A"), create(b, "Test B")
try:
    wait_ready(a), wait_ready(b)
    key_a, key_b = ({"X-Manager-Key": t["manager_key"]} for t in (tenant_a, tenant_b))
    survey = {"question": "B'nin gizli anketi", "options": ["Evet", "Hayır"]}

    code, _ = http(tenant_b["url"] + "/api/surveys", "POST", survey, key_b)
    _, own = http(tenant_b["url"] + "/api/surveys")
    check("B kendi anketini oluşturur ve görür", code == 201 and len(own) == 1, f"HTTP {code}")
    code, seen = http(tenant_a["url"] + "/api/surveys")
    check("A'nın uygulamasında B'nin anketi görünmez", code == 200 and seen == [], f"{len(seen)} kayıt")
    code, _ = http(tenant_b["url"] + "/api/surveys", "POST", survey, key_a)
    check("A'nın anahtarı B'de geçersiz", code == 401, f"HTTP {code}")
    code, _ = http(f"{PLATFORM}/api/tenants/{b}", "DELETE", headers=key_a)
    check("A, B'nin ortamını silemez", code == 401, f"HTTP {code}")

    out = in_pod(ns_a, SQL.format(query="SELECT count(*) FROM surveys"))
    check("A'nın DB kullanıcısı kendi tablosunu okur", out.startswith("OKUNDU"), out)
    out = in_pod(ns_a, SQL.format(query=f"SELECT * FROM {schema_b}.surveys"))
    check("A'nın DB kullanıcısı B'nin tablosunu okuyamaz", out == "HATA InsufficientPrivilege", out)
    out = in_pod(ns_a, SQL.format(query="SELECT * FROM platform.tenants"))
    check("A müşteri kayıt defterini okuyamaz", out == "HATA InsufficientPrivilege", out)
    out = in_pod(ns_a, SQL.format(query=f"SET ROLE {schema_b}"))
    check("A, B'nin DB rolüne geçemez", out == "HATA InsufficientPrivilege", out)

    ip_b = kubectl("get", "pod", "-n", ns_b, "-o", "jsonpath={.items[0].status.podIP}").stdout
    out = in_pod(ns_b, CONNECT.format(host="127.0.0.1", port=8000))
    check("B'nin podu 8000 portunu dinliyor (kontrol)", out == "ACIK", out)
    out = in_pod(ns_a, CONNECT.format(host=ip_b, port=8000))
    check("A'nın podundan B'nin poduna ağ erişimi yok", out.startswith("KAPALI"), out)
    out = in_pod(ns_a, CONNECT.format(host="kubernetes.default.svc", port=443))
    check("A'nın podundan Kubernetes API'ye erişim yok", out.startswith("KAPALI"), out)
    out = in_pod(ns_a, CONNECT.format(host="1.1.1.1", port=443))
    check("A'nın podundan internete çıkış yok", out.startswith("KAPALI"), out)

    kubectl("scale", "-n", ns_a, "deploy/anket", "--replicas=6")
    time.sleep(5)
    pods = len(kubectl("get", "pods", "-n", ns_a, "-o", "name").stdout.split())
    check("Kota, 6 kopya isteğini 2 podda durdurur", pods == 2, f"{pods} pod")
    r = kubectl("run", "kotu", "-n", ns_a, "--image=anketbulut/anket:dev", "--privileged", "--restart=Never", check=False)
    check("Ayrıcalıklı pod reddedilir", r.returncode != 0 and "PodSecurity" in r.stderr, "PodSecurity: restricted")
    sa = "--as=system:serviceaccount:platform:platform"
    allowed = kubectl("auth", "can-i", "create", "secrets", "-n", ns_a, sa, check=False).stdout.strip()
    denied = kubectl("auth", "can-i", "get", "secrets", "-n", ns_a, sa, check=False).stdout.strip()
    check("Platform Secret oluşturur ama okuyamaz", (allowed, denied) == ("yes", "no"), f"create={allowed} get={denied}")
finally:
    delete(a, admin)
    delete(b, admin)

left = [ns for ns in (ns_a, ns_b) if kubectl("get", "namespace", ns, check=False).returncode == 0]
check("Silinen müşterilerin namespace'i kalmadı", not left, f"{len(left)} artık")
probe = """
from app.config import Settings
from app.database import Database
db = Database(Settings()); db.pool.open()
with db.pool.connection() as c:
    print(c.execute("SELECT (SELECT count(*) FROM pg_roles WHERE rolname = ANY(%s)) + "
                    "(SELECT count(*) FROM pg_namespace WHERE nspname = ANY(%s)) AS n", (NAMES, NAMES)).fetchone()["n"])
db.close()
""".replace("NAMES", repr([schema_b, "t_" + a.replace("-", "_")]))
out = kubectl("exec", "-i", "-n", "platform", "deploy/platform", "--", "python", "-", stdin=probe).stdout.strip()
check("Silinen müşterilerin DB rolü ve şeması kalmadı", out == "0", f"{out} artık")
print(f"\n{sum(results)}/{len(results)} test geçti")
sys.exit(not all(results))
