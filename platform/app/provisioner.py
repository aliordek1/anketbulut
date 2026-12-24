"""Müşteri ortamını açan ve kapatan iş akışı.

Bütün adımlar tekrar çalıştırılabilir (idempotent). Platform podu işin
ortasında ölürse, açılışta resume() yarım kalan işleri baştan yürütür.
"""
import logging
import secrets
from concurrent.futures import ThreadPoolExecutor

from . import manifests
from .config import Settings
from .naming import db_name_of, namespace_of
from .plans import PLANS

log = logging.getLogger("provisioner")


class Provisioner:
    def __init__(self, cfg: Settings, db, kube, executor=None):
        self.cfg, self.db, self.kube = cfg, db, kube
        self.executor = executor or ThreadPoolExecutor(max_workers=3, thread_name_prefix="provision")

    def submit_create(self, slug: str) -> None:
        self.executor.submit(self.create, slug)

    def submit_delete(self, slug: str) -> None:
        self.db.set_status(slug, "deleting")
        self.executor.submit(self.delete, slug)

    def resume(self) -> None:
        for tenant in self.db.list():
            if tenant["status"] == "provisioning":
                self.submit_create(tenant["slug"])
            elif tenant["status"] == "deleting":
                self.submit_delete(tenant["slug"])

    def create(self, slug: str) -> None:
        tenant = self.db.get(slug)
        role, password = db_name_of(slug), secrets.token_urlsafe(24)
        try:
            self.db.set_status(slug, "provisioning", "Veritabanı şeması açılıyor")
            self.db.create_tenant_schema(role, password)
            self.db.set_status(slug, "provisioning", "Kubernetes ortamı kuruluyor")
            for obj in manifests.all_for(slug, tenant["title"], PLANS[tenant["plan"]], self.cfg,
                                         db_role=role, db_password=password,
                                         key_hash=tenant["key_hash"], revision=secrets.token_hex(4)):
                self.kube.apply(obj)
            self.db.set_status(slug, "provisioning", "Uygulama başlatılıyor")
            self.kube.wait_deployment(namespace_of(slug), "anket", self.cfg.ready_timeout)
            self.db.set_status(slug, "provisioning", "Adres ve sertifika kontrol ediliyor")
            self._wait_address(slug)
            self.db.set_status(slug, "ready")
            log.info("kiracı hazır: %s", slug)
        except Exception:
            log.exception("kurulum başarısız, geri alınıyor: %s", slug)
            self._rollback(slug)

    def _wait_address(self, slug: str) -> None:
        """Sertifika alınamazsa yeniden istetir. Let's Encrypt saatte 5 hatalı denemeye izin verir; burada en çok 4 yapılır."""
        host, https = f"{slug}.{self.cfg.base_domain}", bool(self.cfg.cert_resolver)
        attempts = 4 if https else 1
        for attempt in range(1, attempts + 1):
            if attempt > 1:
                log.warning("sertifika yeniden isteniyor: %s (%d/%d)", slug, attempt, attempts)
                self.kube.apply(manifests.ingress(slug, self.cfg, attempt))
            try:
                return self.kube.wait_reachable(self.cfg.ingress_probe_url, host,
                                                self.cfg.ready_timeout // attempts, verify=https)
            except TimeoutError:
                if attempt == attempts:
                    raise

    def _rollback(self, slug: str) -> None:
        """Yarım kurulan ortam para harcamasın diye kaynaklar temizlenir, kayıt 'failed' kalır."""
        try:
            self._cleanup(slug)
            self.db.set_status(slug, "failed", "Kurulum başarısız oldu, kaynaklar geri alındı")
        except Exception:
            log.exception("geri alma da başarısız: %s", slug)
            self.db.set_status(slug, "failed", "Kurulum başarısız, temizlik için kaydı silmeyi deneyin")

    def delete(self, slug: str) -> None:
        try:
            self._cleanup(slug)
            self.db.remove(slug)
            log.info("kiracı silindi: %s", slug)
        except Exception:
            log.exception("silme başarısız: %s", slug)
            self.db.set_status(slug, "failed", "Silme tamamlanamadı, tekrar deneyin")

    def _cleanup(self, slug: str) -> None:
        # Önce podlar gider, sonra veri: tersi sırada çalışan uygulama hata verirdi
        self.kube.delete_namespace(namespace_of(slug), self.cfg.ready_timeout)
        self.db.drop_tenant_schema(db_name_of(slug))
