"""Kiracıya ait anket uygulaması.

Kod hangi müşteriye hizmet verdiğini bilmez: yalnızca kendisine verilen
veritabanı kullanıcısıyla bağlanır ve o kullanıcı tek bir şemayı görebilir.
"""
import hashlib
import hmac
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field, field_validator

STATIC = Path(__file__).parent / "static"
SCHEMA = """
SELECT pg_advisory_xact_lock(hashtext(current_schema()));
CREATE TABLE IF NOT EXISTS surveys (
    id serial PRIMARY KEY, question text NOT NULL, created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS options (
    id serial PRIMARY KEY, survey_id int NOT NULL REFERENCES surveys ON DELETE CASCADE,
    label text NOT NULL, votes int NOT NULL DEFAULT 0);
"""

pool = ConnectionPool(
    kwargs={"host": os.environ.get("DB_HOST"), "port": os.environ.get("DB_PORT", "5432"),
            "dbname": os.environ.get("DB_NAME"), "user": os.environ.get("DB_USER"),
            "password": os.environ.get("DB_PASSWORD"), "sslmode": os.environ.get("DB_SSLMODE", "require"),
            "row_factory": dict_row, "connect_timeout": 5},
    min_size=1, max_size=3, timeout=5, open=False)
schema_ready = threading.Event()


def prepare_schema() -> None:
    """Veritabanı geç açılırsa uygulama çökmez, hazır olana kadar yeniden dener."""
    while not schema_ready.is_set():
        try:
            with pool.connection() as conn:
                conn.execute(SCHEMA)
            schema_ready.set()
        except Exception as error:
            print(f"veritabanı bekleniyor: {type(error).__name__}", flush=True)
            threading.Event().wait(2)


@asynccontextmanager
async def lifespan(_: FastAPI):
    pool.open()
    threading.Thread(target=prepare_schema, daemon=True).start()
    yield
    pool.close()


app = FastAPI(title="Anket", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class NewSurvey(BaseModel):
    question: str = Field(min_length=3, max_length=200)
    options: list[str] = Field(min_length=2, max_length=8)

    @field_validator("options")
    @classmethod
    def clean(cls, values: list[str]) -> list[str]:
        values = [v.strip() for v in values]
        if any(not v or len(v) > 80 for v in values) or len(set(values)) != len(values):
            raise ValueError("Seçenekler boş, tekrarlı veya 80 karakterden uzun olamaz")
        return values


class Vote(BaseModel):
    option_id: int


def require_manager(x_manager_key: str = Header("")) -> None:
    digest = hashlib.sha256(x_manager_key.encode()).hexdigest()
    expected = os.environ.get("MANAGER_KEY_HASH", "")
    if not expected or not hmac.compare_digest(digest, expected):
        raise HTTPException(401, "Yönetim anahtarı geçersiz")


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html")


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/readyz")
def readyz():
    """Veritabanına ulaşamayan pod trafik almaz."""
    if not schema_ready.is_set():
        raise HTTPException(503, "Veritabanı hazır değil")
    try:
        with pool.connection() as conn:
            conn.execute("SELECT 1")
    except Exception:
        raise HTTPException(503, "Veritabanına ulaşılamıyor")
    return {"ok": True}


@app.get("/api/info")
def info():
    return {"title": os.environ.get("TENANT_TITLE", "Anket")}


@app.get("/api/surveys")
def list_surveys():
    with pool.connection() as conn:
        return conn.execute("""
            SELECT s.id, s.question, json_agg(json_build_object(
                     'id', o.id, 'label', o.label, 'votes', o.votes) ORDER BY o.id) AS options
              FROM surveys s JOIN options o ON o.survey_id = s.id
             GROUP BY s.id ORDER BY s.id DESC LIMIT 100""").fetchall()


@app.post("/api/surveys", status_code=201, dependencies=[Depends(require_manager)])
def create_survey(body: NewSurvey):
    with pool.connection() as conn:  # tek transaction: seçeneksiz anket oluşamaz
        survey_id = conn.execute("INSERT INTO surveys (question) VALUES (%s) RETURNING id",
                                 (body.question.strip(),)).fetchone()["id"]
        for label in body.options:
            conn.execute("INSERT INTO options (survey_id, label) VALUES (%s, %s)", (survey_id, label))
    return {"id": survey_id}


@app.post("/api/surveys/{survey_id}/vote")
def vote(survey_id: int, body: Vote):
    with pool.connection() as conn:
        # Artırma tek SQL komutunda: aynı anda gelen oylar kaybolmaz
        row = conn.execute("UPDATE options SET votes = votes + 1 WHERE id = %s AND survey_id = %s RETURNING votes",
                           (body.option_id, survey_id)).fetchone()
    if not row:
        raise HTTPException(404, "Seçenek bulunamadı")
    return row


@app.delete("/api/surveys/{survey_id}", status_code=204, dependencies=[Depends(require_manager)])
def delete_survey(survey_id: int):
    with pool.connection() as conn:
        if not conn.execute("DELETE FROM surveys WHERE id = %s RETURNING id", (survey_id,)).fetchone():
            raise HTTPException(404, "Anket bulunamadı")
