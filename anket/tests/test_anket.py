"""Veritabanı gerektirmeyen testler: yetki ve girdi doğrulama."""
import hashlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parents[1]))
from app.main import NewSurvey, app  # noqa: E402

client = TestClient(app)  # "with" yok: lifespan ve veritabanı başlamaz
SURVEY = {"question": "Hangi gün?", "options": ["Salı", "Çarşamba"]}


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("MANAGER_KEY_HASH", hashlib.sha256(b"dogru").hexdigest())


def test_survey_needs_manager_key():
    assert client.post("/api/surveys", json=SURVEY).status_code == 401
    assert client.post("/api/surveys", json=SURVEY, headers={"X-Manager-Key": "yanlis"}).status_code == 401


def test_missing_hash_never_grants_access(monkeypatch):
    monkeypatch.delenv("MANAGER_KEY_HASH")
    assert client.post("/api/surveys", json=SURVEY, headers={"X-Manager-Key": ""}).status_code == 401


@pytest.mark.parametrize("options", [["tek"], ["a", " a "], ["a", " "], ["a", "b" * 81]])
def test_bad_options_are_rejected(options):
    with pytest.raises(ValueError):
        NewSurvey(question="Soru?", options=options)


def test_not_ready_without_database():
    assert client.get("/healthz").status_code == 200
    assert client.get("/readyz").status_code == 503
