from datetime import datetime, timedelta, timezone

from sqlalchemy import inspect, text
from sqlalchemy.orm import sessionmaker

from db import database as db_mod


EXPECTED_TABLES = {
    "alerts",
    "audit_log",
    "command_counters",
    "command_dispatches",
    "crowd_reports",
    "historical_disasters",
    "predictions",
    "resources",
    "river_gauges",
    "road_statuses",
    "system_settings",
    "users",
    "zones",
}


def test_build_engine_sqlite_enables_wal_and_check_same_thread(tmp_path, monkeypatch):
    captured = {}
    real_create_engine = db_mod.create_engine

    def spy_create_engine(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return real_create_engine(url, **kwargs)

    monkeypatch.setattr(db_mod, "create_engine", spy_create_engine)
    db_file = tmp_path / "wal_test.db"
    eng = db_mod.build_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        assert captured["kwargs"].get("connect_args") == {"check_same_thread": False}
        assert "pool_pre_ping" not in captured["kwargs"]
        with eng.connect() as conn:
            mode = conn.execute(text("PRAGMA journal_mode")).scalar()
        assert str(mode).lower() == "wal"
    finally:
        eng.dispose()


def test_build_engine_postgres_omits_sqlite_args_and_enables_pre_ping(monkeypatch):
    captured = {}

    class DummyEngine:
        pass

    def fake_create_engine(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return DummyEngine()

    monkeypatch.setattr(db_mod, "create_engine", fake_create_engine)
    db_mod.build_engine("postgres://user:pass@neon.example.com/orion")

    assert captured["url"] == "postgresql://user:pass@neon.example.com/orion"
    assert "connect_args" not in captured["kwargs"]
    assert captured["kwargs"].get("pool_pre_ping") is True


def test_alembic_upgrade_head_on_fresh_sqlite(tmp_path):
    db_file = tmp_path / "fresh_alembic.db"
    eng = db_mod.build_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        db_mod.init_db(target_engine=eng)
        inspector = inspect(eng)
        tables = set(inspector.get_table_names())
        assert EXPECTED_TABLES.issubset(tables)
        assert "alembic_version" in tables
        with eng.connect() as conn:
            rev = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
            assert rev == "0002_add_timestamp_indexes"
            for tbl, idx in (
                ("predictions", "ix_predictions_timestamp"),
                ("alerts", "ix_alerts_timestamp"),
                ("crowd_reports", "ix_crowd_reports_timestamp"),
                ("river_gauges", "ix_river_gauges_timestamp"),
                ("road_statuses", "ix_road_statuses_timestamp"),
            ):
                idxs = {row[1] for row in conn.execute(text(f"PRAGMA index_list('{tbl}')"))}
                assert idx in idxs
    finally:
        eng.dispose()


def test_alembic_upgrade_idempotent_on_legacy_schema_preserves_data(tmp_path):
    db_file = tmp_path / "legacy_alembic.db"
    eng = db_mod.build_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        with eng.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE predictions ("
                    "id INTEGER PRIMARY KEY, timestamp DATETIME, location_name VARCHAR, "
                    "latitude FLOAT, longitude FLOAT, overall_risk VARCHAR, "
                    "primary_threat VARCHAR, weather_data JSON, risk_scores JSON)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO predictions (id, timestamp, location_name, overall_risk, primary_threat) "
                    "VALUES (1, '2026-10-01 00:00:00', 'Bhubaneswar', 'LOW', 'flood')"
                )
            )
            conn.execute(
                text(
                    "CREATE TABLE zones ("
                    "id INTEGER PRIMARY KEY, name VARCHAR, coordinates JSON, "
                    "severity_threshold VARCHAR, notification_channels JSON, "
                    "recipient_emails JSON, user_id VARCHAR, created_at DATETIME, is_active INTEGER)"
                )
            )
            conn.execute(text("INSERT INTO zones (id, name, is_active) VALUES (1, 'Coastal', 1)"))
            conn.execute(
                text(
                    "CREATE TABLE users ("
                    "id INTEGER PRIMARY KEY, email VARCHAR, is_verified INTEGER, "
                    "otp_code VARCHAR, otp_expiry DATETIME, subscribed_zones JSON, created_at DATETIME)"
                )
            )
            conn.execute(text("INSERT INTO users (id, email, is_verified) VALUES (1, 'a@b.com', 1)"))

        # Run twice to verify full idempotency and zero duplicate-column errors
        db_mod.init_db(target_engine=eng)
        db_mod.init_db(target_engine=eng)

        inspector = inspect(eng)
        pred_cols = {c["name"] for c in inspector.get_columns("predictions")}
        assert {
            "pre_override_risk_level",
            "override_applied",
            "model_source",
            "raw_hazard_confidence",
        }.issubset(pred_cols)
        assert "owner_id" in {c["name"] for c in inspector.get_columns("zones")}
        assert "otp_attempts" in {c["name"] for c in inspector.get_columns("users")}
        assert EXPECTED_TABLES.issubset(set(inspector.get_table_names()))

        with eng.connect() as conn:
            assert conn.execute(text("SELECT COUNT(*) FROM predictions")).scalar() == 1
            assert conn.execute(text("SELECT location_name FROM predictions WHERE id=1")).scalar() == "Bhubaneswar"
            assert conn.execute(text("SELECT COUNT(*) FROM zones")).scalar() == 1
            assert conn.execute(text("SELECT COUNT(*) FROM users")).scalar() == 1
            assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0002_add_timestamp_indexes"
            for tbl, idx in (
                ("predictions", "ix_predictions_timestamp"),
                ("alerts", "ix_alerts_timestamp"),
                ("crowd_reports", "ix_crowd_reports_timestamp"),
                ("river_gauges", "ix_river_gauges_timestamp"),
                ("road_statuses", "ix_road_statuses_timestamp"),
            ):
                idxs = {row[1] for row in conn.execute(text(f"PRAGMA index_list('{tbl}')"))}
                assert idx in idxs
    finally:
        eng.dispose()


def test_ensure_utc_handles_naive_and_aware():
    assert db_mod.ensure_utc(None) is None
    naive = datetime(2026, 1, 1, 12, 0, 0)
    assert db_mod.ensure_utc(naive) == datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
    ist = timezone(timedelta(hours=5, minutes=30))
    aware_ist = datetime(2026, 1, 1, 17, 30, 0, tzinfo=ist)
    assert db_mod.ensure_utc(aware_ist) == datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)


def test_prune_old_predictions_deletes_old_and_keeps_recent(tmp_path, monkeypatch):
    db_file = tmp_path / "retention_test.db"
    eng = db_mod.build_engine(f"sqlite:///{db_file.as_posix()}")
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    try:
        db_mod.init_db(target_engine=eng)
        db = Session()
        try:
            # Empty table is a safe no-op
            assert db_mod.prune_old_predictions(db=db, retention_days=90) == 0

            now = datetime.now(timezone.utc)
            old_naive = (now - timedelta(days=120)).replace(tzinfo=None)
            old_aware = now - timedelta(days=100)
            recent = now - timedelta(days=5)

            p_old_naive = db_mod.PredictionRecord(
                timestamp=old_naive,
                location_name="OldNaive",
                overall_risk="LOW",
                primary_threat="flood",
            )
            p_old_aware = db_mod.PredictionRecord(
                timestamp=old_aware,
                location_name="OldAware",
                overall_risk="MEDIUM",
                primary_threat="cyclone",
            )
            p_recent = db_mod.PredictionRecord(
                timestamp=recent,
                location_name="Recent",
                overall_risk="HIGH",
                primary_threat="fire",
            )
            db.add_all([p_old_naive, p_old_aware, p_recent])
            db.commit()
            db.refresh(p_old_naive)

            linked_alert = db_mod.AlertRecord(
                prediction_id=p_old_naive.id,
                alert_type="Email",
                severity="LOW",
                recipient="ops@example.com",
                message="Historical notice",
                status="sent",
            )
            db.add(linked_alert)
            db.commit()

            monkeypatch.setenv("RETENTION_DAYS", "90")
            assert db_mod.get_retention_days() == 90
            deleted = db_mod.prune_old_predictions(db=db)
            assert deleted == 2

            remaining = db.query(db_mod.PredictionRecord).all()
            assert [r.location_name for r in remaining] == ["Recent"]

            # Linked alert preserved with prediction_id unlinked (NULL)
            kept_alert = db.query(db_mod.AlertRecord).first()
            assert kept_alert is not None
            assert kept_alert.prediction_id is None
        finally:
            db.close()
    finally:
        eng.dispose()
