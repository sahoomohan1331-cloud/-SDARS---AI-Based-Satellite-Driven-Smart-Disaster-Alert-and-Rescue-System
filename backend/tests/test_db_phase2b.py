import logging

from fastapi.testclient import TestClient

from api import server as server_mod
from db import database as db_mod


def test_startup_lifespan_runs_init_db_and_retention_safely(monkeypatch, caplog):
    calls = {"init": 0, "prune_days": []}

    def fake_init_db():
        calls["init"] += 1

    def fake_prune(db=None, retention_days=None):
        calls["prune_days"].append(retention_days)
        return 0

    async def _noop_async(*args, **kwargs):
        return None

    monkeypatch.setenv("RETENTION_DAYS", "45")
    monkeypatch.setattr(server_mod, "init_db", fake_init_db)
    monkeypatch.setattr(server_mod, "prune_old_predictions", fake_prune)
    monkeypatch.setattr("services.gdacs_service.get_cached_gdacs_events", _noop_async)
    monkeypatch.setattr("services.sachet_service.get_cached_sachet_alerts", _noop_async)

    with caplog.at_level(logging.INFO):
        with TestClient(server_mod.app) as client:
            resp = client.get("/api/health")
            assert resp.status_code == 200

    assert calls["init"] == 1
    assert calls["prune_days"] == [45]
    assert "dialect=" in caplog.text
    assert "postgresql://" not in caplog.text


def test_startup_lifespan_survives_retention_error(monkeypatch):
    def fake_init_db():
        return None

    def failing_prune(db=None, retention_days=None):
        raise RuntimeError("simulated retention failure")

    async def _noop_async(*args, **kwargs):
        return None

    monkeypatch.setattr(server_mod, "init_db", fake_init_db)
    monkeypatch.setattr(server_mod, "prune_old_predictions", failing_prune)
    monkeypatch.setattr("services.gdacs_service.get_cached_gdacs_events", _noop_async)
    monkeypatch.setattr("services.sachet_service.get_cached_sachet_alerts", _noop_async)

    with TestClient(server_mod.app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200


def test_init_db_logs_dialect_without_credentials(tmp_path, caplog):
    db_file = tmp_path / "dialect_log.db"
    eng = db_mod.build_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        with caplog.at_level(logging.INFO, logger="orion.db"):
            db_mod.init_db(target_engine=eng)
        assert "dialect=sqlite" in caplog.text
        assert str(db_file) not in caplog.text
    finally:
        eng.dispose()
