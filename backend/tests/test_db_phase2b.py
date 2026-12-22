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


def test_build_engine_postgres_sets_pool_recycle():
    """Verify Postgres engine enables pre_ping and 300s recycle for Neon idle suspend."""
    from sqlalchemy import pool as sa_pool

    eng = db_mod.build_engine("postgresql://user:pass@ep-pooler.us-east-2.aws.neon.tech/neondb?sslmode=require")
    try:
        assert eng.dialect.name == "postgresql"
        assert eng.pool._pre_ping is True
        assert eng.pool._recycle == 300
        assert not isinstance(eng.pool, sa_pool.NullPool)
    finally:
        eng.dispose()


def test_init_db_prefers_unpooled_url_for_postgres(tmp_path, monkeypatch):
    """When app engine is PostgreSQL, init_db migrates via DATABASE_URL_UNPOOLED NullPool engine."""
    from types import SimpleNamespace

    shadow_db = tmp_path / "unpooled_sim.db"
    shadow_eng = db_mod.create_engine(
        f"sqlite:///{shadow_db.as_posix()}", connect_args={"check_same_thread": False}
    )
    disposed = {"count": 0}
    orig_dispose = shadow_eng.dispose

    def tracked_dispose():
        disposed["count"] += 1
        return orig_dispose()

    monkeypatch.setattr(shadow_eng, "dispose", tracked_dispose)
    captured = {}

    def fake_create_engine(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return shadow_eng

    monkeypatch.setattr(db_mod, "create_engine", fake_create_engine)
    monkeypatch.setattr(db_mod, "engine", SimpleNamespace(dialect=SimpleNamespace(name="postgresql")))
    monkeypatch.setenv("DATABASE_URL_UNPOOLED", "postgres://user:pass@direct.neon.tech/neondb?sslmode=require")

    db_mod.init_db()

    assert captured["url"] == "postgresql://user:pass@direct.neon.tech/neondb?sslmode=require"
    assert captured["kwargs"].get("pool_pre_ping") is True
    assert disposed["count"] == 1


def test_resolve_unpooled_skips_when_sqlite(monkeypatch):
    """SQLite runs must never accidentally connect to DATABASE_URL_UNPOOLED."""
    monkeypatch.setenv("DATABASE_URL_UNPOOLED", "postgresql://user:pass@direct.neon.tech/neondb")
    assert db_mod._resolve_unpooled_migration_url("sqlite") is None
    assert (
        db_mod._resolve_unpooled_migration_url("postgresql")
        == "postgresql://user:pass@direct.neon.tech/neondb"
    )
