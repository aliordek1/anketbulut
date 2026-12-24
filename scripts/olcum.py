"""Ölçümler: ortam açma/kapama süresi ve gürültülü komşu etkisi. Yaklaşık 2 dakika sürer.

Çıktı: docs/olcum.json
"""
import json
import secrets
import statistics
import sys
import threading
import time
from pathlib import Path

from ortak import PLATFORM, admin_headers, create, delete, http, wait_ready

sys.stdout.reconfigure(encoding="utf-8")
ROUNDS, WINDOW = 5, 10
admin = admin_headers()
# Her çalıştırmada yeni ad: önceki sertifika önbellekten gelirse açma süresi olduğundan kısa çıkar
run = secrets.token_hex(2)


def timed(fn, *args):
    start = time.perf_counter()
    fn(*args)
    return time.perf_counter() - start


def latencies(url, seconds):
    """Sırayla istek atar; (gecikmeler ms, hata sayısı) döner."""
    values, errors, end = [], 0, time.monotonic() + seconds
    while time.monotonic() < end:
        start = time.perf_counter()
        try:
            ok = http(url, retries=0)[0] == 200
        except OSError:
            ok = False
        values.append((time.perf_counter() - start) * 1000)
        errors += not ok
        time.sleep(0.02)
    return values, errors


def summary(values, errors):
    return {"istek": len(values), "hata": errors, "p50_ms": round(statistics.median(values), 1),
            "p95_ms": round(statistics.quantiles(values, n=20)[18], 1)}


opened, closed, tenants = [], [], []
for i in range(ROUNDS):
    slug = f"olcum-{run}-{i}"
    start = time.perf_counter()
    tenants.append(create(slug, f"Ölçüm {i}"))
    wait_ready(slug)
    opened.append(time.perf_counter() - start)
    print(f"açma {i + 1}: {opened[-1]:.1f} sn", flush=True)

quiet, noisy = tenants[0]["url"] + "/api/surveys", tenants[1]["url"] + "/api/surveys"
latencies(quiet, 2)  # ısınma
before = summary(*latencies(quiet, WINDOW))
stop, sent = threading.Event(), [0] * 20


def flood(n):
    while not stop.is_set():
        try:
            http(noisy, retries=0)
        except OSError:
            pass
        sent[n] += 1


threads = [threading.Thread(target=flood, args=(n,)) for n in range(len(sent))]
[t.start() for t in threads]
time.sleep(2)
during = summary(*latencies(quiet, WINDOW))
stop.set()
[t.join() for t in threads]

for i in range(ROUNDS):
    closed.append(timed(delete, f"olcum-{run}-{i}", admin))

report = {"platform": PLATFORM, "tarih": time.strftime("%Y-%m-%d %H:%M"),
          "acma_sn": [round(v, 1) for v in opened], "kapama_sn": [round(v, 1) for v in closed],
          "sakin_musteri_once": before, "sakin_musteri_komsu_yuk_altinda": during,
          "komsuya_giden_istek_sn": round(sum(sent) / (WINDOW + 2))}
Path(__file__).parents[1].joinpath("docs/olcum.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(report, ensure_ascii=False, indent=2))
