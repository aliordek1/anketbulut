"""Canlı kümeye karşı çalışan betiklerin ortak yardımcıları (yalnızca standart kütüphane).

Bulutta: PLATFORM_URL=https://<alan-adı>  KUBECTL=kubectl  python scripts/izolasyon_testi.py
"""
import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

PLATFORM = os.environ.get("PLATFORM_URL", "http://localhost:8088").rstrip("/")
KUBECTL = os.environ.get("KUBECTL", "docker exec -i anketbulut-k3s kubectl").split()


def http(url, method="GET", body=None, headers=None, timeout=10, retries=3):
    """(durum kodu, gövde) döner. *.localhost adresleri Host başlığıyla 127.0.0.1'e gider.

    Yalnızca sunucuya ulaşamayan istek yinelenir (GET'te yanıtı kaybolan da);
    alınan her HTTP yanıtı, hata kodu olsa bile, olduğu gibi döner.
    """
    headers = {"Content-Type": "application/json", **(headers or {})}
    parts = urlsplit(url)
    if parts.hostname.endswith("localhost"):
        headers["Host"] = parts.netloc
        url = url.replace(parts.netloc, f"127.0.0.1:{parts.port or 80}", 1)
    request = urllib.request.Request(url, method=method, headers=headers,
                                     data=json.dumps(body).encode() if body is not None else None)
    for left in range(retries, -1, -1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                code, raw = response.status, response.read()
            break
        except urllib.error.HTTPError as error:
            code, raw = error.code, error.read()
            break
        except OSError as error:
            unreached = isinstance(error, urllib.error.URLError) and isinstance(error.reason, TimeoutError)
            if not left or not (unreached or (method == "GET" and isinstance(error, TimeoutError))):
                raise
            print(f"  (ağ: {method} {parts.path} yanıtsız kaldı, yineleniyor)", file=sys.stderr, flush=True)
    try:
        return code, json.loads(raw)
    except ValueError:
        return code, raw.decode(errors="replace")


def kubectl(*args, stdin=None, check=True):
    result = subprocess.run([*KUBECTL, *args], input=stdin, capture_output=True, text=True, encoding="utf-8", timeout=90)
    if check and result.returncode:
        raise RuntimeError(result.stderr.strip())
    return result


def in_pod(namespace, code):
    """Python kodunu kiracının kendi podunda, kendi kimlik bilgileriyle çalıştırır."""
    return kubectl("exec", "-i", "-n", namespace, "deploy/anket", "--", "python", "-", stdin=code).stdout.strip()


def admin_headers():
    raw = kubectl("get", "secret", "-n", "platform", "platform-gizli", "-o", "jsonpath={.data.ADMIN_TOKEN}").stdout
    return {"X-Admin-Token": base64.b64decode(raw).decode()}


def create(slug, title, plan="baslangic"):
    code, body = http(f"{PLATFORM}/api/tenants", "POST", {"slug": slug, "title": title, "plan": plan})
    if code != 202:
        raise RuntimeError(f"{slug} açılamadı: {code} {body}")
    return body


def wait_ready(slug, timeout=240):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        _, body = http(f"{PLATFORM}/api/tenants/{slug}")
        if body["status"] == "ready":
            return
        if body["status"] == "failed":
            raise RuntimeError(f"{slug}: {body['message']}")
        time.sleep(0.2)
    raise TimeoutError(slug)


def delete(slug, headers, timeout=240):
    code, body = http(f"{PLATFORM}/api/tenants/{slug}", "DELETE", headers=headers)
    if code != 202:
        raise RuntimeError(f"{slug} silinemedi: {code} {body}")
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if http(f"{PLATFORM}/api/tenants/{slug}")[0] == 404:
            return
        time.sleep(0.2)
    raise TimeoutError(slug)
