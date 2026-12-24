"""Platformun (kontrol düzlemi) HTTP arayüzü."""
import hashlib
import hmac
import logging
import secrets
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import Settings
from .cost import Prices, allocate
from .database import Database
from .kube import Kube
from .naming import InvalidSlug, namespace_of, validate_slug
from .plans import PLANS
from .provisioner import Provisioner

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("platform")
STATIC = Path(__file__).parent / "static"


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def sample_loop(app: FastAPI, stop: threading.Event) -> None:
    """Kiracıların CPU/bellek tüketimini düzenli aralıklarla kaydeder."""
    while not stop.wait(app.state.cfg.sample_interval):
        try:
            for tenant in app.state.db.list():
                usage = app.state.kube.usage(namespace_of(tenant["slug"]))
                if usage and tenant["status"] == "ready":
                    app.state.db.add_sample(tenant["slug"], *usage)
        except Exception:
            log.exception("kullanım örneği alınamadı")


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = Settings()
    if len(cfg.admin_token) < 16:
        raise RuntimeError("ADMIN_TOKEN en az 16 karakter olmalı")
    app.state.cfg, app.state.db, app.state.kube = cfg, Database(cfg), Kube()
    app.state.db.open()
    app.state.provisioner = Provisioner(cfg, app.state.db, app.state.kube)
    app.state.provisioner.resume()
    stop = threading.Event()
    threading.Thread(target=sample_loop, args=(app, stop), daemon=True).start()
    yield
    stop.set()
    app.state.db.close()


app = FastAPI(title="AnketBulut Platform", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class SignUp(BaseModel):
    title: str = Field(min_length=2, max_length=60)
    slug: str
    plan: str = "baslangic"


def is_admin(request: Request, token: str) -> bool:
    return hmac.compare_digest(token.encode(), request.app.state.cfg.admin_token.encode())


def require_admin(request: Request, x_admin_token: str = Header("")) -> None:
    if not is_admin(request, x_admin_token):
        raise HTTPException(401, "Yönetici anahtarı geçersiz")


@app.get("/")
def signup_page():
    return FileResponse(STATIC / "index.html")


@app.get("/panel")
def admin_page():
    return FileResponse(STATIC / "panel.html")


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/api/config")
def public_config(request: Request):
    return {"base_domain": request.app.state.cfg.base_domain,
            "plans": [{"id": key, "name": p.name, "replicas": p.replicas, "cpu_m": p.cpu_limit_m,
                       "memory_mi": p.memory_limit_mi} for key, p in PLANS.items()]}


@app.post("/api/tenants", status_code=202)
def sign_up(body: SignUp, request: Request):
    state = request.app.state
    try:
        slug = validate_slug(body.slug)
    except InvalidSlug as error:
        raise HTTPException(422, str(error))
    if body.plan not in PLANS:
        raise HTTPException(422, "Bilinmeyen paket")
    # Anahtar yalnızca bu yanıtta görünür; sistemde sadece özeti saklanır
    key = secrets.token_urlsafe(18)
    result = state.db.insert(slug, body.title.strip(), body.plan, hash_key(key), state.cfg.max_tenants)
    if result == "exists":
        raise HTTPException(409, "Bu adres kullanılıyor, başka bir adres seçin")
    if result == "full":
        raise HTTPException(503, "Platform kapasitesi dolu, daha sonra tekrar deneyin")
    state.provisioner.submit_create(slug)
    return {"slug": slug, "url": state.cfg.tenant_url(slug), "manager_key": key}


@app.get("/api/tenants/{slug}")
def tenant_status(slug: str, request: Request):
    tenant = request.app.state.db.get(slug)
    if not tenant:
        raise HTTPException(404, "Müşteri bulunamadı")
    return {"slug": slug, "status": tenant["status"], "message": tenant["message"],
            "url": request.app.state.cfg.tenant_url(slug)}


@app.delete("/api/tenants/{slug}", status_code=202)
def delete_tenant(slug: str, request: Request, x_admin_token: str = Header(""), x_manager_key: str = Header("")):
    """Platform yöneticisi herkesi, müşteri ise yalnızca kendi ortamını silebilir."""
    state = request.app.state
    tenant = state.db.get(slug)
    owner = bool(tenant) and hmac.compare_digest(hash_key(x_manager_key), tenant["key_hash"])
    if not owner and not is_admin(request, x_admin_token):
        raise HTTPException(401, "Bu ortamı silme yetkiniz yok")
    if not tenant:
        raise HTTPException(404, "Müşteri bulunamadı")
    if tenant["status"] in ("provisioning", "deleting"):
        raise HTTPException(409, "Bu ortamda süren bir işlem var")
    state.provisioner.submit_delete(slug)
    return {"slug": slug, "status": "deleting"}


@app.get("/api/report", dependencies=[Depends(require_admin)])
def report(request: Request):
    """Müşteri başına kaynak kullanımı ve maliyet raporu."""
    state, prices = request.app.state, Prices()
    usage = state.db.usage_summary()
    rows, inactive = [], []
    for t in state.db.list():
        plan = PLANS[t["plan"]]
        seconds = (t["ready_at"] - t["created_at"]).total_seconds() if t["ready_at"] else None
        row = {"slug": t["slug"], "title": t["title"], "plan": plan.name, "status": t["status"],
               "message": t["message"], "url": state.cfg.tenant_url(t["slug"]), "provision_seconds": seconds,
               "cpu_request_m": plan.cpu_request_m * plan.replicas,
               "memory_request_mi": plan.memory_request_mi * plan.replicas,
               **{k: v for k, v in usage[t["slug"]].items() if k != "slug"}}
        (rows if t["status"] == "ready" else inactive).append(row)
    return {"total_month_usd": round(prices.total_month, 2), "tenants": allocate(rows, prices) + inactive}
