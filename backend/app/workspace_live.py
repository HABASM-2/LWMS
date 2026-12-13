from hashlib import sha256

from fastapi import APIRouter, Depends, HTTPException, Response, WebSocket
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .core.database import get_db
from .core.live import serve_live_updates
from .dependencies import current_user
from .models import (AuditLog, EquipmentUsageRequest, FacilityResource, MaintenanceHistory, MaintenanceRequest,
                     ResourceAsset, ResourceHistory, Schedule, Status, User)
from .router import (MANAGEMENT_ROLES, maintenance_workflow_query, resource_query, role_names, schedule_query,
                     schedule_state, usage_request_query, user_facility_ids)
from .store import REQUEST_ROLES, store_live_summary

live = APIRouter(prefix='/api/v1', tags=['live updates'])
FACILITY_ASSISTANT_ROLES = {'lab_admin', 'laboratory_manager', 'workshop_manager'}
EQUIPMENT_ROLES = MANAGEMENT_ROLES | FACILITY_ASSISTANT_ROLES
MAINTENANCE_ROLES = EQUIPMENT_ROLES | {'maintainer'}
SCHEDULE_ROLES = MANAGEMENT_ROLES | {'lab_admin', 'lecturer'}


def revision(*parts) -> str:
    return sha256(repr(parts).encode()).hexdigest()


def equipment_summary(db: Session, user: User, names: set[str]):
    scoped_resources = resource_query(user).with_only_columns(
        FacilityResource.id, FacilityResource.facility_id, FacilityResource.accepted, FacilityResource.review_status,
        FacilityResource.quantity, FacilityResource.updated_at,
    ).order_by(FacilityResource.id)
    resources = db.execute(scoped_resources).all()
    resource_ids = [row.id for row in resources]
    assets = db.execute(select(ResourceAsset.id, ResourceAsset.updated_at, ResourceAsset.status).where(
        ResourceAsset.resource_id.in_(resource_ids),
    ).order_by(ResourceAsset.id)).all()
    history = db.scalar(select(func.max(ResourceHistory.id)).where(ResourceHistory.resource_id.in_(resource_ids)))
    usage = db.execute(usage_request_query(user).with_only_columns(
        EquipmentUsageRequest.id, EquipmentUsageRequest.status, EquipmentUsageRequest.updated_at,
    ).order_by(EquipmentUsageRequest.id)).all()
    assigned = user_facility_ids(user)
    pending = (sum(row.status == Status.pending for row in usage) if names.intersection(MANAGEMENT_ROLES)
               else sum((row.review_status or ('accepted' if row.accepted else 'pending')) != 'accepted'
                        for row in resources if row.facility_id in assigned))
    transfers = sorted(user.pending_facility_ids or []) if 'lab_admin' in names else []
    facilities = sorted(assigned)
    return {'pending': pending + len(transfers), 'revision': revision(resources, assets, usage, history, transfers, facilities)}


def maintenance_summary(db: Session, user: User, names: set[str]):
    rows = db.execute(maintenance_workflow_query(user).with_only_columns(
        MaintenanceRequest.id, MaintenanceRequest.status, MaintenanceRequest.updated_at,
        MaintenanceRequest.assistant_verification,
    ).order_by(MaintenanceRequest.id)).all()
    visible_ids = [row.id for row in rows]
    history = db.scalar(select(func.max(MaintenanceHistory.id)).where(MaintenanceHistory.request_id.in_(visible_ids)))
    if names.intersection(MANAGEMENT_ROLES):
        pending = sum(row.status == Status.pending for row in rows)
    elif 'maintainer' in names:
        pending = sum(row.status == Status.assigned for row in rows)
    else:
        pending = sum(row.status == Status.completed and not row.assistant_verification for row in rows)
    return {'pending': pending, 'revision': revision(rows, history)}


def schedule_summary(db: Session, user: User):
    rows = db.scalars(schedule_query(user).order_by(Schedule.id)).all()
    latest_edit = db.scalar(select(func.max(AuditLog.id)).where(
        AuditLog.entity == 'schedules', AuditLog.entity_id.in_([row.id for row in rows]),
    ))
    digest = revision([(row.id, row.updated_at, schedule_state(row)) for row in rows], latest_edit)
    return {'revision': digest}


def workspace_snapshot(db: Session, user: User) -> dict:
    names = role_names(user)
    if user.must_change_password or not names.intersection(REQUEST_ROLES | MAINTENANCE_ROLES | SCHEDULE_ROLES):
        raise HTTPException(403, 'Live updates require access to an operational module')
    workshop = {}
    if names.intersection(EQUIPMENT_ROLES):
        workshop['equipment'] = equipment_summary(db, user, names)
    if names.intersection(MAINTENANCE_ROLES):
        workshop['maintenance'] = maintenance_summary(db, user, names)
    if names.intersection(SCHEDULE_ROLES):
        workshop['schedule'] = schedule_summary(db, user)
    return {'workshop': workshop, 'store': store_live_summary(db, user) if names.intersection(REQUEST_ROLES) else None}


@live.get('/live-summary')
def live_workspace_summary(response: Response, db: Session = Depends(get_db), user: User = Depends(current_user)):
    response.headers['Cache-Control'] = 'private, no-store'
    return workspace_snapshot(db, user)


@live.websocket('/live')
async def live_workspace(websocket: WebSocket):
    await serve_live_updates(websocket, workspace_snapshot)
