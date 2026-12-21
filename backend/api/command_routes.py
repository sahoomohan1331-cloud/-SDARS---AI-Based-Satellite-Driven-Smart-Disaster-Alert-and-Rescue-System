"""
SDARS Emergency Command & Action Dispatch Router
Japan-Inspired Command & Control Decision Support System
"""

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from typing import Optional
from datetime import datetime, timezone

from api.auth_deps import require_admin
from db.database import CommandCounter, CommandDispatch, get_db, log_audit

router = APIRouter(prefix="/api/command", tags=["Command & Dispatch"])

# Honest initial counter defaults when seeding an empty database (0 deployed/broadcast)
DEFAULT_COMMAND_COUNTERS = {
    "broadcast_alerts": 0,
    "rescue_teams_deployed": 0,
    "total_rescue_teams": 12,
    "ambulances_deployed": 0,
    "total_ambulances": 10,
    "open_shelters": 0,
    "total_shelters": 8,
    "roads_blocked": 0,
}


def _ensure_counters(db: Session) -> dict:
    existing = {c.key: c for c in db.query(CommandCounter).all()}
    created = False
    for key, default_val in DEFAULT_COMMAND_COUNTERS.items():
        if key not in existing:
            row = CommandCounter(key=key, value=default_val)
            db.add(row)
            existing[key] = row
            created = True
    if created:
        db.commit()
    return existing


def _serialize_dispatch(row: CommandDispatch) -> dict:
    return {
        "dispatch_id": row.dispatch_id,
        "action_type": row.action_type,
        "target_zone": row.target_zone,
        "latitude": row.latitude,
        "longitude": row.longitude,
        "commander_id": row.commander_id,
        "timestamp": row.timestamp.isoformat() if row.timestamp else None,
        "notes": row.notes,
        "status": row.status,
    }


class DispatchRequest(BaseModel):
    action_type: str = Field(..., json_schema_extra={"example": "BROADCAST_L4_ALERT"})
    target_zone: str = Field(..., json_schema_extra={"example": "Bhubaneswar Coastal Sector 4"})
    latitude: float = Field(..., json_schema_extra={"example": 20.2961})
    longitude: float = Field(..., json_schema_extra={"example": 85.8245})
    commander_id: Optional[str] = Field("CMD-ALPHA-01", json_schema_extra={"example": "CMD-ALPHA-01"})
    notes: Optional[str] = Field("Immediate Level 4 Evacuation Broadcast", json_schema_extra={"example": "Deploy 2 units"})

class ImpactAssessmentRequest(BaseModel):
    latitude: float = Field(..., json_schema_extra={"example": 20.2961})
    longitude: float = Field(..., json_schema_extra={"example": 85.8245})
    hazard_type: str = Field(..., json_schema_extra={"example": "flood"})
    risk_score: float = Field(..., json_schema_extra={"example": 0.82})
    radius_km: Optional[float] = Field(5.0, json_schema_extra={"example": 5.0})

@router.get("/status")
async def get_command_status(db: Session = Depends(get_db)):
    """
    Returns persistent response state, active dispatches, and emergency resource counters.
    """
    counters = {k: row.value for k, row in _ensure_counters(db).items()}
    recent_rows = (
        db.query(CommandDispatch)
        .order_by(CommandDispatch.id.desc())
        .limit(10)
        .all()
    )
    total_active = db.query(CommandDispatch).count()
    serialized = [_serialize_dispatch(r) for r in recent_rows]
    return {
        "status": "OPERATIONAL",
        "system_mode": "JAPAN_LEVEL_4_ACTIVE",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "resource_counters": counters,
        "active_dispatches_count": total_active,
        "recent_dispatches": serialized[:5],
        "dispatch_history": serialized,
    }

@router.post("/dispatch")
async def execute_dispatch_action(
    req: DispatchRequest,
    http_request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    _user=Depends(require_admin),
):
    """
    Executes and persists a tactical command action:
    - BROADCAST_L4_ALERT
    - DEPLOY_RESCUE_TEAM
    - ACTIVATE_SHELTER
    - BLOCK_ROAD
    """
    now_utc = datetime.now(timezone.utc)
    dispatch_id = f"DSP-{int(now_utc.timestamp() * 1000)}"
    counter_rows = _ensure_counters(db)

    if req.action_type == "BROADCAST_L4_ALERT":
        counter_rows["broadcast_alerts"].value += 1
    elif req.action_type == "DEPLOY_RESCUE_TEAM":
        if counter_rows["rescue_teams_deployed"].value < counter_rows["total_rescue_teams"].value:
            counter_rows["rescue_teams_deployed"].value += 1
    elif req.action_type == "ACTIVATE_SHELTER":
        if counter_rows["open_shelters"].value < counter_rows["total_shelters"].value:
            counter_rows["open_shelters"].value += 1
    elif req.action_type == "BLOCK_ROAD":
        counter_rows["roads_blocked"].value += 1

    row = CommandDispatch(
        dispatch_id=dispatch_id,
        action_type=req.action_type,
        target_zone=req.target_zone,
        latitude=req.latitude,
        longitude=req.longitude,
        commander_id=req.commander_id,
        notes=req.notes,
        status="EXECUTING",
        timestamp=now_utc,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    updated_counters = {k: c.value for k, c in counter_rows.items()}

    log_audit(
        db,
        _user,
        "command.dispatch",
        target_type="command",
        target_id=dispatch_id,
        details={
            "action_type": req.action_type,
            "target_zone": req.target_zone,
            "latitude": req.latitude,
            "longitude": req.longitude,
        },
        request=http_request,
    )

    return {
        "status": "DISPATCH_EXECUTED",
        "dispatch_id": dispatch_id,
        "message": f"Action [{req.action_type}] initialized for sector {req.target_zone}",
        "timestamp": row.timestamp.isoformat(),
        "updated_counters": updated_counters,
    }

@router.post("/impact")
async def calculate_impact_assessment(req: ImpactAssessmentRequest):
    """
    Calculates estimated population affected, infrastructure at risk, and shelter needs
    """
    # Formula calibrated against typical population density (e.g. 850 people / km²)
    area_sq_km = 3.14159 * (req.radius_km ** 2) * req.risk_score
    pop_density = 750 + int(req.risk_score * 400)
    affected_population = int(area_sq_km * pop_density)

    hospitals_affected = max(1, int(req.risk_score * 4))
    schools_affected = max(2, int(req.risk_score * 9))
    roads_blocked = max(1, int(req.risk_score * 12))
    shelters_needed = max(1, int(affected_population / 1500))

    return {
        "target_coords": {"lat": req.latitude, "lon": req.longitude},
        "hazard_type": req.hazard_type,
        "risk_score": req.risk_score,
        "estimated_affected_area_sq_km": round(area_sq_km, 2),
        "estimated_affected_population": affected_population,
        "infrastructure_at_risk": {
            "hospitals": hospitals_affected,
            "schools": schools_affected,
            "roads_blocked": roads_blocked,
            "power_substations": max(1, int(req.risk_score * 2))
        },
        "evacuation_plan": {
            "recommended_shelters_count": shelters_needed,
            "estimated_evacuation_time_mins": int(15 + req.risk_score * 35),
            "priority": "HIGH" if req.risk_score > 0.7 else "MEDIUM"
        }
    }
