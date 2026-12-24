"""Müşteri kayıt defteri ile kiracı rolü/şeması işlemleri."""
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import Settings

SCHEMA = """
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA IF NOT EXISTS platform;
CREATE TABLE IF NOT EXISTS platform.tenants (
    slug        text PRIMARY KEY,
    title       text NOT NULL,
    plan        text NOT NULL,
    status      text NOT NULL CHECK (status IN ('provisioning','ready','failed','deleting')),
    key_hash    text NOT NULL,
    message     text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now(),
    ready_at    timestamptz
);
CREATE TABLE IF NOT EXISTS platform.usage_samples (
    slug       text NOT NULL REFERENCES platform.tenants ON DELETE CASCADE,
    taken_at   timestamptz NOT NULL DEFAULT now(),
    cpu_m      real NOT NULL,
    memory_mi  real NOT NULL
);
CREATE INDEX IF NOT EXISTS usage_samples_idx ON platform.usage_samples (slug, taken_at);
"""


class Database:
    def __init__(self, cfg: Settings):
        self.pool = ConnectionPool(
            kwargs={"host": cfg.db_host, "port": cfg.db_port, "dbname": cfg.db_name,
                    "user": cfg.db_user, "password": cfg.db_password, "sslmode": cfg.db_sslmode,
                    "row_factory": dict_row, "connect_timeout": 5},
            min_size=1, max_size=5, open=False)

    def open(self) -> None:
        self.pool.open(wait=True, timeout=60)
        with self.pool.connection() as conn:
            conn.execute(SCHEMA)

    def close(self) -> None:
        self.pool.close()

    # --- kayıt defteri ---
    def insert(self, slug: str, title: str, plan: str, key_hash: str, limit: int) -> str:
        """'ok', 'exists' veya 'full' döner. Kilit, eşzamanlı kayıtların sınırı aşmasını önler."""
        with self.pool.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(8060)")
            if conn.execute("SELECT 1 FROM platform.tenants WHERE slug = %s", (slug,)).fetchone():
                return "exists"
            if conn.execute("SELECT count(*) AS n FROM platform.tenants").fetchone()["n"] >= limit:
                return "full"
            conn.execute("INSERT INTO platform.tenants (slug, title, plan, status, key_hash) "
                         "VALUES (%s, %s, %s, 'provisioning', %s)", (slug, title, plan, key_hash))
            return "ok"

    def get(self, slug: str) -> dict | None:
        with self.pool.connection() as conn:
            return conn.execute("SELECT * FROM platform.tenants WHERE slug = %s", (slug,)).fetchone()

    def list(self) -> list[dict]:
        with self.pool.connection() as conn:
            return conn.execute("SELECT * FROM platform.tenants ORDER BY created_at").fetchall()

    def set_status(self, slug: str, status: str, message: str = "") -> None:
        with self.pool.connection() as conn:
            conn.execute(
                "UPDATE platform.tenants SET status = %s, message = %s, ready_at = "
                "CASE WHEN %s = 'ready' THEN coalesce(ready_at, now()) ELSE ready_at END WHERE slug = %s",
                (status, message, status, slug))

    def remove(self, slug: str) -> None:
        with self.pool.connection() as conn:
            conn.execute("DELETE FROM platform.tenants WHERE slug = %s", (slug,))

    # --- kiracı izolasyonu ---
    def create_tenant_schema(self, name: str, password: str) -> None:
        """Kiracıya özel rol ve şema. Tekrar çalıştırılırsa yalnızca şifre yenilenir."""
        ident = sql.Identifier(name)
        with self.pool.connection() as conn:
            exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone()
            verb = sql.SQL("ALTER" if exists else "CREATE")
            conn.execute(sql.SQL("{} ROLE {} LOGIN CONNECTION LIMIT 12 PASSWORD {}").format(
                verb, ident, sql.Literal(password)))
            conn.execute(sql.SQL("ALTER ROLE {} SET search_path = {}").format(ident, ident))
            conn.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = '5s'").format(ident))
            # Yönetici süper kullanıcı değildir (Cloud SQL'de de öyle); rol adına şema
            # açabilmek ve sonra silebilmek için o role üye olması gerekir.
            conn.execute(sql.SQL("GRANT {} TO CURRENT_USER").format(ident))
            conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {} AUTHORIZATION {}").format(ident, ident))

    def drop_tenant_schema(self, name: str) -> None:
        ident = sql.Identifier(name)
        with self.pool.connection() as conn:
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone():
                return
            conn.execute(sql.SQL("ALTER ROLE {} NOLOGIN").format(ident))
            conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = %s", (name,))
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(ident))
            conn.execute(sql.SQL("DROP ROLE {}").format(ident))

    # --- kullanım ---
    def add_sample(self, slug: str, cpu_m: float, memory_mi: float) -> None:
        with self.pool.connection() as conn:
            conn.execute("INSERT INTO platform.usage_samples (slug, cpu_m, memory_mi) "
                         "SELECT slug, %s, %s FROM platform.tenants WHERE slug = %s", (cpu_m, memory_mi, slug))
            conn.execute("DELETE FROM platform.usage_samples WHERE taken_at < now() - interval '7 days'")

    def usage_summary(self) -> dict[str, dict]:
        """Son 24 saatin ortalaması ve kiracı şemasının disk boyutu."""
        with self.pool.connection() as conn:
            rows = conn.execute("""
                SELECT t.slug, coalesce(avg(u.cpu_m), 0)::float AS cpu_m,
                       coalesce(avg(u.memory_mi), 0)::float AS memory_mi,
                       coalesce(max(u.cpu_m), 0)::float AS cpu_max_m, count(u.*) AS samples,
                       (SELECT coalesce(sum(pg_total_relation_size(c.oid)), 0)::float / 1048576
                          FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                         WHERE c.relkind = 'r' AND n.nspname = 't_' || replace(t.slug, '-', '_')) AS db_mb
                  FROM platform.tenants t
                  LEFT JOIN platform.usage_samples u
                    ON u.slug = t.slug AND u.taken_at > now() - interval '24 hours'
                 GROUP BY t.slug""").fetchall()
        return {row["slug"]: row for row in rows}
