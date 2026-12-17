from fastapi.testclient import TestClient

from kb.api import app as api_app


def test_health_ok(monkeypatch):
    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, *_):
            return None

    class Eng:
        def connect(self):
            return Conn()

    monkeypatch.setattr(api_app, "_engine", Eng())
    r = TestClient(api_app.app).get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_health_503_when_db_down(monkeypatch):
    class Eng:
        def connect(self):
            raise RuntimeError("down")

    monkeypatch.setattr(api_app, "_engine", Eng())
    r = TestClient(api_app.app).get("/health")
    assert r.status_code == 503 and r.json()["db"] == "down"
