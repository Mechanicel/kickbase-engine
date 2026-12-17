from fastapi.testclient import TestClient

from kb.api import deps
from kb.api.app import app


def _engine(ok: bool):
    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, *_):
            return None

    class Eng:
        def connect(self):
            if not ok:
                raise RuntimeError("down")
            return Conn()

    return Eng()


def test_health_ok(monkeypatch):
    monkeypatch.setattr(deps, "_engine", _engine(True))
    r = TestClient(app).get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_health_503_when_db_down(monkeypatch):
    monkeypatch.setattr(deps, "_engine", _engine(False))
    r = TestClient(app).get("/health")
    assert r.status_code == 503 and r.json()["db"] == "down"


def test_data_routes_require_login():
    c = TestClient(app)
    for path in ("/api/me", "/api/squad", "/api/market", "/api/league", "/api/players/1/history"):
        assert c.get(path).status_code == 401, path
