"""Müşteri kısa adının (slug) doğrulanması ve kaynak adlarının türetilmesi.

Slug; alt alan adı, namespace ve veritabanı şeması adında kullanıldığı için
yalnızca küçük harf, rakam ve tire kabul edilir. Böylece SQL veya YAML
enjeksiyonu daha en baştan engellenir.
"""
import re

_SLUG = re.compile(r"[a-z](?:[a-z0-9-]{1,28}[a-z0-9])")
# kafe-1-2-3-4.<ip>.nip.io adresi 1.2.3.4'e, yani yabancı bir sunucuya çözülür
_LOOKS_LIKE_IP = re.compile(r"\d+(?:-\d+){3}")
RESERVED = {"www", "api", "admin", "platform", "panel", "mail", "kube", "default"}


class InvalidSlug(ValueError):
    pass


def validate_slug(value: str) -> str:
    slug = value.strip()
    if not _SLUG.fullmatch(slug) or "--" in slug:
        raise InvalidSlug(
            "Adres 3-30 karakter olmalı, harfle başlamalı; yalnızca küçük İngilizce harf, rakam ve tire içerebilir."
        )
    if _LOOKS_LIKE_IP.search(slug):
        raise InvalidSlug("Adres, IP adresine benzeyen bir sayı dizisi içeremez.")
    if slug in RESERVED:
        raise InvalidSlug("Bu adres sistem için ayrılmış, başka bir adres seçin.")
    return slug


def namespace_of(slug: str) -> str:
    return f"tenant-{slug}"


def db_name_of(slug: str) -> str:
    """Şema ve rol adı. Slug'da alt çizgi olamadığı için dönüşüm çakışmaz."""
    return "t_" + slug.replace("-", "_")
