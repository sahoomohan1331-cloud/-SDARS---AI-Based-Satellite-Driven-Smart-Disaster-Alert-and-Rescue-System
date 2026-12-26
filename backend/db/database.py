import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Optional

from dotenv import load_dotenv
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    create_engine,
    event,
    pool,
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

logger = logging.getLogger("orion.db")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Normalize naive SQLite timestamps or aware datetimes to timezone-aware UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def normalize_database_url(url: str) -> str:
    """Normalize legacy postgres:// URLs (e.g. Neon/Heroku) for SQLAlchemy 2.0."""
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://"):]
    return url


def build_engine(database_url: str):
    """Build a SQLAlchemy engine for SQLite (with WAL mode) or PostgreSQL."""
    norm_url = normalize_database_url(database_url)
    is_sqlite = norm_url.lower().startswith("sqlite")
    kwargs = {}
    if is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        # Neon computes suspend after inactivity; recycle stale pooled connections cleanly.
        kwargs["pool_pre_ping"] = True
        kwargs["pool_recycle"] = 300

    eng = create_engine(norm_url, **kwargs)
    if is_sqlite:
        @event.listens_for(eng, "connect")
        def _set_sqlite_wal(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("PRAGMA journal_mode=WAL")
            finally:
                cursor.close()
    return eng


# Database setup
# Absolute path to repository root based on __file__ so DB location is independent of working directory
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_DB_PATH = os.path.join(REPO_ROOT, "sdars_database.db").replace("\\", "/")

# Load backend/.env (without overriding explicit env vars) so Neon DATABASE_URL works from any cwd
_BACKEND_ENV = os.path.join(REPO_ROOT, "backend", ".env")
if os.path.exists(_BACKEND_ENV):
    load_dotenv(_BACKEND_ENV, override=False)

# Allow override by DATABASE_URL environment variable, defaulting to canonical root SQLite DB
DB_URL = normalize_database_url(os.getenv("DATABASE_URL") or f"sqlite:///{DEFAULT_DB_PATH}")

engine = build_engine(DB_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class PredictionRecord(Base):
    __tablename__ = "predictions"

    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime(timezone=True), default=_utcnow, index=True)
    location_name = Column(String)
    latitude = Column(Float)
    longitude = Column(Float)
    overall_risk = Column(String)
    primary_threat = Column(String)
    pre_override_risk_level = Column(String(20), nullable=True)
    override_applied = Column(Boolean, default=False)
    model_source = Column(String(40), nullable=True)
    raw_hazard_confidence = Column(Float, nullable=True)
    
    # Store full JSON for flexibility
    weather_data = Column(JSON)
    risk_scores = Column(JSON) # {fire: 0.3, flood: 0.1, cyclone: 0.0}
    
    # Relationships
    alerts = relationship("AlertRecord", back_populates="prediction")

class AlertRecord(Base):
    __tablename__ = "alerts"

    id = Column(Integer, primary_key=True, index=True)
    prediction_id = Column(Integer, ForeignKey("predictions.id"))
    timestamp = Column(DateTime(timezone=True), default=_utcnow, index=True)
    alert_type = Column(String) # SMS, Email, System
    severity = Column(String)
    recipient = Column(String)
    message = Column(String)
    status = Column(String) # sent, failed, pending

    prediction = relationship("PredictionRecord", back_populates="alerts")

class Zone(Base):
    __tablename__ = "zones"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String)
    coordinates = Column(JSON)  # List of [lat, lon] points
    severity_threshold = Column(String)
    notification_channels = Column(JSON)
    recipient_emails = Column(JSON, default=[]) # List of custom emails for this zone
    user_id = Column(String, default="default_user")
    owner_id = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow)
    is_active = Column(Integer, default=1)

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True)
    is_verified = Column(Integer, default=0) # 0=Pending, 1=Verified
    otp_code = Column(String, nullable=True) # Stores SHA-256 hash of OTP
    otp_expiry = Column(DateTime(timezone=True), nullable=True)
    otp_attempts = Column(Integer, default=0) # Track invalid attempts (max 5)
    subscribed_zones = Column(JSON, default=[]) # List of zone IDs
    created_at = Column(DateTime(timezone=True), default=_utcnow)

class SystemSettings(Base):
    __tablename__ = "system_settings"

    key = Column(String, primary_key=True)
    value = Column(JSON)
    description = Column(String, nullable=True)
    updated_at = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

class CrowdReport(Base):
    """Sprint 3: Citizen ground-truth observations"""
    __tablename__ = "crowd_reports"

    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime(timezone=True), default=_utcnow, index=True)
    latitude = Column(Float)
    longitude = Column(Float)
    location_name = Column(String, nullable=True)
    report_type = Column(String)  # smoke, flooding, tremor, blocked_road, storm_damage
    description = Column(String)
    severity = Column(String, default="MODERATE")  # LOW, MODERATE, HIGH, CRITICAL
    reporter_id = Column(String, nullable=True)  # Anonymous if null
    is_verified = Column(Integer, default=0)  # 0=pending, 1=verified, -1=rejected
    photo_url = Column(String, nullable=True)

class RiverGauge(Base):
    """Sprint 5: River level monitoring (simulated for demo)"""
    __tablename__ = "river_gauges"

    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime(timezone=True), default=_utcnow, index=True)
    station_name = Column(String)
    latitude = Column(Float)
    longitude = Column(Float)
    water_level_m = Column(Float)  # Current water level in meters
    danger_level_m = Column(Float, default=10.0)  # Threshold for danger
    flow_rate = Column(Float, nullable=True)  # m3/s
    status = Column(String, default="NORMAL")  # NORMAL, ALERT, DANGER, SEVERE

class Resource(Base):
    """Sprint 4: Emergency resource inventory"""
    __tablename__ = "resources"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String)
    resource_type = Column(String)  # shelter, hospital, fire_station, vehicle, warehouse
    latitude = Column(Float)
    longitude = Column(Float)
    capacity = Column(Integer, default=0)
    current_occupancy = Column(Integer, default=0)
    status = Column(String, default="AVAILABLE")  # AVAILABLE, FULL, DAMAGED, OFFLINE
    contact_info = Column(String, nullable=True)
    last_updated = Column(DateTime(timezone=True), default=_utcnow, onupdate=_utcnow)

class HistoricalDisaster(Base):
    """Sprint 5: Past disaster events for frequency analysis & benchmarking"""
    __tablename__ = "historical_disasters"

    id = Column(Integer, primary_key=True, index=True)
    disaster_name = Column(String)
    disaster_type = Column(String)  # cyclone, flood, heatwave, landslide, drought
    location_name = Column(String)
    country = Column(String)
    latitude = Column(Float)
    longitude = Column(Float)
    year = Column(Integer)
    severity = Column(String)  # MODERATE, HIGH, CRITICAL
    casualties = Column(Integer, default=0)
    economic_loss_usd_m = Column(Float, default=0.0)
    description = Column(String)


class RoadStatus(Base):
    """Persistent road corridor obstruction & blockage tracking"""
    __tablename__ = "road_statuses"

    id = Column(Integer, primary_key=True, index=True)
    road_id = Column(String, unique=True, index=True)
    name = Column(String)
    latitude = Column(Float)
    longitude = Column(Float)
    status = Column(String, default="OPEN")  # OPEN, BLOCKED, WATERLOGGED, LANDSLIDE
    reason = Column(String)
    detour = Column(String, nullable=True)
    source = Column(String, default="field_report")  # field_report, baseline_corridor
    timestamp = Column(DateTime(timezone=True), default=_utcnow, index=True)


class CommandDispatch(Base):
    """Persistent tactical command dispatch record (replaces in-memory RAM state)."""
    __tablename__ = "command_dispatches"

    id = Column(Integer, primary_key=True, index=True)
    dispatch_id = Column(String, unique=True, index=True, nullable=False)
    action_type = Column(String, nullable=False)
    target_zone = Column(String, nullable=False)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    commander_id = Column(String, nullable=True)
    notes = Column(String, nullable=True)
    status = Column(String, default="EXECUTING")
    timestamp = Column(DateTime(timezone=True), default=_utcnow, index=True)


class CommandCounter(Base):
    """Persistent emergency response resource counters."""
    __tablename__ = "command_counters"

    key = Column(String, primary_key=True)
    value = Column(Integer, nullable=False, default=0)


class AuditLog(Base):
    """Append-only security & mutation audit trail."""
    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime(timezone=True), default=_utcnow, index=True)
    actor_id = Column(Integer, nullable=True)
    actor_email = Column(String, nullable=True)
    actor_role = Column(String, nullable=True)
    action = Column(String, nullable=False, index=True)
    target_type = Column(String, nullable=True)
    target_id = Column(String, nullable=True)
    details = Column(JSON, nullable=True)
    ip_address = Column(String, nullable=True)
    status = Column(String, default="success")  # "success" | "denied"


def log_audit(
    db,
    user_payload,
    action,
    target_type=None,
    target_id=None,
    details=None,
    status="success",
    request=None,
):
    """Append-only audit log. Never raises — audit failures must not break requests."""
    try:
        ip = None
        if request is not None and getattr(request, "client", None) is not None:
            ip = request.client.host
        actor_id = None
        if user_payload and user_payload.get("sub") is not None:
            try:
                actor_id = int(user_payload.get("sub"))
            except (TypeError, ValueError):
                actor_id = None
        entry = AuditLog(
            actor_id=actor_id,
            actor_email=user_payload.get("email") if user_payload else None,
            actor_role=user_payload.get("role") if user_payload else None,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            details=details or {},
            ip_address=ip,
            status=status,
        )
        db.add(entry)
        db.commit()
    except Exception as e:
        try:
            db.rollback()
        except Exception:
            pass
        import logging
        logging.getLogger("orion.audit").warning("audit log failed: %s", e)


def get_retention_days() -> int:
    """Return prediction history retention window in days (default 90)."""
    raw = os.getenv("RETENTION_DAYS", "90")
    try:
        days = int(raw)
    except (TypeError, ValueError):
        days = 90
    return max(1, days)


def prune_old_predictions(db=None, retention_days: Optional[int] = None) -> int:
    """
    Delete PredictionRecord rows older than RETENTION_DAYS (default 90).

    AlertRecord rows linked to pruned predictions are preserved with
    prediction_id set to NULL so alert history stays intact across SQLite
    and PostgreSQL. Safe no-op when no rows exceed the retention window.
    """
    days = get_retention_days() if retention_days is None else max(1, int(retention_days))
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    owns_session = db is None
    session = SessionLocal() if owns_session else db
    try:
        rows = session.query(PredictionRecord.id, PredictionRecord.timestamp).all()
        old_ids = [
            row_id
            for row_id, ts in rows
            if ts is not None and ensure_utc(ts) < cutoff
        ]
        if not old_ids:
            return 0
        session.query(AlertRecord).filter(
            AlertRecord.prediction_id.in_(old_ids)
        ).update({AlertRecord.prediction_id: None}, synchronize_session=False)
        deleted = (
            session.query(PredictionRecord)
            .filter(PredictionRecord.id.in_(old_ids))
            .delete(synchronize_session=False)
        )
        session.commit()
        logger.info(
            "Pruned %d prediction record(s) older than %d days (cutoff=%s)",
            deleted,
            days,
            cutoff.isoformat(),
        )
        return int(deleted)
    except Exception:
        session.rollback()
        raise
    finally:
        if owns_session:
            session.close()


def _resolve_unpooled_migration_url(target_dialect: Optional[str] = None) -> Optional[str]:
    """Return normalized DATABASE_URL_UNPOOLED when migrating PostgreSQL (direct conn for PgBouncer)."""
    if target_dialect == "sqlite":
        return None
    raw = os.getenv("DATABASE_URL_UNPOOLED", "").strip()
    if not raw:
        return None
    norm = normalize_database_url(raw)
    return None if norm.lower().startswith("sqlite") else norm


def init_db(target_engine=None):
    """Run Alembic upgrade head against the database (with safe fallback)."""
    owns_migration_engine = False
    unpooled_url: Optional[str] = None
    if target_engine is not None:
        eng = target_engine
    else:
        app_dialect = getattr(getattr(engine, "dialect", None), "name", None)
        unpooled_url = _resolve_unpooled_migration_url(app_dialect)
        if unpooled_url:
            eng = create_engine(unpooled_url, poolclass=pool.NullPool, pool_pre_ping=True)
            owns_migration_engine = True
        else:
            eng = engine

    alembic_ini = os.path.join(REPO_ROOT, "alembic.ini")
    migrations_dir = os.path.join(REPO_ROOT, "backend", "db", "migrations")
    try:
        from alembic import command
        from alembic.config import Config

        alembic_cfg = Config(alembic_ini)
        alembic_cfg.set_main_option("script_location", migrations_dir)
        alembic_cfg.attributes["skip_logging_config"] = True
        if unpooled_url:
            alembic_cfg.attributes["database_url"] = unpooled_url
        dialect_name = getattr(getattr(eng, "dialect", None), "name", "unknown")
        with eng.begin() as conn:
            alembic_cfg.attributes["connection"] = conn
            command.upgrade(alembic_cfg, "head")
        logger.info("Database migrations ready (dialect=%s)", dialect_name)
    except Exception as exc:
        dialect_name = getattr(getattr(eng, "dialect", None), "name", "unknown")
        logger.warning(
            "Alembic upgrade failed for dialect=%s (%s); falling back to Base.metadata.create_all",
            dialect_name,
            type(exc).__name__,
        )
        Base.metadata.create_all(bind=eng)
    finally:
        if owns_migration_engine:
            eng.dispose()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

if not getattr(sys, "_orion_in_alembic", False):
    try:
        init_db()
    except Exception:
        pass
