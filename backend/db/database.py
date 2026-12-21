import os
from sqlalchemy import create_engine, Column, Integer, Float, String, Boolean, DateTime, JSON, ForeignKey, text
from sqlalchemy.orm import declarative_base, sessionmaker, relationship
from datetime import datetime, timezone


def _utcnow():
    return datetime.now(timezone.utc)

# Database setup
# Absolute path to repository root based on __file__ so DB location is independent of working directory
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_DB_PATH = os.path.join(REPO_ROOT, "sdars_database.db").replace("\\", "/")

# Allow override by DATABASE_URL environment variable, defaulting to canonical root SQLite DB
DB_URL = os.getenv("DATABASE_URL")
if not DB_URL:
    DB_URL = f"sqlite:///{DEFAULT_DB_PATH}"

engine = create_engine(DB_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class PredictionRecord(Base):
    __tablename__ = "predictions"

    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=_utcnow)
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
    timestamp = Column(DateTime, default=_utcnow)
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
    created_at = Column(DateTime, default=_utcnow)
    is_active = Column(Integer, default=1)

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True)
    is_verified = Column(Integer, default=0) # 0=Pending, 1=Verified
    otp_code = Column(String, nullable=True) # Stores SHA-256 hash of OTP
    otp_expiry = Column(DateTime, nullable=True)
    otp_attempts = Column(Integer, default=0) # Track invalid attempts (max 5)
    subscribed_zones = Column(JSON, default=[]) # List of zone IDs
    created_at = Column(DateTime, default=_utcnow)

class SystemSettings(Base):
    __tablename__ = "system_settings"

    key = Column(String, primary_key=True)
    value = Column(JSON)
    description = Column(String, nullable=True)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

class CrowdReport(Base):
    """Sprint 3: Citizen ground-truth observations"""
    __tablename__ = "crowd_reports"

    id = Column(Integer, primary_key=True, index=True)
    timestamp = Column(DateTime, default=_utcnow)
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
    timestamp = Column(DateTime, default=_utcnow)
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
    last_updated = Column(DateTime, default=_utcnow, onupdate=_utcnow)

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
    timestamp = Column(DateTime, default=lambda: datetime.now(timezone.utc))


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
    timestamp = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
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


# Create all tables
def _migrate_predictions_table():
    """Add honesty/provenance columns to predictions table if absent. Idempotent."""
    with engine.connect() as conn:
        existing = {
            row[1] for row in conn.execute(text("PRAGMA table_info(predictions)"))
        }
        migrations = {
            'pre_override_risk_level':
                'ALTER TABLE predictions ADD COLUMN pre_override_risk_level TEXT',
            'override_applied':
                'ALTER TABLE predictions ADD COLUMN override_applied BOOLEAN DEFAULT 0',
            'model_source':
                'ALTER TABLE predictions ADD COLUMN model_source TEXT',
            'raw_hazard_confidence':
                'ALTER TABLE predictions ADD COLUMN raw_hazard_confidence REAL',
        }
        for col, sql in migrations.items():
            if col not in existing:
                conn.execute(text(sql))
        conn.commit()

def _migrate_zones_table():
    """Add owner_id column to zones table if absent. Idempotent."""
    with engine.connect() as conn:
        existing = {
            row[1] for row in conn.execute(text("PRAGMA table_info(zones)"))
        }
        if "owner_id" not in existing:
            conn.execute(text("ALTER TABLE zones ADD COLUMN owner_id INTEGER"))
            conn.commit()

def init_db():
    Base.metadata.create_all(bind=engine)
    _migrate_predictions_table()
    _migrate_zones_table()
    # Ensure otp_attempts exists on users table if already created
    try:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE users ADD COLUMN otp_attempts INTEGER DEFAULT 0"))
    except Exception:
        pass

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

try:
    init_db()
except Exception:
    pass
