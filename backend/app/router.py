from datetime import date, datetime, time, timezone
from typing import Any, Literal, Type
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from .core.security import create_token, hash_password, session_generation, verify_password
from .dependencies import current_user, require_roles
from .core.database import get_db
from .models import Announcement, AuditLog, Equipment, EquipmentUsageRequest, Facility, FacilityResource, MaintenanceHistory, MaintenanceRequest, Project, Request, ResourceAsset, ResourceHistory, Role, Schedule, Status, User
from .schemas import AnnouncementIn, EquipmentIn, EquipmentUsageCreate, EquipmentUsageDecision, FacilityIn, FacilityResourceIn, FacilityResourceUpdate, Login, MaintenanceActionIn, MaintenanceAssignmentIn, MaintenanceIn, MaintenanceResolutionIn, MaintenanceVerificationIn, MaintenanceWorkflowCreate, PasswordChange, ProjectDecisionIn, ProjectRequestIn, ProjectUpdate, RequestIn, ResourceActionIn, ResourceReviewIn, ScheduleCreate, ScheduleUpdate, StatusUpdate, Token, UserCreate, UserOut, UserUpdate
from .schemas import MAX_RESOURCE_SERIALS

api=APIRouter(prefix='/api/v1')
COORDINATOR_ROLES={'coordinator','super_admin'}
DEAN_ROLES={'dean'}
CONTROLLER_ROLES={'coordinator','store_controller'}
MANAGEMENT_ROLES=COORDINATOR_ROLES|DEAN_ROLES
OPERATIONAL_USER_ROLES={'lab_admin','maintainer','store_manager','chair','lecturer'}
SCHEDULE_EDIT_ROLES=COORDINATOR_ROLES|{'lecturer'}
class ChairAccessIn(BaseModel):
    enabled: bool
def has_any(user:User,names:set[str]): return bool({role.name for role in user.roles}.intersection(names))
def role_names(user:User): return {role.name for role in user.roles}
def is_controller_account(names:set[str]):
    return bool(names.intersection(CONTROLLER_ROLES)) and names.issubset(CONTROLLER_ROLES|{'chair'})
def user_facility_ids(user:User,include_pending:bool=False):
    ids=set(user.assigned_facility_ids or [])
    if user.assigned_facility_id: ids.add(user.assigned_facility_id)
    if include_pending: ids.update(user.pending_facility_ids or [])
    return ids
def set_user_facility_ids(user:User,ids:set[int]):
    cleaned=sorted(ids);user.assigned_facility_ids=cleaned;user.assigned_facility_id=cleaned[0] if cleaned else None
def validate_user_facilities(db:Session,role_set:set[str],facility_ids:set[int],exclude_user_id:int|None=None):
    if not facility_ids: return
    if 'lab_admin' in role_set:
        for facility_id in facility_ids:
            if not db.get(Facility,facility_id): raise HTTPException(422,'Selected facility does not exist')
    else: raise HTTPException(422,'Facilities can only be assigned to a facility assistant')
def facility_payload(db:Session,facility_id:int):
    facility=db.get(Facility,facility_id)
    return {'id':facility.id,'name':facility.name,'kind':facility.kind,'location':facility.location,'capacity':facility.capacity} if facility else None
def facilities_payload(db:Session,ids:set[int]):
    return [item for item in (facility_payload(db,facility_id) for facility_id in sorted(ids)) if item]
def audit(db:Session,actor:User|None,action:str,entity:str,entity_id:int|None=None):
    db.add(AuditLog(actor_id=actor.id if actor else None,action=action,entity=entity,entity_id=entity_id))
def added_by_name(db:Session,entity:str,entity_id:int):
    event=db.scalar(select(AuditLog).where(AuditLog.entity==entity,AuditLog.entity_id==entity_id,AuditLog.action=='created').order_by(AuditLog.created_at,AuditLog.id).limit(1))
    actor=db.get(User,event.actor_id) if event and event.actor_id else None
    return actor.full_name if actor else 'System'
def user_activity(db:Session,user_id:int):
    rows=db.scalars(select(AuditLog).where(AuditLog.entity=='user',AuditLog.entity_id==user_id).order_by(AuditLog.created_at.desc(),AuditLog.id.desc()).limit(8)).all()
    data=[]
    for row in rows:
        actor=db.get(User,row.actor_id) if row.actor_id else None
        data.append({'id':row.id,'action':row.action,'actor_name':actor.full_name if actor else 'System','created_at':row.created_at})
    return data
def facility_owner(db:Session,facility_id:int,exclude_user_id:int|None=None):
    for user in db.scalars(select(User)).all():
        if exclude_user_id and user.id==exclude_user_id: continue
        if 'lab_admin' in role_names(user) and facility_id in user_facility_ids(user):
            return user
    return None
def facility_has_pending_transfer(db:Session,facility_id:int):
    for user in db.scalars(select(User)).all():
        if facility_id in set(user.pending_facility_ids or []): return True
    return False
def outgoing_pending_facilities(db:Session,user:User):
    owned=user_facility_ids(user);pending=set()
    for other in db.scalars(select(User)).all():
        if other.id!=user.id: pending.update(owned.intersection(set(other.pending_facility_ids or [])))
    return pending
def ensure_user_role_scope(actor:User,target_roles:set[str],target:User|None=None):
    if has_any(actor,DEAN_ROLES):
        allowed_roles=CONTROLLER_ROLES|({'chair'} if target and 'chair' in role_names(target) else set())
        if not is_controller_account(target_roles) or not target_roles.issubset(allowed_roles):
            raise HTTPException(403,'Choose one or more controller roles')
        if target and not is_controller_account(role_names(target)):
            raise HTTPException(403,'Dean can only manage controller accounts')
    elif has_any(actor,COORDINATOR_ROLES):
        if not target_roles or not target_roles.issubset(OPERATIONAL_USER_ROLES): raise HTTPException(403,'Coordinator can only manage operational accounts')
        if target and not role_names(target).issubset(OPERATIONAL_USER_ROLES): raise HTTPException(403,'This protected account cannot be changed from the coordinator workspace')
admin=Depends(require_roles('coordinator','super_admin','laboratory_manager','workshop_manager','lab_admin'))
def page(db:Session, model:Type[Any], skip:int, limit:int, search:str|None=None):
    q=select(model)
    if search and hasattr(model,'name'): q=q.where(model.name.ilike(f'%{search}%'))
    total=len(db.scalars(q).all()); rows=db.scalars(q.offset(skip).limit(limit)).all()
    return {'data':rows,'meta':{'total':total,'skip':skip,'limit':limit}}
def require_new_assistant_handover(db:Session,facility_id:int,actor:User,assistant:User):
    for resource in db.scalars(select(FacilityResource).where(FacilityResource.facility_id==facility_id,FacilityResource.archived.is_(False))).all():
        before=resource_snapshot(resource);resource.revision=(resource.revision or 1)+1;resource.review_status='pending';resource.review_notes=None;resource.accepted=False;resource.submitted_by_id=actor.id;resource.checked_by_id=None;resource.checked_at=None
        record_resource_history(db,resource,actor,'assigned_to_new_assistant',f'Handover assigned to {assistant.full_name}; acceptance is required after first password change',before,before)
def finalize_pending_facility_if_ready(db:Session,assistant:User,facility_id:int,actor:User):
    if facility_id not in set(assistant.pending_facility_ids or []): return
    pending=db.scalar(select(FacilityResource.id).where(FacilityResource.facility_id==facility_id,FacilityResource.archived.is_(False),FacilityResource.review_status!='accepted').limit(1))
    if pending: return
    for other in db.scalars(select(User)).all():
        if other.id!=assistant.id and 'lab_admin' in role_names(other) and facility_id in user_facility_ids(other):
            set_user_facility_ids(other,user_facility_ids(other)-{facility_id})
            audit(db,actor,'facility_transferred_out','user',other.id)
    set_user_facility_ids(assistant,user_facility_ids(assistant)|{facility_id})
    assistant.pending_facility_ids=[value for value in (assistant.pending_facility_ids or []) if value!=facility_id]
    audit(db,actor,'facility_transfer_accepted','user',assistant.id)
def accept_pending_facility_owner(db:Session,assistant:User,facility_id:int,actor:User):
    if facility_id not in set(assistant.pending_facility_ids or []): raise HTTPException(403,'This facility ownership transfer is not pending for your account')
    owner=facility_owner(db,facility_id,assistant.id)
    if owner:
        set_user_facility_ids(owner,user_facility_ids(owner)-{facility_id})
        audit(db,actor,f'facility_transferred_out:{facility_id}','user',owner.id)
    set_user_facility_ids(assistant,user_facility_ids(assistant)|{facility_id})
    assistant.pending_facility_ids=[value for value in (assistant.pending_facility_ids or []) if value!=facility_id]
    require_new_assistant_handover(db,facility_id,actor,assistant)
    audit(db,actor,f'facility_ownership_accepted:{facility_id}','user',assistant.id)
@api.post('/auth/login',response_model=Token)
def login(payload:Login,db:Session=Depends(get_db)):
    generation=session_generation(db)
    user=db.scalar(select(User).where(User.email==payload.email))
    if not user or not verify_password(payload.password,user.password_hash): raise HTTPException(401,'Incorrect email or password')
    if not user.is_active: raise HTTPException(401,'Your account is disabled. Please contact the system administrator.')
    return Token(access_token=create_token(str(user.id),[r.name for r in user.roles],generation),must_change_password=user.must_change_password)
@api.get('/auth/me')
def me(user:User=Depends(current_user),db:Session=Depends(get_db)):
    assigned=user_facility_ids(user);pending=set(user.pending_facility_ids or []);facility=facility_payload(db,user.assigned_facility_id) if user.assigned_facility_id else None
    return {'id':user.id,'email':user.email,'full_name':user.full_name,'is_active':user.is_active,'must_change_password':user.must_change_password,'assigned_facility_id':user.assigned_facility_id,'assigned_facility':facility,'assigned_facility_ids':sorted(assigned),'assigned_facilities':facilities_payload(db,assigned),'pending_facility_ids':sorted(pending),'pending_facilities':facilities_payload(db,pending),'role_names':[role.name for role in user.roles]}
@api.post('/auth/change-password',status_code=204)
def change_password(payload:PasswordChange,user:User=Depends(current_user),db:Session=Depends(get_db)):
    if not verify_password(payload.current_password,user.password_hash): raise HTTPException(400,'Current password is incorrect')
    if payload.new_password==payload.current_password: raise HTTPException(422,'Choose a password different from your current password')
    user.password_hash=hash_password(payload.new_password);user.must_change_password=False;db.commit()
@api.get('/roles')
def roles(db:Session=Depends(get_db),user:User=Depends(require_roles('dean','coordinator','super_admin'))):
    if has_any(user,DEAN_ROLES): return db.scalars(select(Role).where(Role.name.in_(CONTROLLER_ROLES)).order_by(Role.name)).all()
    return db.scalars(select(Role).where(Role.name.in_(OPERATIONAL_USER_ROLES)).order_by(Role.name)).all()
@api.get('/users/chair-access')
def chair_access_users(db:Session=Depends(get_db),actor:User=Depends(require_roles('coordinator','super_admin'))):
    return [{'id':user.id,'full_name':user.full_name,'email':user.email,'is_active':user.is_active,
             'has_chair_access':'chair' in role_names(user)}
            for user in db.scalars(select(User).order_by(User.full_name)).all()]
@api.put('/users/{user_id}/chair-access')
def set_chair_access(user_id:int,payload:ChairAccessIn,db:Session=Depends(get_db),actor:User=Depends(require_roles('coordinator','super_admin'))):
    user=db.get(User,user_id)
    if not user: raise HTTPException(404,'User not found')
    chair=db.scalar(select(Role).where(Role.name=='chair'))
    if not chair: raise HTTPException(409,'Chair role is not installed')
    current='chair' in role_names(user)
    if current==payload.enabled: return {'id':user.id,'has_chair_access':current}
    if not payload.enabled and len(user.roles)==1: raise HTTPException(409,'Assign another role before removing this account\'s only role')
    user.roles=[*user.roles,chair] if payload.enabled else [role for role in user.roles if role.name!='chair']
    audit(db,actor,'chair_access_granted' if payload.enabled else 'chair_access_removed','user',user.id)
    db.commit()
    return {'id':user.id,'has_chair_access':payload.enabled}
@api.get('/users')
def users(skip:int=0,limit:int=Query(25,le=100),search:str|None=None,active:str='active',db:Session=Depends(get_db),user:User=Depends(require_roles('dean','coordinator','super_admin')),
          controller_role:Literal['coordinator','store_controller']|None=None):
    all_users=db.scalars(select(User).order_by(User.full_name)).all()
    if has_any(user,DEAN_ROLES):
        all_users=[u for u in all_users if is_controller_account(role_names(u))
                   and (controller_role is None or controller_role in role_names(u))]
    elif has_any(user,COORDINATOR_ROLES): all_users=[u for u in all_users if role_names(u).issubset(OPERATIONAL_USER_ROLES)]
    if active=='active': all_users=[u for u in all_users if u.is_active]
    elif active=='disabled': all_users=[u for u in all_users if not u.is_active]
    query=(search or '').strip().lower()
    if query: all_users=[u for u in all_users if query in u.full_name.lower() or query in u.email.lower()]
    rows=all_users[skip:skip+limit]
    return {'data':[{'id':u.id,'email':u.email,'full_name':u.full_name,'is_active':u.is_active,'must_change_password':u.must_change_password,'assigned_facility_id':u.assigned_facility_id,'assigned_facility_ids':sorted(user_facility_ids(u)),'assigned_facilities':facilities_payload(db,user_facility_ids(u)),'pending_facility_ids':u.pending_facility_ids or [],'pending_facilities':facilities_payload(db,set(u.pending_facility_ids or [])),'outgoing_pending_facility_ids':sorted(outgoing_pending_facilities(db,u)),'outgoing_pending_facilities':facilities_payload(db,outgoing_pending_facilities(db,u)),'role_names':[r.name for r in u.roles],'added_by_name':added_by_name(db,'user',u.id),'activity':user_activity(db,u.id)} for u in rows],'meta':{'total':len(all_users),'skip':skip,'limit':limit}}
@api.post('/users',response_model=UserOut,status_code=201)
def create_user(payload:UserCreate,db:Session=Depends(get_db),actor:User=Depends(require_roles('dean','coordinator','super_admin'))):
    ensure_user_role_scope(actor,set(payload.role_names))
    if db.scalar(select(User).where(User.email==payload.email)): raise HTTPException(409,'Email is already registered')
    roles=db.scalars(select(Role).where(Role.name.in_(payload.role_names))).all()
    if len(roles)!=len(set(payload.role_names)): raise HTTPException(422,'One or more roles are invalid')
    # Administrators may set a temporary password, otherwise use first-name + password.
    # Every provisioned account must update this initial credential on first login.
    selected_facility_ids=set(payload.assigned_facility_ids or ([] if payload.assigned_facility_id is None else [payload.assigned_facility_id]))
    validate_user_facilities(db,set(payload.role_names),selected_facility_ids)
    default_password=f"{payload.full_name.strip().split()[0].lower()}password"
    user=User(email=payload.email,full_name=payload.full_name,password_hash=hash_password(payload.password or default_password),must_change_password=True,roles=roles); db.add(user);db.flush()
    if selected_facility_ids:
        set_user_facility_ids(user,selected_facility_ids)
        if 'lab_admin' in payload.role_names:
            for facility_id in selected_facility_ids: require_new_assistant_handover(db,facility_id,actor,user)
    audit(db,actor,'created','user',user.id)
    db.commit();db.refresh(user);return user
@api.patch('/users/{user_id}',response_model=UserOut)
def update_user(user_id:int,payload:UserUpdate,db:Session=Depends(get_db),actor:User=Depends(require_roles('dean','coordinator','super_admin'))):
    user=db.get(User,user_id)
    if not user: raise HTTPException(404,'User not found')
    previous_facility_ids=user_facility_ids(user)
    data=payload.model_dump(exclude_unset=True)
    requested_role_names=data.pop('role_names',None)
    if requested_role_names is not None:
        ensure_user_role_scope(actor,set(requested_role_names),user)
        roles=db.scalars(select(Role).where(Role.name.in_(requested_role_names))).all()
        if len(roles)!=len(set(requested_role_names)): raise HTTPException(422,'One or more roles are invalid')
        user.roles=roles
    else: ensure_user_role_scope(actor,role_names(user),user)
    if 'assigned_facility_ids' in data:
        selected_facility_ids=set(data.pop('assigned_facility_ids') or [])
    elif 'assigned_facility_id' in data:
        selected_facility_ids=set([] if data.get('assigned_facility_id') is None else [data.get('assigned_facility_id')])
    else:
        selected_facility_ids=previous_facility_ids
    selected_role_names=requested_role_names if requested_role_names is not None else [role.name for role in user.roles]
    validate_user_facilities(db,set(selected_role_names),selected_facility_ids,user.id)
    if 'assigned_facility_id' in data: data.pop('assigned_facility_id')
    for key,value in data.items(): setattr(user,key,value)
    if selected_facility_ids!=previous_facility_ids:
        set_user_facility_ids(user,selected_facility_ids)
        if 'lab_admin' in selected_role_names:
            for facility_id in selected_facility_ids-previous_facility_ids: require_new_assistant_handover(db,facility_id,actor,user)
    audit(db,actor,'updated','user',user.id)
    try: db.commit()
    except IntegrityError:
        db.rollback();raise HTTPException(409,'Email is already registered')
    db.refresh(user);return user
@api.post('/users/{user_id}/transfer-facilities')
def transfer_facilities(user_id:int,payload:UserUpdate,db:Session=Depends(get_db),actor:User=Depends(require_roles('coordinator','super_admin'))):
    user=db.get(User,user_id)
    if not user or 'lab_admin' not in role_names(user): raise HTTPException(404,'Facility assistant not found')
    facility_ids=set(payload.assigned_facility_ids or ([] if payload.assigned_facility_id is None else [payload.assigned_facility_id]))
    if not facility_ids: raise HTTPException(422,'Select at least one facility to transfer')
    for facility_id in facility_ids:
        if not db.get(Facility,facility_id): raise HTTPException(422,'Selected facility does not exist')
        if facility_has_pending_transfer(db,facility_id): raise HTTPException(409,'This facility already has a pending transfer. Cancel it before requesting another transfer.')
        current_owner=facility_owner(db,facility_id,user.id)
        if not current_owner: raise HTTPException(422,'Only a facility with a current assistant owner can be transferred')
        user.pending_facility_ids=sorted(set(user.pending_facility_ids or [])|{facility_id})
        audit(db,actor,f'facility_transfer_requested:{facility_id}','user',user.id)
        if current_owner: audit(db,actor,f'facility_transfer_pending_from:{facility_id}','user',current_owner.id)
    db.commit();db.refresh(user)
    return {'message':'Facility transfer requested. Ownership changes after the new assistant accepts all transferred resources.','pending_facility_ids':user.pending_facility_ids}
@api.post('/users/transfer-facilities/{facility_id}/cancel')
def cancel_facility_transfer(facility_id:int,db:Session=Depends(get_db),actor:User=Depends(require_roles('coordinator','super_admin'))):
    pending_user=None
    for user in db.scalars(select(User)).all():
        if facility_id in set(user.pending_facility_ids or []):
            pending_user=user;break
    if not pending_user: raise HTTPException(404,'No pending transfer exists for this facility')
    pending_user.pending_facility_ids=[value for value in (pending_user.pending_facility_ids or []) if value!=facility_id]
    for resource in db.scalars(select(FacilityResource).where(FacilityResource.facility_id==facility_id,FacilityResource.archived.is_(False))).all():
        before=resource_snapshot(resource);resource.review_status='accepted';resource.accepted=True;resource.review_notes=None;resource.checked_by_id=None;resource.checked_at=None
        record_resource_history(db,resource,actor,'facility_transfer_cancelled','Transfer cancelled before the requested assistant accepted ownership',before,before)
    audit(db,actor,f'facility_transfer_cancelled:{facility_id}','user',pending_user.id)
    db.commit();return {'message':'Facility transfer cancelled. Current owner remains unchanged.'}
@api.post('/users/facility-transfers/{facility_id}/accept')
def accept_facility_owner_transfer(facility_id:int,db:Session=Depends(get_db),user:User=Depends(require_roles('lab_admin'))):
    accept_pending_facility_owner(db,user,facility_id,user)
    db.commit()
    return {'message':'Facility ownership accepted. Review the transferred equipment before operational use.','facility_id':facility_id}
@api.post('/users/facility-transfers/{facility_id}/reject')
def reject_facility_owner_transfer(facility_id:int,db:Session=Depends(get_db),user:User=Depends(require_roles('lab_admin'))):
    if facility_id not in set(user.pending_facility_ids or []): raise HTTPException(403,'This facility ownership transfer is not pending for your account')
    user.pending_facility_ids=[value for value in (user.pending_facility_ids or []) if value!=facility_id]
    audit(db,user,f'facility_ownership_rejected:{facility_id}','user',user.id)
    db.commit()
    return {'message':'Facility ownership transfer rejected. Current owner remains unchanged.','facility_id':facility_id}
@api.delete('/users/{user_id}',status_code=204)
def delete_user(user_id:int,db:Session=Depends(get_db),actor:User=Depends(require_roles('dean','coordinator','super_admin'))):
    if actor.id==user_id: raise HTTPException(400,'You cannot disable your own account')
    user=db.get(User,user_id)
    if not user: raise HTTPException(404,'User not found')
    ensure_user_role_scope(actor,role_names(user),user)
    user.is_active=False
    audit(db,actor,'disabled','user',user.id);db.commit()
def crud(path:str,model:Type[Any],schema:Type[Any]):
    router=APIRouter(prefix=path,tags=[path.strip('/')])
    @router.get('')
    def list_items(skip:int=0,limit:int=Query(25,le=100),search:str|None=None,db:Session=Depends(get_db),_:User=Depends(current_user)):
        result=page(db,model,skip,limit,search)
        if model is Facility:
            result['data']=[{'id':item.id,'name':item.name,'kind':item.kind,'location':item.location,'capacity':item.capacity,'manager_id':item.manager_id,'created_at':item.created_at,'added_by_name':added_by_name(db,model.__tablename__,item.id)} for item in result['data']]
        return result
    @router.post('',status_code=201)
    def create_item(payload:schema,db:Session=Depends(get_db),user:User=admin):
        data=payload.model_dump();
        if model is Project: data['members']=[db.get(User,i) for i in data.pop('member_ids') if db.get(User,i)]
        if model is MaintenanceRequest: data['requester_id']=user.id
        if model is Request: data['requester_id']=user.id
        obj=model(**data);db.add(obj)
        db.flush();audit(db,user,'created',model.__tablename__,obj.id)
        try: db.commit()
        except IntegrityError:
            db.rollback(); raise HTTPException(409,'A record with this unique value already exists')
        db.refresh(obj);return obj
    @router.get('/{item_id}')
    def get_item(item_id:int,db:Session=Depends(get_db),_:User=Depends(current_user)):
        obj=db.get(model,item_id)
        if not obj: raise HTTPException(404,'Record not found')
        return obj
    @router.patch('/{item_id}')
    def update_item(item_id:int,payload:schema,db:Session=Depends(get_db),user:User=admin):
        obj=db.get(model,item_id)
        if not obj: raise HTTPException(404,'Record not found')
        data=payload.model_dump(exclude_unset=True)
        if model is Project and 'member_ids' in data: obj.members=[db.get(User,i) for i in data.pop('member_ids') if db.get(User,i)]
        for k,v in data.items(): setattr(obj,k,v)
        audit(db,user,'updated',model.__tablename__,obj.id)
        try: db.commit()
        except IntegrityError:
            db.rollback(); raise HTTPException(409,'A record with this unique value already exists')
        db.refresh(obj);return obj
    @router.delete('/{item_id}',status_code=204)
    def delete_item(item_id:int,db:Session=Depends(get_db),user:User=admin):
        obj=db.get(model,item_id)
        if not obj: raise HTTPException(404,'Record not found')
        audit(db,user,'deleted',model.__tablename__,obj.id);db.delete(obj);db.commit()
    return router
for path,model,schema in [('/facilities',Facility,FacilityIn),('/equipment',Equipment,EquipmentIn),('/maintenance',MaintenanceRequest,MaintenanceIn),('/requests',Request,RequestIn),('/announcements',Announcement,AnnouncementIn)]: api.include_router(crud(path,model,schema))

def project_payload(project:Project,db:Session):
    facility=db.get(Facility,project.facility_id) if project.facility_id else None
    requester=db.get(User,project.requested_by_id) if project.requested_by_id else None
    return {'id':project.id,'title':project.title,'description':project.description,'kind':project.kind,'stakeholder_name':project.stakeholder_name,'organization':project.organization,'contact_email':project.contact_email,'requested_by_id':project.requested_by_id,'requester_name':requester.full_name if requester else None,'approval_status':project.approval_status,'approval_notes':project.approval_notes,'approved_by_id':project.approved_by_id,'approved_at':project.approved_at,'status':project.status,'start_date':project.start_date,'end_date':project.end_date,'facility_id':project.facility_id,'facility_name':facility.name if facility else None,'created_at':project.created_at}
@api.get('/projects')
def list_projects(db:Session=Depends(get_db),user:User=Depends(current_user)):
    rows=db.scalars(select(Project).order_by(Project.created_at.desc())).all();roles={role.name for role in user.roles}
    if not roles.intersection(MANAGEMENT_ROLES): rows=[row for row in rows if row.requested_by_id==user.id or row.approval_status=='approved']
    return {'data':[project_payload(row,db) for row in rows]}
@api.post('/projects',status_code=201)
def request_project(payload:ProjectRequestIn,db:Session=Depends(get_db),user:User=Depends(require_roles('coordinator','super_admin','lab_admin'))):
    if payload.facility_id and not db.get(Facility,payload.facility_id): raise HTTPException(422,'Preferred facility does not exist')
    project=Project(**payload.model_dump(),requested_by_id=user.id,approval_status='pending',status='planned');db.add(project);db.flush();audit(db,user,'created','projects',project.id);db.commit();db.refresh(project);return project_payload(project,db)
@api.patch('/projects/{project_id}/decision')
def decide_project(project_id:int,payload:ProjectDecisionIn,db:Session=Depends(get_db),user:User=Depends(require_roles('dean'))):
    project=db.get(Project,project_id)
    if not project: raise HTTPException(404,'Project request not found')
    if project.approval_status!='pending': raise HTTPException(409,'This project request has already been decided')
    project.approval_status=payload.decision;project.approval_notes=payload.notes;project.approved_by_id=user.id;project.approved_at=datetime.now(timezone.utc);audit(db,user,payload.decision,'projects',project.id);db.commit();db.refresh(project);return project_payload(project,db)
@api.patch('/projects/{project_id}')
def update_project(project_id:int,payload:ProjectUpdate,db:Session=Depends(get_db),user:User=Depends(require_roles('coordinator','super_admin'))):
    project=db.get(Project,project_id)
    if not project: raise HTTPException(404,'Project not found')
    for key,value in payload.model_dump(exclude_unset=True).items(): setattr(project,key,value)
    if project.start_date and project.end_date and project.end_date<project.start_date: raise HTTPException(422,'Project end date must be on or after its start date')
    audit(db,user,'updated','projects',project.id);db.commit();db.refresh(project);return project_payload(project,db)
@api.delete('/projects/{project_id}',status_code=204)
def delete_project(project_id:int,db:Session=Depends(get_db),user:User=Depends(require_roles('coordinator','super_admin'))):
    project=db.get(Project,project_id)
    if not project: raise HTTPException(404,'Project not found')
    if db.scalar(select(Schedule).where(Schedule.project_id==project.id).limit(1)): raise HTTPException(409,'Delete project schedules before deleting this project')
    audit(db,user,'deleted','projects',project.id);db.delete(project);db.commit()

def schedule_payload(item:Schedule,db:Session):
    facility=db.get(Facility,item.facility_id);project=db.get(Project,item.project_id) if item.project_id else None;instructor=db.get(User,item.instructor_id) if item.instructor_id else None
    days=item.schedule_days or [item.start_at.weekday()]
    period_start=item.period_start or item.start_at.date();period_end=item.period_end or item.end_at.date();time_from=item.time_from or item.start_at.time();time_to=item.time_to or item.end_at.time();display_start=datetime.combine(period_start,time_from);display_end=datetime.combine(period_start,time_to)
    state=schedule_state(item)
    return {'id':item.id,'title':item.title,'schedule_type':item.schedule_type,'facility_id':item.facility_id,'facility_name':facility.name if facility else None,'instructor_id':item.instructor_id,'instructor_name':item.instructor_name or (instructor.full_name if instructor else None),'student_group':item.student_group,'project_id':item.project_id,'project_title':project.title if project else None,'notes':item.notes,'schedule_days':days,'period_start':period_start,'period_end':period_end,'time_from':time_from,'time_to':time_to,'start_at':display_start,'end_at':display_end,'schedule_state':state,'is_archived':state=='archived','created_at':item.created_at}
def schedule_state(item:Schedule,now:datetime|None=None):
    now=now or datetime.now()
    today=now.date();current_time=now.time();days=set(item.schedule_days or [item.start_at.weekday()])
    period_start=item.period_start or item.start_at.date();period_end=item.period_end or item.end_at.date();time_from=item.time_from or item.start_at.time();time_to=item.time_to or item.end_at.time()
    if datetime.combine(period_end,time_to)<now: return 'archived'
    if item.schedule_type=='project':
        return 'active' if period_start<=today<=period_end else 'upcoming'
    if period_start<=today<=period_end and today.weekday() in days and time_from<=current_time<=time_to: return 'active'
    return 'upcoming'
def anchor_schedule(data:dict):
    days=data.get('schedule_days') or [data['period_start'].weekday()];first=data['period_start']
    for offset in range(7):
        candidate=first.fromordinal(first.toordinal()+offset)
        if candidate.weekday() in days: first=candidate;break
    data['schedule_days']=sorted(set(days));data['time_from']=data.get('time_from') or time.min;data['time_to']=data.get('time_to') or time.max;data['start_at']=datetime.combine(first,data['time_from']);data['end_at']=datetime.combine(first,data['time_to'])
def validate_schedule(db:Session,data:dict,exclude_id:int|None=None):
    if not db.get(Facility,data['facility_id']): raise HTTPException(422,'Selected facility does not exist')
    if data.get('schedule_type')=='project':
        project=db.get(Project,data.get('project_id'))
        if not project or project.approval_status!='approved': raise HTTPException(422,'Only an approved project can be scheduled')
        duplicate=select(Schedule).where(Schedule.project_id==project.id)
        if exclude_id: duplicate=duplicate.where(Schedule.id!=exclude_id)
        if db.scalar(duplicate.limit(1)): raise HTTPException(409,'This approved project is already allocated in the schedule archive or active calendar')
    conflict_query=select(Schedule).where(Schedule.facility_id==data['facility_id'],Schedule.schedule_type==data['schedule_type'])
    if exclude_id: conflict_query=conflict_query.where(Schedule.id!=exclude_id)
    candidate_days=set(data['schedule_days'] or [data['period_start'].weekday()])
    for conflict in db.scalars(conflict_query).all():
        if schedule_state(conflict)=='archived': continue
        conflict_start=conflict.period_start or conflict.start_at.date();conflict_end=conflict.period_end or conflict.end_at.date();conflict_days=set(conflict.schedule_days or [conflict.start_at.weekday()]);conflict_from=conflict.time_from or conflict.start_at.time();conflict_to=conflict.time_to or conflict.end_at.time()
        dates_overlap=data['period_start']<=conflict_end and data['period_end']>=conflict_start
        if data['schedule_type']=='project' and dates_overlap: raise HTTPException(409,f'Project date conflict with "{conflict.title}" in this facility')
        if data['schedule_type']=='class' and dates_overlap and candidate_days.intersection(conflict_days) and data['time_from']<conflict_to and data['time_to']>conflict_from: raise HTTPException(409,f'Time conflict with "{conflict.title}" on a shared weekday in this facility')
@api.get('/schedules')
def list_schedules(db:Session=Depends(get_db),user:User=Depends(current_user)):
    query=schedule_query(user).order_by(Schedule.start_at)
    return {'data':[schedule_payload(row,db) for row in db.scalars(query).all()]}


def schedule_query(user: User):
    query=select(Schedule);roles=role_names(user)
    if 'lab_admin' in roles and not roles.intersection(SCHEDULE_EDIT_ROLES|DEAN_ROLES):
        query=query.where(Schedule.facility_id.in_(user_facility_ids(user)))
    return query
def require_schedule_owner(user: User, item: Schedule):
    if not has_any(user, COORDINATOR_ROLES) and (item.schedule_type != 'class' or item.instructor_id != user.id):
        raise HTTPException(403, 'You can change only your own class schedules')

def apply_lecturer_schedule(user: User, data: dict):
    if has_any(user, COORDINATOR_ROLES):
        return
    if data['schedule_type'] != 'class' or data.get('project_id') is not None:
        raise HTTPException(403, 'Lecturers can publish class schedules only')
    data.update(instructor_id=user.id, instructor_name=None)

@api.post('/schedules',status_code=201)
def create_schedule(payload:ScheduleCreate,db:Session=Depends(get_db),user:User=Depends(require_roles(*SCHEDULE_EDIT_ROLES))):
    data=payload.model_dump()
    apply_lecturer_schedule(user,data)
    anchor_schedule(data);validate_schedule(db,data);item=Schedule(**data);db.add(item);db.flush();audit(db,user,'created','schedules',item.id);db.commit();db.refresh(item);return schedule_payload(item,db)
@api.patch('/schedules/{schedule_id}')
def update_schedule(schedule_id:int,payload:ScheduleUpdate,db:Session=Depends(get_db),user:User=Depends(require_roles(*SCHEDULE_EDIT_ROLES))):
    item=db.get(Schedule,schedule_id)
    if not item: raise HTTPException(404,'Schedule not found')
    require_schedule_owner(user,item)
    data={'title':item.title,'schedule_type':item.schedule_type,'facility_id':item.facility_id,'instructor_name':item.instructor_name,'student_group':item.student_group,'project_id':item.project_id,'notes':item.notes,'schedule_days':item.schedule_days or [item.start_at.weekday()],'period_start':item.period_start or item.start_at.date(),'period_end':item.period_end or item.end_at.date(),'time_from':item.time_from or item.start_at.time(),'time_to':item.time_to or item.end_at.time()};data.update(payload.model_dump(exclude_unset=True))
    apply_lecturer_schedule(user,data)
    if not data['period_end'] or not data['period_start'] or data['period_end']<data['period_start']: raise HTTPException(422,'Schedule period end must be on or after start date')
    if not data['facility_id'] or not data['title'] or not data['schedule_type']: raise HTTPException(422,'Title, type, and facility are required')
    if data['schedule_type']=='class' and (not data.get('time_from') or not data.get('time_to')): raise HTTPException(422,'Class start and end times are required')
    if data['schedule_type']=='class' and data['time_to']<=data['time_from']: raise HTTPException(422,'Schedule end time must be after start time')
    if data['schedule_type']=='class' and not data.get('student_group'): raise HTTPException(422,'Class name or group is required')
    if data['schedule_type']=='class' and not data.get('schedule_days'): raise HTTPException(422,'Select at least one class day')
    days = data.get('schedule_days') or []
    if any(day not in range(7) for day in days) or len(set(days)) != len(days): raise HTTPException(422,'Schedule days are invalid')
    if data['schedule_type']=='project' and not data.get('project_id'): raise HTTPException(422,'Approved project is required')
    anchor_schedule(data)
    validate_schedule(db,data,item.id)
    for key,value in data.items(): setattr(item,key,value)
    audit(db,user,'updated','schedules',item.id);db.commit();db.refresh(item);return schedule_payload(item,db)
@api.delete('/schedules/{schedule_id}',status_code=204)
def delete_schedule(schedule_id:int,db:Session=Depends(get_db),user:User=Depends(require_roles(*SCHEDULE_EDIT_ROLES))):
    item=db.get(Schedule,schedule_id)
    if not item: raise HTTPException(404,'Schedule not found')
    require_schedule_owner(user,item)
    audit(db,user,'deleted','schedules',item.id);db.delete(item);db.commit()

# Public signage and project-intake endpoints intentionally require no JWT.
@api.get('/public/schedules')
def public_schedules(db:Session=Depends(get_db)):
    rows=db.scalars(select(Schedule).order_by(Schedule.period_start,Schedule.start_at)).all()
    rows=[row for row in rows if schedule_state(row)=='active']
    data=[]
    for row in rows:
        payload=schedule_payload(row,db);facility=db.get(Facility,row.facility_id)
        payload.update({'facility_kind':facility.kind if facility else None,'facility_location':facility.location if facility else None})
        data.append(payload)
    return {'data':data}
@api.get('/public/facilities')
def public_facilities(db:Session=Depends(get_db)):
    return {'data':[{'id':row.id,'name':row.name,'kind':row.kind,'location':row.location} for row in db.scalars(select(Facility).order_by(Facility.name)).all()]}
@api.post('/public/project-requests',status_code=201)
def public_project_request(payload:ProjectRequestIn,db:Session=Depends(get_db)):
    if payload.facility_id and not db.get(Facility,payload.facility_id): raise HTTPException(422,'Preferred facility does not exist')
    project=Project(**payload.model_dump(),requested_by_id=None,approval_status='pending',status='planned');db.add(project);db.flush();audit(db,None,'created','projects',project.id);db.commit();db.refresh(project)
    return {'id':project.id,'title':project.title,'approval_status':project.approval_status,'message':'Project request submitted for Dean review'}
@api.get('/facility-resources')
def list_resources(facility_id:int|None=None,include_archived:bool=False,db:Session=Depends(get_db),user:User=Depends(current_user)):
    q=resource_query(user, include_archived=include_archived)
    if facility_id: q=q.where(FacilityResource.facility_id==facility_id)
    rows=db.scalars(q.order_by(FacilityResource.updated_at.desc())).all()
    return {'data':[resource_payload(row,db) for row in rows]}


def resource_query(user: User, *, include_archived: bool = False):
    q=select(FacilityResource)
    if not include_archived: q=q.where(FacilityResource.archived.is_(False))
    roles=role_names(user)
    if not roles.intersection(MANAGEMENT_ROLES) and roles.intersection({'lab_admin','laboratory_manager','workshop_manager'}):
        q=q.where(FacilityResource.facility_id.in_(user_facility_ids(user,include_pending=True)))
    return q
def resource_snapshot(resource:FacilityResource):
    return {'name':resource.name,'category':resource.category,'quantity':resource.quantity,'properties':resource.properties or {},'asset_identifiers':[asset.identifier for asset in resource.assets if asset.status!='retired']}
def resource_retired_assets(resource:FacilityResource):
    return [{'id':asset.id,'identifier':asset.identifier,'status':asset.status,'notes':asset.notes} for asset in resource.assets if asset.status=='retired']
def resource_change_summary(resource:FacilityResource):
    current=resource_snapshot(resource);baseline=resource.last_accepted_snapshot or {}
    baseline_ids=baseline.get('asset_identifiers') or []
    current_ids=current.get('asset_identifiers') or []
    baseline_set=set(baseline_ids);current_set=set(current_ids)
    added=[value for value in current_ids if value not in baseline_set]
    removed=[value for value in baseline_ids if value not in current_set]
    unchanged=[value for value in current_ids if value in baseline_set]
    detail_keys=('name','category','properties')
    details_changed=not baseline or any(current.get(key)!=baseline.get(key) for key in detail_keys)
    return {'revision':resource.revision or 1,'baseline_missing':not bool(baseline),'from_quantity':baseline.get('quantity',0),'to_quantity':current.get('quantity',0),'added_identifiers':added,'removed_identifiers':removed,'unchanged_identifiers':unchanged,'details_changed':details_changed,'baseline_name':baseline.get('name'),'baseline_category':baseline.get('category')}
def summarize_resource_change(before:dict|None,after:dict|None):
    before_ids=(before or {}).get('asset_identifiers') or []
    after_ids=(after or {}).get('asset_identifiers') or []
    added=[value for value in after_ids if value not in set(before_ids)]
    removed=[value for value in before_ids if value not in set(after_ids)]
    parts=[]
    if added: parts.append(f"{len(added)} added")
    if removed: parts.append(f"{len(removed)} removed")
    if not added and not removed:
        change=(after or {}).get('quantity',0)-(before or {}).get('quantity',0)
        if change: parts.append(f"{abs(change)} {'added' if change>0 else 'removed'}")
    if before and after and any(before.get(key)!=after.get(key) for key in ('name','category','properties')): parts.append('details changed')
    return ', '.join(parts) or 'no unit changes'
def resource_payload(resource:FacilityResource,db:Session):
    submitter=db.get(User,resource.submitted_by_id) if resource.submitted_by_id else None;reviewer=db.get(User,resource.checked_by_id) if resource.checked_by_id else None
    review_status=resource.review_status or ('accepted' if resource.accepted else 'pending');change=resource_change_summary(resource)
    return {'id':resource.id,'facility_id':resource.facility_id,'name':resource.name,'category':resource.category,'quantity':resource.quantity,'properties':resource.properties or {},'accepted':resource.accepted,'archived':resource.archived,'review_status':review_status,'review_notes':resource.review_notes,'revision':resource.revision or 1,'submitted_by_id':resource.submitted_by_id,'submitted_by_name':submitter.full_name if submitter else 'System','added_by_name':added_by_name(db,'facility_resources',resource.id),'reviewed_by_name':reviewer.full_name if reviewer else None,'reviewed_at':resource.checked_at,'has_accepted_version':bool(resource.last_accepted_snapshot),'acceptance_required':not resource.archived and review_status!='accepted','pending_change':change,'pending_change_summary':summarize_resource_change(resource.last_accepted_snapshot,resource_snapshot(resource)),'updated_at':resource.updated_at,'assets':[{'id':asset.id,'identifier':asset.identifier,'status':asset.status,'notes':asset.notes} for asset in resource.assets if asset.status!='retired'],'retired_assets':resource_retired_assets(resource)}
def record_resource_history(db:Session,resource:FacilityResource,actor:User,action:str,notes:str|None,before:dict|None,after:dict|None):
    db.add(ResourceHistory(resource_id=resource.id,facility_id=resource.facility_id,actor_id=actor.id,action=action,revision=resource.revision or 1,notes=notes,before_snapshot=before,after_snapshot=after))
def reconcile_resource_assets(db:Session,resource:FacilityResource,identifiers:list[str],quantity:int):
    all_assets={asset.identifier:asset for asset in resource.assets}
    for asset in resource.assets:
        if asset.status!='retired' and asset.identifier not in identifiers: asset.status='retired'
    for identifier in identifiers:
        if identifier in all_assets:
            if all_assets[identifier].status=='retired': all_assets[identifier].status='available'
        else: resource.assets.append(ResourceAsset(resource_id=resource.id,identifier=identifier,status='available'))
    resource.quantity=quantity
def ensure_assistant_ready(db:Session,user:User):
    if user.must_change_password: raise HTTPException(403,'Change your initial password before using the workspace')
    ids=user_facility_ids(user)
    if not ids: raise HTTPException(403,'No laboratory or workshop is assigned to your account')
    unreviewed=None
    for resource in db.scalars(select(FacilityResource).where(FacilityResource.facility_id.in_(ids),FacilityResource.archived.is_(False),FacilityResource.review_status!='accepted')).all():
        if resource.facility_id in ids and facility_has_pending_transfer(db,resource.facility_id):
            continue
        unreviewed=resource.id;break
    if unreviewed: raise HTTPException(403,'Review every pending or rejected resource handover before starting operational work')
@api.post('/facility-resources',status_code=201)
def create_resource(payload:FacilityResourceIn,db:Session=Depends(get_db),user:User=Depends(require_roles('coordinator','super_admin'))):
    if not db.get(Facility,payload.facility_id): raise HTTPException(422,'Selected facility does not exist')
    values=payload.model_dump(exclude={'asset_identifiers'});resource=FacilityResource(**values,review_status='pending',accepted=False,revision=1,submitted_by_id=user.id);db.add(resource);db.flush()
    db.add_all([ResourceAsset(resource_id=resource.id,identifier=value,status='available') for value in payload.asset_identifiers])
    db.flush();record_resource_history(db,resource,user,'created_and_submitted',f'Version 1 submitted with {resource.quantity} original device(s) for assistant verification',None,resource_snapshot(resource));audit(db,user,'created','facility_resources',resource.id)
    try: db.commit()
    except IntegrityError: db.rollback();raise HTTPException(409,'A serial or asset number is already registered')
    db.refresh(resource);return resource_payload(resource,db)
@api.patch('/facility-resources/{resource_id}')
def update_resource(resource_id:int,payload:FacilityResourceUpdate,db:Session=Depends(get_db),user:User=Depends(require_roles('coordinator','super_admin'))):
    resource=db.get(FacilityResource,resource_id)
    if not resource: raise HTTPException(404,'Resource not found')
    before=resource_snapshot(resource)
    values=payload.model_dump(exclude_unset=True,exclude={'asset_identifiers'})
    identifiers=payload.asset_identifiers
    current_identifiers=before.get('asset_identifiers') or []
    quantity=payload.quantity if payload.quantity is not None else (len(identifiers) if identifiers else resource.quantity)
    accepted=resource.last_accepted_snapshot
    if accepted and (identifiers is not None or payload.quantity is not None):
        minimum=resource.quantity if resource.review_status=='accepted' else min(resource.quantity,accepted.get('quantity',resource.quantity))
        if quantity < minimum:
            raise HTTPException(422,'Accepted resource quantity cannot be reduced here. Add new units only.')
        if resource.review_status=='accepted' and quantity==resource.quantity:
            raise HTTPException(422,'Add at least one new unit before submitting another accepted resource revision.')
    if identifiers is not None:
        if accepted and not set(current_identifiers).issubset(identifiers):
            raise HTTPException(422,'Accepted resource units cannot be reduced or removed here. Add new units only.')
        if accepted and bool(accepted.get('asset_identifiers'))!=bool(identifiers):
            raise HTTPException(422,'The tracking method is fixed after the resource is accepted')
        if len(identifiers)>max(MAX_RESOURCE_SERIALS,len(current_identifiers)):
            raise HTTPException(422,f'Register a maximum of {MAX_RESOURCE_SERIALS} serial numbers per resource')
        if identifiers and len(identifiers)!=quantity: raise HTTPException(422,'Quantity must equal the number of serial or asset identifiers')
        reconcile_resource_assets(db,resource,identifiers,quantity);values['quantity']=quantity
    elif payload.quantity is not None and current_identifiers and quantity!=len(current_identifiers):
        raise HTTPException(422,'Provide the serial numbers when changing tracked quantity')
    for key,value in values.items(): setattr(resource,key,value)
    resource.revision=(resource.revision or 1)+1;resource.submitted_by_id=user.id;resource.review_status='pending';resource.review_notes=None;resource.accepted=False;resource.checked_by_id=None;resource.checked_at=None
    db.flush();after=resource_snapshot(resource);summary=summarize_resource_change(before,after)
    action='edited_and_resubmitted'
    if 'added' in summary and 'removed' not in summary and 'details changed' not in summary: action='added_units_submitted'
    elif 'removed' in summary and 'added' not in summary and 'details changed' not in summary: action='removed_units_submitted'
    record_resource_history(db,resource,user,action,f'Revision {resource.revision} submitted for assistant review: {summary}',before,after);audit(db,user,'updated','facility_resources',resource.id)
    try: db.commit()
    except IntegrityError: db.rollback();raise HTTPException(409,'A serial or asset number is already registered')
    db.refresh(resource);return resource_payload(resource,db)
@api.delete('/facility-resources/{resource_id}',status_code=204)
def delete_resource(resource_id:int,db:Session=Depends(get_db),user:User=Depends(require_roles('coordinator','super_admin'))):
    resource=db.get(FacilityResource,resource_id)
    if not resource: raise HTTPException(404,'Resource not found')
    before=resource_snapshot(resource);resource.archived=True;resource.review_status='archived';resource.accepted=False
    record_resource_history(db,resource,user,'archived','Resource removed from active inventory',before,None);audit(db,user,'archived','facility_resources',resource.id)
    db.commit()
@api.post('/facility-resources/{resource_id}/accept')
def accept_resource(resource_id:int,db:Session=Depends(get_db),user:User=Depends(require_roles('lab_admin'))):
    return review_resource(resource_id,ResourceReviewIn(decision='accepted',notes='Inventory reviewed and accepted'),db,user)
@api.post('/facility-resources/{resource_id}/review')
def review_resource(resource_id:int,payload:ResourceReviewIn,db:Session=Depends(get_db),user:User=Depends(require_roles('lab_admin','laboratory_manager','workshop_manager'))):
    if user.must_change_password: raise HTTPException(403,'Change your initial password before reviewing assigned resources')
    resource=db.get(FacilityResource,resource_id)
    if not resource: raise HTTPException(404,'Resource not found')
    if resource.facility_id not in user_facility_ids(user,include_pending=True):
        raise HTTPException(403,'You are not assigned to this facility')
    if resource.archived: raise HTTPException(409,'Archived resources cannot be reviewed')
    if resource.review_status=='accepted': raise HTTPException(409,'This revision has already been accepted')
    before=resource_snapshot(resource);resource.review_status=payload.decision;resource.accepted=payload.decision=='accepted';resource.review_notes=payload.notes;resource.checked_by_id=user.id;resource.checked_at=datetime.now(timezone.utc)
    if resource.accepted: resource.last_accepted_snapshot=before
    review_note=payload.notes or (f'Version {resource.revision or 1} accepted and locked as current inventory' if resource.accepted else f'Version {resource.revision or 1} rejected and returned for correction')
    record_resource_history(db,resource,user,payload.decision,review_note,before,before)
    if resource.accepted: finalize_pending_facility_if_ready(db,user,resource.facility_id,user)
    db.commit();db.refresh(resource);return resource_payload(resource,db)
@api.post('/facility-resources/facilities/{facility_id}/accept-all')
def accept_facility_transfer(facility_id:int,payload:ResourceReviewIn,db:Session=Depends(get_db),user:User=Depends(require_roles('lab_admin'))):
    if user.must_change_password: raise HTTPException(403,'Change your initial password before accepting transferred resources')
    if facility_id not in user_facility_ids(user): raise HTTPException(403,'Accept the facility ownership before reviewing transferred equipment')
    resources=db.scalars(select(FacilityResource).where(FacilityResource.facility_id==facility_id,FacilityResource.archived.is_(False))).all()
    if not resources: raise HTTPException(404,'No active resources found for this facility')
    pending=[resource for resource in resources if resource.review_status!='accepted']
    if not pending: raise HTTPException(409,'No resource handover is waiting for acceptance in this facility')
    for resource in pending:
        before=resource_snapshot(resource);resource.review_status='accepted';resource.accepted=True;resource.review_notes=payload.notes;resource.checked_by_id=user.id;resource.checked_at=datetime.now(timezone.utc);resource.last_accepted_snapshot=before
        record_resource_history(db,resource,user,'accepted',payload.notes or f'Facility resource group accepted with version {resource.revision or 1}',before,before)
    finalize_pending_facility_if_ready(db,user,facility_id,user)
    db.commit()
    return {'message':'Facility handover accepted. All pending resource versions are now current.','facility_id':facility_id,'accepted_resources':len(pending)}
@api.post('/facility-resources/{resource_id}/resubmit')
def resubmit_resource(resource_id:int,payload:ResourceActionIn,db:Session=Depends(get_db),user:User=Depends(require_roles('coordinator','super_admin'))):
    resource=db.get(FacilityResource,resource_id)
    if not resource or resource.archived: raise HTTPException(404,'Active resource not found')
    if resource.review_status=='accepted': raise HTTPException(409,'Edit the accepted resource to create a new review revision')
    before=resource_snapshot(resource);resource.revision=(resource.revision or 1)+1;resource.review_status='pending';resource.review_notes=None;resource.accepted=False;resource.submitted_by_id=user.id;resource.checked_by_id=None;resource.checked_at=None
    record_resource_history(db,resource,user,'resubmitted',payload.notes,before,before);db.commit();db.refresh(resource);return resource_payload(resource,db)
@api.post('/facility-resources/{resource_id}/restore')
def restore_resource(resource_id:int,payload:ResourceActionIn,db:Session=Depends(get_db),user:User=Depends(require_roles('coordinator','super_admin'))):
    resource=db.get(FacilityResource,resource_id)
    if not resource or resource.archived: raise HTTPException(404,'Active resource not found')
    snapshot=resource.last_accepted_snapshot
    if not snapshot: raise HTTPException(409,'This resource has no previously accepted version')
    before=resource_snapshot(resource)
    for key in ('name','category','properties'): setattr(resource,key,snapshot[key])
    reconcile_resource_assets(db,resource,snapshot['asset_identifiers'],snapshot['quantity']);resource.revision=(resource.revision or 1)+1;resource.review_status='pending';resource.review_notes=None;resource.accepted=False;resource.submitted_by_id=user.id;resource.checked_by_id=None;resource.checked_at=None
    db.flush();record_resource_history(db,resource,user,'restored_and_resubmitted',payload.notes,before,resource_snapshot(resource));db.commit();db.refresh(resource);return resource_payload(resource,db)
@api.get('/facility-resources/{resource_id}/history')
def resource_history(resource_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    resource=db.get(FacilityResource,resource_id)
    if not resource: raise HTTPException(404,'Resource not found')
    roles={role.name for role in user.roles}
    if not roles.intersection(MANAGEMENT_ROLES) and resource.facility_id not in user_facility_ids(user,include_pending=True): raise HTTPException(403,'You cannot view this resource history')
    rows=db.scalars(select(ResourceHistory).where(ResourceHistory.resource_id==resource.id).order_by(ResourceHistory.created_at.desc(),ResourceHistory.id.desc())).all()
    return {'data':[{'id':row.id,'action':row.action,'revision':row.revision,'notes':row.notes,'before_snapshot':row.before_snapshot,'after_snapshot':row.after_snapshot,'created_at':row.created_at,'actor_id':row.actor_id,'actor_name':db.get(User,row.actor_id).full_name if row.actor_id and db.get(User,row.actor_id) else 'System'} for row in rows]}
@api.get('/equipment-usage-requests')
def list_usage_requests(db:Session=Depends(get_db),user:User=Depends(current_user)):
    rows=db.scalars(usage_request_query(user).order_by(EquipmentUsageRequest.created_at.desc())).all()
    return {'data':[{'id':row.id,'resource_id':row.resource_id,'facility_id':row.facility_id,'requester_id':row.requester_id,'quantity':row.quantity,'usage_type':row.usage_type,'purpose':row.purpose,'asset_ids':row.asset_ids or [],'asset_identifiers':row.asset_identifiers or [],'status':row.status,'decision_notes':row.decision_notes,'approver_id':row.approver_id,'decided_at':row.decided_at,'created_at':row.created_at} for row in rows]}


def usage_request_query(user: User):
    q=select(EquipmentUsageRequest)
    if not has_any(user, MANAGEMENT_ROLES): q=q.where(EquipmentUsageRequest.requester_id==user.id)
    return q
@api.post('/equipment-usage-requests',status_code=201)
def create_usage_request(payload:EquipmentUsageCreate,db:Session=Depends(get_db),user:User=Depends(require_roles('lab_admin'))):
    ensure_assistant_ready(db,user)
    resource=db.get(FacilityResource,payload.resource_id)
    if not resource or resource.archived: raise HTTPException(404,'Active resource not found')
    if resource.facility_id not in user_facility_ids(user): raise HTTPException(403,'You may only request resources from your assigned facility')
    if payload.quantity>resource.quantity: raise HTTPException(422,'Requested quantity exceeds available inventory')
    selected_assets=[]
    if payload.asset_ids:
        pending_rows=db.scalars(select(EquipmentUsageRequest).where(EquipmentUsageRequest.resource_id==resource.id,EquipmentUsageRequest.status==Status.pending)).all()
        already_requested={asset_id for row in pending_rows for asset_id in (row.asset_ids or [])}
        for asset_id in payload.asset_ids:
            asset=db.get(ResourceAsset,asset_id)
            if not asset or asset.resource_id!=resource.id or asset.status=='retired': raise HTTPException(422,'Selected serial number is not available for this resource')
            if asset_id in already_requested: raise HTTPException(409,f'{asset.identifier} already has a pending usage request')
            selected_assets.append(asset)
    request=EquipmentUsageRequest(resource_id=resource.id,facility_id=resource.facility_id,requester_id=user.id,quantity=payload.quantity,usage_type=payload.usage_type,purpose=payload.purpose,asset_ids=[asset.id for asset in selected_assets],asset_identifiers=[asset.identifier for asset in selected_assets])
    db.add(request);db.commit();db.refresh(request);return request
@api.patch('/equipment-usage-requests/{request_id}/decision')
def decide_usage_request(request_id:int,payload:EquipmentUsageDecision,db:Session=Depends(get_db),user:User=Depends(require_roles('coordinator','super_admin'))):
    request=db.get(EquipmentUsageRequest,request_id)
    if not request: raise HTTPException(404,'Usage request not found')
    if request.status!=Status.pending: raise HTTPException(409,'This request has already been decided')
    resource=db.get(FacilityResource,request.resource_id)
    before=resource_snapshot(resource) if resource else None
    if payload.decision=='approved':
        if not resource or resource.quantity<request.quantity: raise HTTPException(409,'Insufficient resource quantity for approval')
        resource.quantity-=request.quantity
        for asset_id in request.asset_ids or []:
            asset=db.get(ResourceAsset,asset_id)
            if asset and asset.resource_id==resource.id:
                asset.status='retired';asset.notes=f'{request.usage_type} by approved usage request #{request.id}'
        if resource.quantity==0: resource.archived=True
        request.status=Status.approved
    else: request.status=Status.rejected
    request.approver_id=user.id;request.decision_notes=payload.notes;request.decided_at=datetime.now(timezone.utc)
    if payload.decision=='approved' and resource:
        db.flush()
        serials=', '.join(request.asset_identifiers or [])
        notes=f'Approved {request.usage_type} usage request #{request.id}: {serials or str(request.quantity)+" quantity-only unit(s)"}'
        record_resource_history(db,resource,user,f'usage_{request.usage_type}',notes,before,resource_snapshot(resource))
    db.commit();db.refresh(request);return request
def maintenance_event(db:Session,item:MaintenanceRequest,actor:User,action:str,old:Status|str|None,new:Status|str|None,notes:str|None=None):
    db.add(MaintenanceHistory(request_id=item.id,actor_id=actor.id,action=action,from_status=old.value if isinstance(old,Status) else old,to_status=new.value if isinstance(new,Status) else new,notes=notes))


def closure_reason(notes: str | None) -> str:
    reason = (notes or '').strip()
    if len(reason) < 2:
        raise HTTPException(422, 'Describe the repair or give the reason for closing this report')
    return reason
@api.get('/maintenance-workflow')
def maintenance_workflow_list(db:Session=Depends(get_db),user:User=Depends(current_user)):
    rows=db.scalars(maintenance_workflow_query(user).order_by(MaintenanceRequest.created_at.desc())).all()
    return {'data':[{'id':x.id,'title':x.title,'details':x.details,'priority':x.priority,'kind':x.kind,'status':x.status,'resource_id':x.resource_id,'asset_id':x.asset_id,'asset_identifier':db.get(ResourceAsset,x.asset_id).identifier if x.asset_id and db.get(ResourceAsset,x.asset_id) else None,'facility_id':x.facility_id,'requester_id':x.requester_id,'technician_id':x.technician_id,'completion_notes':x.completion_notes,'resolution':x.resolution,'assistant_verification':x.assistant_verification,'verification_notes':x.verification_notes,'verified_at':x.verified_at,'parent_request_id':x.parent_request_id,'cost':float(x.cost) if x.cost is not None else None,'created_at':x.created_at,'updated_at':x.updated_at} for x in rows]}


def maintenance_workflow_query(user: User):
    names=role_names(user)
    q=select(MaintenanceRequest).where(MaintenanceRequest.resource_id.is_not(None))
    if not names.intersection(MANAGEMENT_ROLES):
        owner=MaintenanceRequest.technician_id if 'maintainer' in names else MaintenanceRequest.requester_id
        q=q.where(owner==user.id)
    return q
@api.post('/maintenance-workflow',status_code=201)
def create_maintenance_workflow(payload:MaintenanceWorkflowCreate,db:Session=Depends(get_db),user:User=Depends(require_roles('lab_admin','laboratory_manager','workshop_manager'))):
    ensure_assistant_ready(db,user)
    resource=db.get(FacilityResource,payload.resource_id)
    if not resource: raise HTTPException(404,'Resource not found')
    if resource.facility_id not in user_facility_ids(user): raise HTTPException(403,'Resource is not in your assigned facility')
    assets=[]
    for asset_id in payload.asset_ids:
        asset=db.get(ResourceAsset,asset_id)
        if not asset or asset.resource_id!=resource.id or asset.status=='retired': raise HTTPException(422,'Select valid serial or asset numbers for this resource')
        duplicate=db.scalar(select(MaintenanceRequest).where(MaintenanceRequest.asset_id==asset.id,MaintenanceRequest.status.not_in([Status.completed,Status.rejected])).limit(1))
        if duplicate: raise HTTPException(409,f'{asset.identifier} already has an open maintenance request')
        assets.append(asset)
    data=payload.model_dump(exclude={'asset_id','asset_ids'})
    created=[]
    for asset in assets:
        item=MaintenanceRequest(**data,asset_id=asset.id,facility_id=resource.facility_id,requester_id=user.id,status=Status.pending)
        asset.status='maintenance';db.add(item);db.flush();maintenance_event(db,item,user,'submitted',None,Status.pending,f'{asset.identifier}: {payload.details}');created.append(item)
    db.commit()
    for item in created: db.refresh(item)
    return created[0] if len(created)==1 else {'data':created}
@api.get('/maintenance-workflow/{request_id}/history')
def maintenance_history(request_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    item=db.get(MaintenanceRequest,request_id)
    if not item: raise HTTPException(404,'Maintenance request not found')
    roles={role.name for role in user.roles}
    if not roles.intersection(MANAGEMENT_ROLES) and item.requester_id!=user.id and item.technician_id!=user.id: raise HTTPException(403,'You cannot view this history')
    rows=db.scalars(select(MaintenanceHistory).where(MaintenanceHistory.request_id==request_id).order_by(MaintenanceHistory.created_at,MaintenanceHistory.id)).all()
    return {'data':[{'id':row.id,'action':row.action,'from_status':row.from_status,'to_status':row.to_status,'notes':row.notes,'created_at':row.created_at,'actor_id':row.actor_id,'actor_name':db.get(User,row.actor_id).full_name if db.get(User,row.actor_id) else 'System'} for row in rows]}
@api.get('/resource-assets/{asset_id}/maintenance-history')
def asset_maintenance_history(asset_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    asset=db.get(ResourceAsset,asset_id)
    if not asset: raise HTTPException(404,'Asset not found')
    resource=db.get(FacilityResource,asset.resource_id);roles={role.name for role in user.roles}
    if not roles.intersection(MANAGEMENT_ROLES) and resource.facility_id not in user_facility_ids(user,include_pending=True) and 'maintainer' not in roles: raise HTTPException(403,'You cannot view this asset history')
    requests=db.scalars(select(MaintenanceRequest).where(MaintenanceRequest.asset_id==asset.id).order_by(MaintenanceRequest.created_at.desc())).all()
    return {'asset':{'id':asset.id,'identifier':asset.identifier,'status':asset.status},'resource':{'id':resource.id,'name':resource.name},'data':[{'id':item.id,'title':item.title,'details':item.details,'priority':item.priority,'status':item.status,'resolution':item.resolution,'completion_notes':item.completion_notes,'assistant_verification':item.assistant_verification,'created_at':item.created_at,'events':[{'id':event.id,'action':event.action,'from_status':event.from_status,'to_status':event.to_status,'notes':event.notes,'created_at':event.created_at,'actor_name':db.get(User,event.actor_id).full_name if db.get(User,event.actor_id) else 'System'} for event in db.scalars(select(MaintenanceHistory).where(MaintenanceHistory.request_id==item.id).order_by(MaintenanceHistory.created_at)).all()]} for item in requests]}
@api.post('/maintenance-workflow/{request_id}/approve')
def approve_maintenance(request_id:int,payload:MaintenanceActionIn,db:Session=Depends(get_db),user:User=Depends(require_roles('coordinator','super_admin'))):
    item=db.get(MaintenanceRequest,request_id)
    if not item or item.status!=Status.pending: raise HTTPException(409,'Only pending requests can be approved')
    old=item.status;item.status=Status.approved;maintenance_event(db,item,user,'approved',old,item.status,payload.notes);db.commit();return item
@api.post('/maintenance-workflow/{request_id}/reject')
def reject_maintenance(request_id:int,payload:MaintenanceActionIn,db:Session=Depends(get_db),user:User=Depends(require_roles('coordinator','super_admin'))):
    item=db.get(MaintenanceRequest,request_id)
    if not item or item.status not in (Status.pending,Status.approved): raise HTTPException(409,'Request cannot be rejected')
    reason=closure_reason(payload.notes)
    old=item.status;item.status=Status.rejected;item.completion_notes=reason
    if item.asset_id:
        asset=db.get(ResourceAsset,item.asset_id)
        if asset: asset.status='available'
    maintenance_event(db,item,user,'rejected',old,item.status,reason);db.commit();return item
@api.post('/maintenance-workflow/{request_id}/assign')
def assign_maintenance(request_id:int,payload:MaintenanceAssignmentIn,db:Session=Depends(get_db),user:User=Depends(require_roles('coordinator','super_admin'))):
    item=db.get(MaintenanceRequest,request_id);technician=db.get(User,payload.technician_id)
    if not item or item.status!=Status.approved: raise HTTPException(409,'Approve the request before assigning a maintainer')
    if not technician or 'maintainer' not in {r.name for r in technician.roles}: raise HTTPException(422,'Selected user is not a maintainer')
    old=item.status;item.technician_id=technician.id;item.status=Status.assigned;maintenance_event(db,item,user,'assigned',old,item.status,payload.notes or technician.full_name);db.commit();return item
@api.post('/maintenance-workflow/{request_id}/start')
def start_maintenance(request_id:int,payload:MaintenanceActionIn,db:Session=Depends(get_db),user:User=Depends(require_roles('maintainer'))):
    item=db.get(MaintenanceRequest,request_id)
    if not item or item.technician_id!=user.id or item.status!=Status.assigned: raise HTTPException(409,'This task cannot be started')
    old=item.status;item.status=Status.in_progress;maintenance_event(db,item,user,'started',old,item.status,payload.notes);db.commit();return item
@api.post('/maintenance-workflow/{request_id}/progress')
def maintenance_progress(request_id:int,payload:MaintenanceActionIn,db:Session=Depends(get_db),user:User=Depends(require_roles('maintainer'))):
    item=db.get(MaintenanceRequest,request_id)
    if not item or item.technician_id!=user.id or item.status!=Status.in_progress: raise HTTPException(409,'Task is not in progress')
    maintenance_event(db,item,user,'progress',item.status,item.status,payload.notes);db.commit();return item
@api.post('/maintenance-workflow/{request_id}/resolve')
def resolve_maintenance(request_id:int,payload:MaintenanceResolutionIn,db:Session=Depends(get_db),user:User=Depends(require_roles('maintainer'))):
    item=db.get(MaintenanceRequest,request_id)
    if not item or item.technician_id!=user.id or item.status!=Status.in_progress: raise HTTPException(409,'Task is not in progress')
    reason=closure_reason(payload.notes)
    old=item.status;item.status=Status.completed;item.resolution=payload.resolution;item.completion_notes=reason;item.cost=payload.cost
    if item.asset_id:
        asset=db.get(ResourceAsset,item.asset_id)
        if asset: asset.status='awaiting_verification' if payload.resolution=='fixed' else 'maintenance'
    maintenance_event(db,item,user,payload.resolution,old,item.status,reason);db.commit();return item
@api.post('/maintenance-workflow/{request_id}/outsourced-result')
def outsourced_maintenance_result(request_id:int,payload:MaintenanceResolutionIn,db:Session=Depends(get_db),user:User=Depends(require_roles('coordinator','super_admin'))):
    item=db.get(MaintenanceRequest,request_id)
    if not item or item.status in (Status.completed,Status.rejected): raise HTTPException(409,'Only open maintenance requests can be documented')
    reason=closure_reason(payload.notes)
    old=item.status;item.status=Status.completed;item.resolution=payload.resolution;item.completion_notes=reason;item.cost=payload.cost
    if item.asset_id:
        asset=db.get(ResourceAsset,item.asset_id)
        if asset: asset.status='awaiting_verification' if payload.resolution=='fixed' else 'maintenance'
    maintenance_event(db,item,user,'outsourced_fixed' if payload.resolution=='fixed' else 'outsourced_not_fixed',old,item.status,reason);db.commit();return item
@api.post('/maintenance-workflow/{request_id}/verify')
def verify_maintenance(request_id:int,payload:MaintenanceVerificationIn,db:Session=Depends(get_db),user:User=Depends(require_roles('lab_admin'))):
    item=db.get(MaintenanceRequest,request_id)
    if not item or item.requester_id!=user.id or item.status!=Status.completed: raise HTTPException(409,'Only your completed request can be verified')
    if item.assistant_verification: raise HTTPException(409,'This repair has already been verified')
    item.assistant_verification='accepted' if payload.verified else 'follow_up_requested';item.verification_notes=payload.notes;item.verified_at=datetime.now(timezone.utc)
    if item.asset_id:
        asset=db.get(ResourceAsset,item.asset_id)
        if asset: asset.status='available' if payload.verified else 'maintenance'
    maintenance_event(db,item,user,'fix_verified' if payload.verified else 'follow_up_requested',item.status,item.status,payload.notes)
    follow_up=None
    if not payload.verified:
        follow_up=MaintenanceRequest(title=f'Follow-up: {item.title}',details=payload.notes,priority=item.priority,kind=item.kind,status=Status.pending,resource_id=item.resource_id,asset_id=item.asset_id,facility_id=item.facility_id,requester_id=user.id,parent_request_id=item.id)
        db.add(follow_up);db.flush();maintenance_event(db,follow_up,user,'follow_up_submitted',None,Status.pending,payload.notes)
    db.commit();return {'verified':payload.verified,'follow_up_request_id':follow_up.id if follow_up else None}
@api.patch('/maintenance/{item_id}/status')
def update_maintenance_status(item_id:int,payload:StatusUpdate,db:Session=Depends(get_db),user:User=Depends(require_roles('coordinator','super_admin','maintainer'))):
    item=db.get(MaintenanceRequest,item_id)
    if not item: raise HTTPException(404,'Record not found')
    terminal=payload.status in (Status.completed, Status.rejected)
    notes=closure_reason(payload.completion_notes) if terminal else payload.completion_notes
    old=item.status;item.status=payload.status;item.completion_notes=notes
    maintenance_event(db,item,user,'closed' if terminal else 'status_updated',old,item.status,notes)
    db.commit();return item
@api.get('/dashboard')
def dashboard(db:Session=Depends(get_db),_:User=Depends(current_user)):
    return {'equipment':len(db.scalars(select(Equipment)).all()),'open_maintenance':len(db.scalars(select(MaintenanceRequest).where(MaintenanceRequest.status.not_in(['completed','rejected']))).all()),'active_projects':len(db.scalars(select(Project).where(Project.status=='active')).all()),'upcoming_sessions':len(db.scalars(select(Schedule)).all())}
