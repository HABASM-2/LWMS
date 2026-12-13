"""Standalone materials store workflow, separate from equipment handover."""
import base64
import binascii
import secrets
from contextlib import suppress
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, WebSocket
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.orm import Session

from .core.database import get_db
from .core.live import serve_live_updates
from .core.uploads import UPLOAD_ROOT, lock_upload_writes
from .dependencies import current_user, require_roles
from .models import (AuditLog, DeanAuthorizationMarks, Store, StoreAllocation, StoreEvent,
                     StoreItem, StoreLot, StoreMovement, StorePersonalSignature, StoreRequest, StoreRequestLine,
                     StoreRequestSignature, User)

store = APIRouter(prefix='/api/v1/store', tags=['materials store'])
STOCK_REVIEW_ROLES = {'store_controller', 'super_admin'}
STORE_ROLES = STOCK_REVIEW_ROLES | {'dean'}
REQUEST_ROLES = STORE_ROLES | {'store_manager', 'chair'}
UPLOADS = UPLOAD_ROOT / 'store'
MARK_IMAGE_LIMIT = 512 * 1024
MARK_BASE64_LIMIT = 4 * ((MARK_IMAGE_LIMIT + 2) // 3)
PersonalSigner = Literal['chair', 'store_manager']
DOCUMENT_LIMIT = 5_000_000
REPORT_TIMEZONE = timezone(timedelta(hours=3))


def mark_media_type(content: bytes) -> str | None:
    if content.startswith(b'\x89PNG\r\n\x1a\n') and content[12:16] == b'IHDR' and content[-8:-4] == b'IEND':
        return 'image/png'
    if content.startswith(b'\xff\xd8\xff') and content.endswith(b'\xff\xd9'):
        return 'image/jpeg'
    return None


def decode_mark(encoded: str, label: str) -> bytes:
    try:
        content = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise HTTPException(422, f'{label} must be a PNG or JPEG image')
    if len(content) > MARK_IMAGE_LIMIT or not mark_media_type(content):
        raise HTTPException(422, f'{label} must be a PNG or JPEG image of at most 512 KB')
    return content


def current_dean_marks_id(db: Session, dean_id: int) -> int | None:
    return db.scalar(select(DeanAuthorizationMarks.id).where(
        DeanAuthorizationMarks.dean_id == dean_id,
    ).order_by(DeanAuthorizationMarks.id.desc()).limit(1))


def mark_data_url(content: bytes) -> str:
    return f'data:{mark_media_type(content)};base64,{base64.b64encode(content).decode("ascii")}'


def request_signature(encoded: str | None, kind: str) -> bytes | None:
    if encoded is None:
        return None
    if kind != 'consumable':
        raise HTTPException(422, 'Signature uploads are for consumable requests')
    return decode_mark(encoded, 'Signature')

def roles(user: User) -> set[str]:
    return {role.name for role in user.roles}

def managed_stores(db: Session, user: User) -> set[int]:
    if 'store_manager' not in roles(user):
        return set()
    return set(db.scalars(select(Store.id).where(Store.manager_id==user.id)).all())

def require_store(db: Session, store_id: int) -> Store:
    row = db.get(Store, store_id)
    if not row:
        raise HTTPException(422, 'Choose a store')
    return row

def receipt_status(row: Store, user: User) -> str:
    if roles(user).intersection(STOCK_REVIEW_ROLES) and row.manager_id != user.id:
        return 'pending'
    if 'store_manager' not in roles(user) or row.manager_id != user.id:
        raise HTTPException(403, 'You can enter stock only for your assigned stores')
    if row.review_status != 'accepted':
        raise HTTPException(409, 'Accept the store handover before entering stock')
    return 'pending_approval'

def event(db: Session, action: str, actor: User | None = None, request: StoreRequest | None = None, lot: StoreLot | None = None, store_row: Store | None = None, notes: str | None = None):
    db.add(StoreEvent(action=action, actor_id=actor.id if actor else None, request_id=request.id if request else None, lot_id=lot.id if lot else None, store_id=store_row.id if store_row else (lot.store_id if lot else request.store_id if request else None), notes=notes))

def store_data(db: Session, row: Store):
    manager=db.get(User,row.manager_id) if row.manager_id else None
    return {'id':row.id,'name':row.name,'location':row.location,'description':row.description,'manager_id':row.manager_id,
            'manager_name':manager.full_name if manager else None,'review_status':row.review_status,'revision':row.revision,
            'accepted_at':row.accepted_at,'created_at':row.created_at}

def item_data(item: StoreItem):
    return {'id': item.id, 'name': item.name, 'category': item.category, 'kind': item.kind, 'unit': item.unit, 'description': item.description}

def lot_data(db: Session, lot: StoreLot):
    item = db.get(StoreItem, lot.item_id)
    store_row = db.get(Store, lot.store_id)
    rejection_reason = None
    if lot.status == 'rejected':
        rejection_reason = db.scalar(select(StoreEvent.notes).where(
            StoreEvent.lot_id == lot.id,
            StoreEvent.action.in_(['stock_entry_rejected', 'rejected_delivery']),
        ).order_by(StoreEvent.id.desc()).limit(1))
    return {'id': lot.id, 'item': item_data(item), 'store_id': lot.store_id, 'store_name': store_row.name,
            'quantity': lot.quantity, 'available': lot.available, 'status': lot.status, 'purchase_reference': lot.purchase_reference,
            'supplier': lot.supplier, 'received_by_id': lot.received_by_id, 'received_by': db.get(User, lot.received_by_id).full_name,
            'accepted_by': db.get(User, lot.accepted_by_id).full_name if lot.accepted_by_id else None,
            'created_at': lot.created_at, 'accepted_at': lot.accepted_at, 'rejection_reason': rejection_reason}

def request_data(db: Session, request: StoreRequest, public: bool = False):
    store_row = db.get(Store, request.store_id)
    issuer = db.get(User, request.issued_by_id) if request.issued_by_id else None
    lines = db.scalars(select(StoreRequestLine).where(StoreRequestLine.request_id == request.id)).all()
    data = {'reference': request.reference, 'requester_name': request.requester_name, 'department': request.department,
            'purpose': request.purpose, 'kind': request.kind, 'requester_position':request.requester_position,'status': request.status,
            'store_id': request.store_id, 'store_name': store_row.name if store_row else None,
            'chair_name': request.chair_name, 'created_at': request.created_at, 'issued_at': request.issued_at,
            'issued_by': issuer.full_name if issuer else None,
            'chair_id': request.chair_id,
            'assigned_manager_id': request.assigned_manager_id,
            'has_dean_marks': request.dean_marks_id is not None,
            'assigned_manager_name': db.get(User,request.assigned_manager_id).full_name if request.assigned_manager_id else None,
            'due_at': request.due_at, 'notes': request.notes,
            'authorized_by': db.get(User,request.dean_id).full_name if request.dean_id else db.get(User,request.assigned_by_id).full_name if request.assigned_by_id else None,
            'lines': [{**item_data(db.get(StoreItem, line.item_id)), 'quantity': line.quantity, 'returned': line.returned} for line in lines]}
    if not public:
        data.update({'id': request.id, 'requester_contact': request.requester_contact,
                     'has_signed_document': bool(request.signed_document),
                     'events': [{'action': row.action, 'actor': db.get(User, row.actor_id).full_name if row.actor_id else 'Requester',
                                 'notes': row.notes, 'created_at': row.created_at} for row in db.scalars(
                                     select(StoreEvent).where(StoreEvent.request_id == request.id).order_by(StoreEvent.id)).all()]})
    return data

class ItemIn(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    category: str = Field(min_length=2, max_length=80)
    kind: Literal['consumable', 'durable']
    unit: str = Field(default='each', min_length=1, max_length=40)
    description: str | None = None

class StoreIn(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    location: str = Field(min_length=2, max_length=150)
    description: str | None = None

class AssignIn(BaseModel):
    manager_id: int

class ReviewIn(BaseModel):
    accepted: bool
    checked_lot_ids: list[int] = Field(default_factory=list)
    notes: str | None = None

class MaterialIn(ItemIn):
    quantity: int = Field(gt=0)
    purchase_reference: str = Field(min_length=2, max_length=120)
    supplier: str | None = None

class LotIn(BaseModel):
    item_id: int
    store_id: int
    quantity: int = Field(gt=0)
    purchase_reference: str = Field(min_length=2, max_length=120)
    supplier: str | None = None

class LineIn(BaseModel):
    item_id: int
    quantity: int = Field(gt=0)

class OptionalSignatureIn(BaseModel):
    signature_base64: str | None = Field(default=None, max_length=MARK_BASE64_LIMIT)


class RequestIn(OptionalSignatureIn):
    requester_name: str = Field(min_length=2, max_length=150)
    requester_contact: str = Field(min_length=3, max_length=160)
    department: str = Field(min_length=2, max_length=150)
    purpose: str = Field(min_length=3)
    kind: Literal['consumable', 'durable']
    requester_position: Literal['staff', 'chair', 'dean'] = 'staff'
    chair_id: int | None = None
    store_id: int
    lines: list[LineIn] = Field(min_length=1)

class DecisionIn(OptionalSignatureIn):
    approve: bool
    notes: str | None = None
    use_saved_signature: bool = False

class DocumentIn(BaseModel):
    filename: str
    content_base64: str = Field(max_length=4 * ((DOCUMENT_LIMIT + 2) // 3))


class IssueIn(OptionalSignatureIn):
    borrower_verified: bool = False
    due_at: datetime | None = None
    notes: str | None = None
    signed_document: DocumentIn | None = None
    use_saved_signature: bool = False

class ReturnIn(BaseModel):
    item_id: int
    quantity: int = Field(gt=0)
    notes: str | None = None

class DeanMarksIn(BaseModel):
    signature_base64: str | None = Field(default=None, max_length=MARK_BASE64_LIMIT)
    seal_base64: str | None = Field(default=None, max_length=MARK_BASE64_LIMIT)


class PersonalSignatureIn(BaseModel):
    signature_base64: str = Field(max_length=MARK_BASE64_LIMIT)


def current_personal_signature(db: Session, user: User, signer: PersonalSigner) -> bytes | None:
    saved = db.scalar(select(StorePersonalSignature.image).where(
        StorePersonalSignature.user_id == user.id, StorePersonalSignature.signer == signer,
    ).order_by(StorePersonalSignature.id.desc()).limit(1))
    if saved is not None:
        return saved
    owner = StoreRequest.chair_id if signer == 'chair' else StoreRequest.issued_by_id
    return db.scalar(select(StoreRequestSignature.image).join(StoreRequest).where(
        StoreRequestSignature.signer == signer, owner == user.id,
    ).order_by(StoreRequest.updated_at.desc(), StoreRequest.id.desc()).limit(1))


def signature_for_action(db: Session, request: StoreRequest, user: User, signer: PersonalSigner,
                         payload: DecisionIn | IssueIn) -> bytes | None:
    if payload.signature_base64 is not None:
        return request_signature(payload.signature_base64, request.kind)
    if not payload.use_saved_signature:
        return None
    if request.kind != 'consumable':
        raise HTTPException(422, 'Signatures are for consumable requests')
    saved = current_personal_signature(db, user, signer)
    if saved is None:
        raise HTTPException(422, 'Save a signature first or continue without a signature')
    return saved


def record_actor_signature(db: Session, request: StoreRequest, user: User, signer: PersonalSigner,
                           image: bytes, *, save_for_reuse: bool):
    db.add(StoreRequestSignature(request_id=request.id, signer=signer, image=image))
    if save_for_reuse:
        db.add(StorePersonalSignature(user_id=user.id, signer=signer, image=image))


@store.get('/personal-signatures/{signer}')
def personal_signature_status(signer: PersonalSigner, response: Response, db: Session = Depends(get_db),
                              user: User = Depends(current_user)):
    if signer not in roles(user):
        raise HTTPException(403, 'This signature role is not assigned to your account')
    response.headers['Cache-Control'] = 'private, no-store'
    image = current_personal_signature(db, user, signer)
    return {'image': mark_data_url(image) if image else None}


@store.post('/personal-signatures/{signer}', status_code=201)
def save_personal_signature(signer: PersonalSigner, payload: PersonalSignatureIn,
                            db: Session = Depends(get_db), user: User = Depends(current_user)):
    if signer not in roles(user):
        raise HTTPException(403, 'This signature role is not assigned to your account')
    image = decode_mark(payload.signature_base64, 'Signature')
    saved = StorePersonalSignature(user_id=user.id, signer=signer, image=image)
    db.add(saved)
    db.flush()
    db.add(AuditLog(actor_id=user.id, action='uploaded', entity='store_personal_signature', entity_id=saved.id))
    db.commit()
    return {'image': mark_data_url(image)}


@store.get('/dean/authorization-marks')
def dean_marks_status(db: Session = Depends(get_db), user: User = Depends(require_roles('dean'))):
    marks_id = current_dean_marks_id(db, user.id)
    marks = db.get(DeanAuthorizationMarks, marks_id) if marks_id else None
    return {'configured': marks is not None, **({'images': dean_mark_images(marks)} if marks else {})}


@store.post('/dean/authorization-marks', status_code=201)
def save_dean_marks(payload: DeanMarksIn, db: Session = Depends(get_db),
                    user: User = Depends(require_roles('dean'))):
    if payload.signature_base64 is None and payload.seal_base64 is None:
        raise HTTPException(422, 'Choose a new signature or seal')
    signature = decode_mark(payload.signature_base64, 'Signature') if payload.signature_base64 is not None else None
    seal = decode_mark(payload.seal_base64, 'Seal') if payload.seal_base64 is not None else None
    if signature is None or seal is None:
        marks_id = current_dean_marks_id(db, user.id)
        current = db.get(DeanAuthorizationMarks, marks_id) if marks_id else None
        if not current:
            raise HTTPException(422, 'Upload both the signature and seal the first time')
        signature = signature if signature is not None else current.signature
        seal = seal if seal is not None else current.seal
    marks = DeanAuthorizationMarks(dean_id=user.id, signature=signature, seal=seal)
    db.add(marks)
    db.flush()
    db.add(AuditLog(actor_id=user.id, action='uploaded', entity='dean_authorization_marks', entity_id=marks.id))
    db.commit()
    return {'configured': True, 'images': dean_mark_images(marks)}

@store.get('/stores')
def list_stores(db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not roles(user).intersection(STORE_ROLES | {'store_manager'}): raise HTTPException(403,'Store access required')
    query=select(Store).order_by(Store.name)
    if 'store_manager' in roles(user) and not roles(user).intersection(STORE_ROLES):
        query=query.where(Store.manager_id==user.id)
    return [store_data(db,row) for row in db.scalars(query)]

@store.get('/managers')
def store_managers(db:Session=Depends(get_db),user:User=Depends(require_roles(*STOCK_REVIEW_ROLES))):
    return [{'id':row.id,'full_name':row.full_name,'email':row.email} for row in db.scalars(select(User).where(User.is_active==True).order_by(User.full_name)).all() if 'store_manager' in roles(row)]

@store.post('/stores', status_code=201)
def create_store(payload: StoreIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*STOCK_REVIEW_ROLES))):
    name=payload.name.strip()
    if db.scalar(select(Store).where(func.lower(Store.name)==name.lower())): raise HTTPException(409,'Store name already exists')
    row=Store(name=name,location=payload.location.strip(),description=payload.description,created_by_id=user.id,review_status='unassigned',revision=1)
    db.add(row);db.flush();event(db,'store_created',user,store_row=row)
    db.add(AuditLog(actor_id=user.id,action='created',entity='store',entity_id=row.id))
    db.commit();db.refresh(row);return store_data(db,row)

@store.post('/stores/{store_id}/assign')
def assign_store(store_id:int,payload:AssignIn,db:Session=Depends(get_db),user:User=Depends(require_roles(*STOCK_REVIEW_ROLES))):
    row=require_store(db,store_id)
    manager=db.get(User,payload.manager_id)
    if not manager or not manager.is_active or 'store_manager' not in roles(manager): raise HTTPException(422,'Choose an active store man')
    if row.manager_id==manager.id and row.review_status=='pending': raise HTTPException(409,'Store assignment is already awaiting acceptance')
    if row.manager_id: row.revision+=1
    row.manager_id=manager.id;row.review_status='pending';row.accepted_by_id=None;row.accepted_at=None
    event(db,'store_assigned',user,store_row=row,notes=f'Assigned to {manager.full_name}; revision {row.revision}')
    for request in db.scalars(select(StoreRequest).where(StoreRequest.store_id==row.id,StoreRequest.kind=='consumable',StoreRequest.status=='ready')).all():
        request.assigned_manager_id=manager.id
        event(db,'request_reassigned_to_store_man',user,request=request,notes=f'{row.name} · {manager.full_name}')
    db.commit();return store_data(db,row)

@store.post('/stores/{store_id}/review')
def review_store(store_id:int,payload:ReviewIn,db:Session=Depends(get_db),user:User=Depends(require_roles('store_manager'))):
    row=require_store(db,store_id)
    if row.manager_id!=user.id: raise HTTPException(403,'This store is not assigned to you')
    if row.review_status != 'pending': raise HTTPException(409,'No store handover is pending')
    lots=db.scalars(select(StoreLot).where(StoreLot.store_id==row.id,StoreLot.status.in_(['pending','accepted'])).order_by(StoreLot.id)).all()
    if payload.accepted and (len(payload.checked_lot_ids)!=len(lots) or set(payload.checked_lot_ids)!={lot.id for lot in lots}):
        raise HTTPException(422,'Check every recorded material before accepting the store')
    if not payload.accepted and not (payload.notes or '').strip(): raise HTTPException(422,'Describe the inventory discrepancy')
    row.review_status='accepted' if payload.accepted else 'rejected'
    if payload.accepted:
        row.accepted_by_id=user.id;row.accepted_at=datetime.now(timezone.utc)
        for lot in lots:
            if lot.status!='pending': continue
            lot.status='accepted';lot.available=lot.quantity;lot.accepted_by_id=user.id;lot.accepted_at=row.accepted_at
            db.add(StoreMovement(store_id=row.id,item_id=lot.item_id,lot_id=lot.id,actor_id=user.id,action='receipt',quantity=lot.quantity))
            event(db,'accepted_delivery',user,lot=lot)
    event(db,'store_accepted' if payload.accepted else 'store_rejected',user,store_row=row,
          notes=payload.notes or f'Checked {len(lots)} material delivery records')
    db.commit();return store_data(db,row)

@store.get('/public/catalog')
def catalog(db: Session = Depends(get_db)):
    stores = db.scalars(select(Store).where(Store.review_status=='accepted').order_by(Store.name)).all()
    items=[]
    for row in stores:
        for lot in db.scalars(select(StoreLot).where(StoreLot.store_id==row.id,StoreLot.status=='accepted',StoreLot.available>0)).all():
            existing=next((item for item in items if item['store_id']==row.id and item['id']==lot.item_id),None)
            if existing: existing['available']+=lot.available
            else: items.append({**item_data(db.get(StoreItem,lot.item_id)),'store_id':row.id,'available':lot.available})
    chairs=[{'id':row.id,'name':row.full_name} for row in db.scalars(select(User).where(User.is_active==True).order_by(User.full_name)).all() if 'chair' in roles(row)]
    return {'stores':[{'id':row.id,'name':row.name,'location':row.location} for row in stores], 'items':items, 'chairs':chairs}

@store.post('/public/requests', status_code=201)
def create_request(payload: RequestIn, db: Session = Depends(get_db)):
    signature = request_signature(payload.signature_base64, payload.kind)
    row=require_store(db,payload.store_id)
    if row.review_status!='accepted' or not row.manager_id: raise HTTPException(409,'Store is not yet open for requests')
    if payload.kind=='consumable' and payload.requester_position=='staff':
        chair=db.get(User,payload.chair_id) if payload.chair_id else None
        if not chair or not chair.is_active or 'chair' not in roles(chair): raise HTTPException(422,'Choose the responsible chair')
    if len({line.item_id for line in payload.lines}) != len(payload.lines):
        raise HTTPException(422, 'List each material once')
    for line in payload.lines:
        item = db.get(StoreItem, line.item_id)
        if not item or item.kind != payload.kind:
            raise HTTPException(422, 'Choose materials of the selected type')
        available=db.scalar(select(func.coalesce(func.sum(StoreLot.available),0)).where(StoreLot.store_id==row.id,StoreLot.item_id==line.item_id,StoreLot.status=='accepted')) or 0
        if line.quantity>available: raise HTTPException(409,f'Only {available} {item.unit} of {item.name} available')
    stage='ready' if payload.kind=='durable' else {'staff':'chair_review','chair':'dean_review','dean':'coordinator_review'}[payload.requester_position]
    request = StoreRequest(reference='WS-' + secrets.token_hex(6).upper(), requester_name=payload.requester_name.strip(),
        requester_contact=payload.requester_contact.strip(), department=payload.department.strip(), purpose=payload.purpose.strip(),
        kind=payload.kind,requester_position=payload.requester_position,chair_id=payload.chair_id if stage=='chair_review' else None,
        status=stage,store_id=row.id,facility_id=None)
    db.add(request); db.flush()
    if signature:
        db.add(StoreRequestSignature(request_id=request.id, signer='requester', image=signature))
    for line in payload.lines:
        db.add(StoreRequestLine(request_id=request.id, item_id=line.item_id, quantity=line.quantity, returned=0))
    event(db, 'submitted', request=request)
    db.commit(); db.refresh(request)
    data = request_data(db, request, public=True)
    if signature:
        data['signatures'] = {'requester': mark_data_url(signature)}
    return data

@store.get('/public/requests/{reference}')
def track_request(reference: str, response: Response, db: Session = Depends(get_db)):
    request = db.scalar(select(StoreRequest).where(StoreRequest.reference == reference.strip().upper()))
    if not request:
        raise HTTPException(404, 'Request number not found')
    response.headers['Cache-Control'] = 'private, no-store'
    return {**request_data(db, request, public=True), **request_images(db, request)}


def dean_mark_images(marks: DeanAuthorizationMarks):
    return {'signature': mark_data_url(marks.signature), 'seal': mark_data_url(marks.seal)}


def request_images(db: Session, request: StoreRequest):
    if request.kind != 'consumable':
        return {}
    signatures = db.scalars(select(StoreRequestSignature).where(StoreRequestSignature.request_id == request.id))
    data = {'signatures': {row.signer: mark_data_url(row.image) for row in signatures}}
    if request.status in {'ready', 'issued'} and request.dean_marks_id:
        marks = db.get(DeanAuthorizationMarks, request.dean_marks_id)
        if marks and marks.dean_id == request.dean_id:
            data['dean_marks'] = dean_mark_images(marks)
    return data


def request_for_view(db: Session, request_id: int, user: User):
    request = db.get(StoreRequest, request_id)
    user_roles = roles(user)
    if request:
        if user_roles.intersection(STORE_ROLES) or ('chair' in user_roles and request.chair_id == user.id):
            return request
        if request.store_id in managed_stores(db, user) and (
            request.kind == 'durable' or request.status == 'issued'
            or (request.status == 'ready' and request.assigned_manager_id in {None, user.id})
        ):
            return request
    raise HTTPException(404, 'Request not found')


@store.get('/requests/{request_id}/images')
def view_request_images(request_id: int, response: Response, db: Session = Depends(get_db),
                        user: User = Depends(current_user)):
    request = request_for_view(db, request_id, user)
    response.headers['Cache-Control'] = 'private, no-store'
    if request.kind != 'consumable':
        return {}
    user_roles = roles(user)
    own_signers = set()
    if 'chair' in user_roles and request.chair_id == user.id:
        own_signers.add('chair')
    if 'store_manager' in user_roles and request.issued_by_id == user.id:
        own_signers.add('store_manager')
    signatures = db.scalars(select(StoreRequestSignature).where(
        StoreRequestSignature.request_id == request.id, StoreRequestSignature.signer.in_(own_signers),
    )) if own_signers else []
    data = {'signatures': {row.signer: mark_data_url(row.image) for row in signatures}}
    if 'dean' in user_roles:
        marks_id = None
        if request.status == 'dean_review' and request.chair_id != user.id:
            marks_id = current_dean_marks_id(db, user.id)
        elif request.dean_id == user.id and request.status in {'ready', 'issued'}:
            marks_id = request.dean_marks_id
        marks = db.get(DeanAuthorizationMarks, marks_id) if marks_id else None
        if marks and marks.dean_id == user.id:
            data['dean_marks'] = dean_mark_images(marks)
    return data


@store.get('/requests/{request_id}/form-images')
def view_request_form_images(request_id: int, response: Response, db: Session = Depends(get_db),
                             user: User = Depends(current_user)):
    request = request_for_view(db, request_id, user)
    response.headers['Cache-Control'] = 'private, no-store'
    return request_images(db, request)

@store.get('/items')
def items(db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not roles(user).intersection(STORE_ROLES | {'store_manager'}): raise HTTPException(403,'Store access required')
    return [item_data(i) for i in db.scalars(select(StoreItem).order_by(StoreItem.name))]

@store.post('/items', status_code=201)
def add_item(payload: ItemIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*STOCK_REVIEW_ROLES))):
    item = StoreItem(**payload.model_dump()); db.add(item); db.commit(); db.refresh(item)
    return item_data(item)

@store.post('/stores/{store_id}/materials', status_code=201)
def record_material(store_id:int,payload:MaterialIn,db:Session=Depends(get_db),user:User=Depends(require_roles(*STOCK_REVIEW_ROLES, 'store_manager'))):
    row=require_store(db,store_id)
    status=receipt_status(row,user)
    name=payload.name.strip()
    existing=db.scalars(select(StoreLot).join(StoreItem,StoreLot.item_id==StoreItem.id).where(
        StoreLot.store_id==store_id,func.lower(StoreItem.name)==name.lower(),StoreLot.status!='rejected')).first()
    if existing: raise HTTPException(409,'This material is already recorded in the store; add a delivery to increase its quantity')
    item=StoreItem(name=name,category=payload.category.strip(),kind=payload.kind,unit=payload.unit.strip(),description=payload.description)
    db.add(item);db.flush()
    lot=StoreLot(item_id=item.id,store_id=store_id,facility_id=None,quantity=payload.quantity,available=0,
                 status=status,purchase_reference=payload.purchase_reference.strip(),supplier=payload.supplier,received_by_id=user.id)
    db.add(lot);db.flush()
    event(db,'material_recorded',user,lot=lot,notes=f'{payload.quantity} {item.unit} · {payload.purchase_reference}')
    db.add(AuditLog(actor_id=user.id,action='created',entity='store_material',entity_id=lot.id))
    db.commit();return lot_data(db,lot)

@store.get('/lots')
def lots(db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not roles(user).intersection(STORE_ROLES | {'store_manager'}):
        raise HTTPException(403, 'Store access required')
    allowed = managed_stores(db, user)
    query = select(StoreLot).order_by(StoreLot.id.desc())
    if not roles(user).intersection(STORE_ROLES):
        query = query.where(StoreLot.store_id.in_(allowed))
    return [lot_data(db, lot) for lot in db.scalars(query)]

@store.post('/lots', status_code=201)
def add_lot(payload: LotIn, db: Session = Depends(get_db), user: User = Depends(require_roles(*STOCK_REVIEW_ROLES, 'store_manager'))):
    row=require_store(db,payload.store_id)
    status=receipt_status(row,user)
    item = db.get(StoreItem, payload.item_id)
    if not item:
        raise HTTPException(422, 'Unknown material')
    local_item_ids = set(db.scalars(select(StoreLot.item_id).join(StoreItem).where(
        StoreLot.store_id == row.id, StoreLot.status != 'rejected',
        func.lower(StoreItem.name) == item.name.lower(),
    )))
    if local_item_ids and item.id not in local_item_ids:
        raise HTTPException(409, 'Choose the material already recorded in this store under that name')
    lot = StoreLot(**payload.model_dump(), facility_id=None,available=0, status=status, received_by_id=user.id)
    db.add(lot); db.flush(); event(db, 'received_from_purchase', user, lot=lot, notes=payload.purchase_reference)
    db.commit(); db.refresh(lot)
    return lot_data(db, lot)

@store.post('/lots/{lot_id}/approval')
def review_manager_receipt(lot_id: int, decision: DecisionIn, db: Session = Depends(get_db),
                           user: User = Depends(require_roles(*STOCK_REVIEW_ROLES))):
    lot = db.get(StoreLot, lot_id)
    if not lot:
        raise HTTPException(404, 'Stock entry not found')
    if lot.received_by_id == user.id:
        raise HTTPException(403, 'Another reviewer must decide your entry')
    if decision.approve and require_store(db, lot.store_id).review_status != 'accepted':
        raise HTTPException(409, 'Complete the store handover before approving stock')
    notes = (decision.notes or '').strip()
    if not decision.approve and not notes:
        raise HTTPException(422, 'Enter a reason for rejecting this entry')
    changes = {'status': 'accepted' if decision.approve else 'rejected'}
    if decision.approve:
        changes.update(available=lot.quantity, accepted_by_id=user.id, accepted_at=datetime.now(timezone.utc))
    result = db.execute(update(StoreLot).where(StoreLot.id == lot_id, StoreLot.status == 'pending_approval').values(**changes))
    if result.rowcount != 1:
        raise HTTPException(409, 'This entry is no longer awaiting approval')
    if decision.approve:
        db.add(StoreMovement(store_id=lot.store_id, item_id=lot.item_id, lot_id=lot.id,
                             actor_id=user.id, action='receipt', quantity=lot.quantity))
    event(db, 'stock_entry_approved' if decision.approve else 'stock_entry_rejected', user, lot=lot, notes=notes or None)
    db.commit()
    db.refresh(lot)
    return lot_data(db, lot)

@store.post('/lots/{lot_id}/accept')
def accept_lot(lot_id: int, db: Session = Depends(get_db), user: User = Depends(require_roles('store_manager'))):
    lot = db.get(StoreLot, lot_id)
    if not lot or lot.store_id not in managed_stores(db, user):
        raise HTTPException(404, 'Delivery not found in your stores')
    if require_store(db,lot.store_id).review_status!='accepted': raise HTTPException(409,'Accept the store handover first')
    if lot.status != 'pending':
        raise HTTPException(409, 'Delivery already reviewed')
    lot.status='accepted'; lot.available=lot.quantity; lot.accepted_by_id=user.id; lot.accepted_at=datetime.now(timezone.utc)
    db.add(StoreMovement(store_id=lot.store_id,item_id=lot.item_id,lot_id=lot.id,actor_id=user.id,action='receipt',quantity=lot.quantity))
    event(db, 'accepted_delivery', user, lot=lot); db.commit(); db.refresh(lot)
    return lot_data(db, lot)

@store.post('/lots/{lot_id}/reject')
def reject_lot(lot_id: int, decision: DecisionIn, db: Session = Depends(get_db), user: User = Depends(require_roles('store_manager'))):
    lot = db.get(StoreLot, lot_id)
    if not lot or lot.store_id not in managed_stores(db, user):
        raise HTTPException(404, 'Delivery not found in your stores')
    if lot.status != 'pending':
        raise HTTPException(409, 'Delivery already reviewed')
    lot.status='rejected'; event(db, 'rejected_delivery', user, lot=lot, notes=decision.notes)
    db.commit(); return lot_data(db, lot)

def store_request_query(db: Session, user: User, bucket: Literal['all', 'new', 'previous']):
    user_roles = roles(user)
    if not user_roles.intersection(REQUEST_ROLES):
        raise HTTPException(403, 'Store access required')
    query = select(StoreRequest)
    managed = StoreRequest.store_id.in_(managed_stores(db, user))
    chair_assignment = and_(StoreRequest.chair_id.is_not(None), StoreRequest.chair_id == user.id)
    manager_assignment = or_(StoreRequest.kind == 'durable', StoreRequest.assigned_manager_id == user.id,
                             StoreRequest.assigned_manager_id.is_(None))
    ready_for_manager = and_(managed, StoreRequest.status == 'ready', manager_assignment)
    visible = []
    needs_action = []
    if 'chair' in user_roles:
        visible.append(chair_assignment)
        needs_action.append(and_(chair_assignment, StoreRequest.status == 'chair_review'))
    if 'store_manager' in user_roles:
        visible.append(and_(managed, or_(StoreRequest.kind == 'durable', StoreRequest.status == 'issued',
                                        ready_for_manager)))
        needs_action.append(ready_for_manager)
    if 'dean' in user_roles:
        needs_action.append(StoreRequest.status == 'dean_review')
    if STOCK_REVIEW_ROLES.intersection(user_roles):
        needs_action.append(StoreRequest.status == 'coordinator_review')
    if not user_roles.intersection(STORE_ROLES):
        query = query.where(or_(*visible))
    if bucket != 'all':
        # CASE keeps unassigned rows in history even when a queue predicate contains NULL.
        action_needed = case((or_(*needs_action), 1), else_=0)
        query = query.where(action_needed == (1 if bucket == 'new' else 0))
    return query


@store.get('/requests')
def requests(skip: int = 0, limit: int = Query(25, ge=1, le=100), store_id:int|None=None,
             db: Session = Depends(get_db), user: User = Depends(current_user),
             bucket: Literal['all', 'new', 'previous'] = 'all'):
    query = store_request_query(db, user, bucket)
    if store_id:
        query = query.where(StoreRequest.store_id == store_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    if bucket == 'all' and roles(user) == {'chair'}:
        query=query.order_by(case((StoreRequest.status=='chair_review',0),else_=1),StoreRequest.id.desc())
    else: query=query.order_by(StoreRequest.id.desc())
    rows = db.scalars(query.offset(skip).limit(limit)).all()
    return {'data': [request_data(db, row) for row in rows], 'meta': {'total': total, 'skip': skip, 'limit': limit}}


def store_live_summary(db: Session, user: User):
    queue = store_request_query(db, user, 'new').subquery()
    new_requests = dict(db.execute(
        select(queue.c.store_id, func.count()).group_by(queue.c.store_id),
    ).all())
    user_roles = roles(user)
    stock_approvals = {}
    if user_roles.intersection(STOCK_REVIEW_ROLES):
        stock_approvals = dict(db.execute(select(StoreLot.store_id, func.count()).where(
            StoreLot.status == 'pending_approval', StoreLot.received_by_id != user.id,
        ).group_by(StoreLot.store_id)).all())
    events = select(func.max(StoreEvent.id))
    if not user_roles.intersection(STORE_ROLES):
        own_chair_requests = select(StoreRequest.id).where(StoreRequest.chair_id == user.id)
        scopes = [StoreEvent.store_id.in_(managed_stores(db, user))]
        if 'chair' in user_roles:
            scopes.append(StoreEvent.request_id.in_(own_chair_requests))
        events = events.where(or_(*scopes))
    return {'revision': db.scalar(events) or 0, 'new_requests': new_requests, 'stock_approvals': stock_approvals}


@store.get('/live-summary')
def live_summary(response: Response, db: Session = Depends(get_db), user: User = Depends(current_user)):
    response.headers['Cache-Control'] = 'private, no-store'
    return store_live_summary(db, user)


@store.websocket('/live')
async def live_store(websocket: WebSocket):
    await serve_live_updates(websocket, store_live_summary)


@store.get('/loans/overdue')
def overdue_loans(db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not roles(user).intersection(STORE_ROLES | {'store_manager'}):
        raise HTTPException(403, 'Store access required')
    query = select(StoreRequest).where(StoreRequest.status == 'borrowed', StoreRequest.due_at < datetime.now(timezone.utc))
    if not roles(user).intersection(STORE_ROLES):
        query = query.where(StoreRequest.store_id.in_(managed_stores(db, user)))
    return [{'reference': row.reference, 'requester_name': row.requester_name,
             'requester_contact': row.requester_contact, 'due_at': row.due_at,
             'store_name': db.get(Store, row.store_id).name} for row in db.scalars(query.order_by(StoreRequest.due_at)).all()]

@store.get('/loans')
def loans(status: Literal['active', 'overdue', 'returned', 'all'] = 'active', skip: int = 0,
          limit: int = 25, store_id: int | None = None,
          db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not roles(user).intersection(STORE_ROLES | {'store_manager'}):
        raise HTTPException(403, 'Store access required')
    if skip < 0 or limit < 1 or limit > 100: raise HTTPException(422, 'Invalid loan page')
    allowed = managed_stores(db, user)
    if store_id:
        require_store(db, store_id)
        if not roles(user).intersection(STORE_ROLES) and store_id not in allowed:
            raise HTTPException(403, 'Not your store')
    query = select(StoreRequest).where(StoreRequest.kind == 'durable', StoreRequest.status.in_(['borrowed', 'returned']))
    if store_id: query = query.where(StoreRequest.store_id == store_id)
    elif not roles(user).intersection(STORE_ROLES): query = query.where(StoreRequest.store_id.in_(allowed))
    now = datetime.now(timezone.utc)
    if status == 'active': query = query.where(StoreRequest.status == 'borrowed')
    elif status == 'overdue': query = query.where(StoreRequest.status == 'borrowed', StoreRequest.due_at < now)
    elif status == 'returned': query = query.where(StoreRequest.status == 'returned')
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(StoreRequest.id.desc()).offset(skip).limit(limit)).all()
    return {'data': [request_data(db, row) for row in rows], 'meta': {'total': total, 'skip': skip, 'limit': limit}}

@store.get('/stores/{store_id}/history')
def store_history(store_id:int,db:Session=Depends(get_db),user:User=Depends(current_user)):
    require_store(db,store_id)
    if not roles(user).intersection(STORE_ROLES) and store_id not in managed_stores(db,user): raise HTTPException(403,'Not your store')
    rows=db.scalars(select(StoreEvent).where(StoreEvent.store_id==store_id).order_by(StoreEvent.id.desc()).limit(100)).all()
    return [{'action':row.action,'notes':row.notes,'actor':db.get(User,row.actor_id).full_name if row.actor_id else 'Requester','created_at':row.created_at} for row in rows]

def report_dates(period: Literal['week', 'month', 'year'], today: date) -> tuple[date, date]:
    if period == 'week':
        return today - timedelta(days=today.weekday()), today
    if period == 'month':
        return today.replace(day=1), today
    return today.replace(month=1, day=1), today


@store.get('/report')
def report(store_id:int|None=None,start:date|None=None,end:date|None=None,movement_skip:int=0,movement_limit:int=25,
           db:Session=Depends(get_db),user:User=Depends(current_user),
           item_id:int|None=None,period:Literal['week','month','year']|None=None):
    if not roles(user).intersection(STORE_ROLES|{'store_manager'}): raise HTTPException(403,'Store access required')
    if period and (start or end):
        raise HTTPException(422, 'Choose a period or custom dates')
    if period:
        start, end = report_dates(period, datetime.now(REPORT_TIMEZONE).date())
    if start and end and start>end: raise HTTPException(422,'Start date must precede end date')
    if movement_skip<0 or movement_limit<1 or movement_limit>100: raise HTTPException(422,'Invalid movement page')
    allowed=managed_stores(db,user)
    if store_id:
        require_store(db,store_id)
        if not roles(user).intersection(STORE_ROLES) and store_id not in allowed: raise HTTPException(403,'Not your store')
        store_ids={store_id}
    elif roles(user).intersection(STORE_ROLES):
        store_ids=set(db.scalars(select(Store.id)).all())
    else: store_ids=allowed
    scoped_lots = StoreLot.store_id.in_(store_ids)
    materials = db.scalars(select(StoreItem).where(StoreItem.id.in_(
        select(StoreLot.item_id).where(scoped_lots),
    )).order_by(StoreItem.name, StoreItem.id)).all()
    stock = select(StoreLot.store_id, StoreLot.item_id, func.sum(StoreLot.available)).where(
        scoped_lots, StoreLot.status == 'accepted',
    )
    movements = select(StoreMovement).where(StoreMovement.store_id.in_(store_ids))
    request_query = select(StoreRequest).where(StoreRequest.store_id.in_(store_ids))
    if item_id is not None:
        stock = stock.where(StoreLot.item_id == item_id)
        movements = movements.where(StoreMovement.item_id == item_id)
        request_query = request_query.where(StoreRequest.id.in_(
            select(StoreRequestLine.request_id).where(StoreRequestLine.item_id == item_id),
        ))
    if start:
        movements = movements.where(StoreMovement.created_at >= datetime.combine(start, time.min, REPORT_TIMEZONE).astimezone(timezone.utc))
    if end:
        movements = movements.where(StoreMovement.created_at <= datetime.combine(end, time.max, REPORT_TIMEZONE).astimezone(timezone.utc))
    requests = db.scalars(request_query).all()
    period_requests = [row for row in requests if
        (not start or local_report_date(row.created_at) >= start) and (not end or local_report_date(row.created_at) <= end)]
    source = movements.subquery()
    movement_totals = db.execute(select(
        source.c.store_id, source.c.item_id, source.c.action, func.sum(source.c.quantity),
    ).group_by(source.c.store_id, source.c.item_id, source.c.action)).all()
    movement_count = db.scalar(select(func.count()).select_from(source)) or 0
    page = db.scalars(movements.order_by(StoreMovement.id.desc()).offset(movement_skip).limit(movement_limit)).all()
    by_item={}
    def item_row(store_key: int, item_key: int):
        key = (store_key, item_key)
        if key not in by_item:
            item = db.get(StoreItem, item_key)
            by_item[key] = {'store_id':store_key,'store_name':db.get(Store,store_key).name,'item_id':item_key,
                'name':item.name,'kind':item.kind,'unit':item.unit,'available':0,'received':0,'issued':0,'returned':0}
        return by_item[key]
    for store_key, item_key, available in db.execute(stock.group_by(StoreLot.store_id, StoreLot.item_id)):
        item_row(store_key, item_key)['available'] = available
    for store_key, item_key, action, quantity in movement_totals:
        item_row(store_key, item_key)[{'receipt':'received','issue':'issued','return':'returned'}[action]] = quantity
    now=datetime.now(timezone.utc)
    overdue=[r for r in requests if r.status=='borrowed' and r.due_at and r.due_at.replace(tzinfo=timezone.utc) < now]
    stages={}
    for row in period_requests: stages[row.status]=stages.get(row.status,0)+1
    borrowed = select(StoreRequestLine).where(StoreRequestLine.request_id.in_([row.id for row in requests if row.status=='borrowed']))
    if item_id is not None:
        borrowed = borrowed.where(StoreRequestLine.item_id == item_id)
    rows = sorted(by_item.values(),key=lambda row:(row['store_name'],row['name'],row['item_id']))
    return {'summary':{'stores':len(store_ids),'on_hand':sum(row['available'] for row in rows),
        'received':sum(row['received'] for row in rows),
        'consumed':sum(row['issued'] for row in rows if row['kind']=='consumable'),
        'lent':sum(row['issued'] for row in rows if row['kind']=='durable'),
        'returned':sum(row['returned'] for row in rows),
        'outstanding_loans':sum(line.quantity-line.returned for line in db.scalars(borrowed)),
        'overdue':len(overdue),'requests':len(period_requests)},
        'stages':stages,'items':rows,'materials':[item_data(item) for item in materials],
        'period':{'start':start,'end':end},
        'movements_meta':{'total':movement_count,'skip':movement_skip,'limit':movement_limit},
        'movements':[{'id':m.id,'store_name':db.get(Store,m.store_id).name,'item_name':db.get(StoreItem,m.item_id).name,'action':m.action,'quantity':m.quantity,
                      'unit':db.get(StoreItem,m.item_id).unit,
                      'actor':db.get(User,m.actor_id).full_name,'reference':db.get(StoreRequest,m.request_id).reference if m.request_id else db.get(StoreLot,m.lot_id).purchase_reference,
                      'borrower':db.get(StoreRequest,m.request_id).requester_name if m.request_id and db.get(StoreRequest,m.request_id).kind=='durable' else None,
                      'created_at':m.created_at} for m in page]}


def local_report_date(stamp: datetime) -> date:
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(REPORT_TIMEZONE).date()

def transition(db: Session, request_id: int, expected: str, user: User) -> StoreRequest:
    request = db.get(StoreRequest, request_id)
    if not request:
        raise HTTPException(404, 'Request not found')
    if request.status != expected:
        raise HTTPException(409, f'Request is {request.status}; refresh the list')
    return request


def change_request_status(db: Session, request: StoreRequest, next_status: str, *, require_empty_attachment: bool = False):
    query = update(StoreRequest).where(
        StoreRequest.id == request.id, StoreRequest.status == request.status,
    )
    if require_empty_attachment:
        query = query.where(StoreRequest.signed_document.is_(None))
    result = db.execute(query.values(status=next_status).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise HTTPException(409, 'Request status changed; refresh and try again')
    db.expire(request, ['status'])

@store.post('/requests/{request_id}/chair')
def chair_review(request_id: int, decision: DecisionIn, db: Session = Depends(get_db), user: User = Depends(require_roles('chair'))):
    request = transition(db, request_id, 'chair_review', user)
    if request.kind != 'consumable': raise HTTPException(409, 'Chair review applies to consumables')
    if request.chair_id != user.id: raise HTTPException(403,'This request belongs to another chair')
    if not decision.approve: raise HTTPException(422,'Chair can only confirm and send a request to the dean')
    signature = signature_for_action(db, request, user, 'chair', decision)
    change_request_status(db, request, 'dean_review')
    if signature:
        record_actor_signature(db, request, user, 'chair', signature, save_for_reuse=decision.signature_base64 is not None)
    request.chair_name = user.full_name; request.notes = decision.notes
    event(db, 'chair_confirmed', user, request, notes=decision.notes)
    db.commit(); return request_data(db, request)

def assign_approved_request(db:Session,request:StoreRequest,actor:User):
    store_row=require_store(db,request.store_id)
    manager=db.get(User,store_row.manager_id) if store_row.manager_id else None
    if store_row.review_status!='accepted' or not manager or not manager.is_active or 'store_manager' not in roles(manager):
        raise HTTPException(409,'The requested store needs an active, accepted store man before confirmation')
    for line in db.scalars(select(StoreRequestLine).where(StoreRequestLine.request_id==request.id)).all():
        available=db.scalar(select(func.coalesce(func.sum(StoreLot.available),0)).where(
            StoreLot.store_id==store_row.id,StoreLot.item_id==line.item_id,StoreLot.status=='accepted')) or 0
        if available<line.quantity: raise HTTPException(409,f'Insufficient accepted stock for {db.get(StoreItem,line.item_id).name}')
    request.assigned_manager_id=manager.id
    request.assigned_by_id=actor.id
    return store_row,manager

@store.post('/requests/{request_id}/dean')
def dean_review(request_id: int, decision: DecisionIn, db: Session = Depends(get_db), user: User = Depends(require_roles('dean'))):
    request = transition(db, request_id, 'dean_review', user)
    if request.kind != 'consumable': raise HTTPException(409, 'Dean review applies to consumables')
    if request.chair_id==user.id: raise HTTPException(403,'The chair who confirmed this request cannot approve it as dean')
    if not decision.approve and not (decision.notes or '').strip(): raise HTTPException(422,'Give a rejection reason')
    assignment=assign_approved_request(db,request,user) if decision.approve else None
    request.status = 'ready' if decision.approve else 'rejected'
    request.dean_id = user.id; request.notes = decision.notes
    if decision.approve:
        request.dean_marks_id = current_dean_marks_id(db, user.id)
    if assignment:
        store_row,manager=assignment
        event(db,'dean_confirmed_and_sent_to_store_man',user,request,
              notes=f'{store_row.name} · {manager.full_name}' + (f' · {decision.notes}' if decision.notes else ''))
    else: event(db,'dean_rejected',user,request,notes=decision.notes)
    db.commit(); return request_data(db, request)

@store.post('/requests/{request_id}/coordinator')
def coordinator_review(request_id:int,decision:DecisionIn,db:Session=Depends(get_db),user:User=Depends(require_roles(*STOCK_REVIEW_ROLES))):
    request=transition(db,request_id,'coordinator_review',user)
    if not decision.approve and not (decision.notes or '').strip(): raise HTTPException(422,'Give a rejection reason')
    assignment=assign_approved_request(db,request,user) if decision.approve else None
    request.status='ready' if decision.approve else 'rejected'
    request.notes=decision.notes
    if assignment:
        store_row,manager=assignment
        event(db,'coordinator_confirmed_and_sent_to_store_man',user,request,
              notes=f'{store_row.name} · {manager.full_name}' + (f' · {decision.notes}' if decision.notes else ''))
    else: event(db,'coordinator_rejected',user,request,notes=decision.notes)
    db.commit();return request_data(db,request)

@store.post('/requests/{request_id}/workshop')
def workshop_review(request_id: int, decision: DecisionIn, db: Session = Depends(get_db), user: User = Depends(require_roles('store_manager'))):
    request = transition(db, request_id, 'workshop_review', user)
    if request.store_id not in managed_stores(db, user): raise HTTPException(403, 'Not your store')
    request.status = 'ready' if decision.approve else 'rejected'; request.notes = decision.notes
    event(db, 'workshop_approved' if decision.approve else 'workshop_rejected', user, request, notes=decision.notes)
    db.commit(); return request_data(db, request)

@store.post('/requests/{request_id}/issue')
def issue(request_id: int, payload: IssueIn, db: Session = Depends(get_db), user: User = Depends(require_roles('store_manager'))):
    request = transition(db, request_id, 'ready', user)
    if request.store_id not in managed_stores(db, user): raise HTTPException(403, 'Not your store')
    if request.kind=='consumable' and request.assigned_manager_id and request.assigned_manager_id!=user.id:
        raise HTTPException(403,'This request was sent to another store man')
    if require_store(db,request.store_id).review_status!='accepted': raise HTTPException(409,'Accept the store handover first')
    if request.kind == 'durable' and (not payload.due_at or payload.due_at <= datetime.now(timezone.utc)):
        raise HTTPException(422, 'Enter a future return date')
    if request.kind == 'durable' and not payload.borrower_verified:
        raise HTTPException(422, 'Confirm the borrower name and contact at handover')
    signature = signature_for_action(db, request, user, 'store_manager', payload)
    document = None
    if payload.signed_document:
        if request.kind != 'consumable' or request.signed_document:
            raise HTTPException(409, 'This request cannot accept another signed form')
        document = decode_signed_document(payload.signed_document)
        lock_upload_writes(db)
    lines = db.scalars(select(StoreRequestLine).where(StoreRequestLine.request_id == request.id)).all()
    allocations = []
    for line in lines:
        remaining = line.quantity
        lots = db.scalars(select(StoreLot).where(StoreLot.store_id == request.store_id,
            StoreLot.item_id == line.item_id, StoreLot.status == 'accepted', StoreLot.available > 0).order_by(StoreLot.id)).all()
        if sum(lot.available for lot in lots) < remaining:
            raise HTTPException(409, f'Insufficient accepted stock for {db.get(StoreItem, line.item_id).name}')
        for lot in lots:
            used = min(remaining, lot.available)
            if used: allocations.append((line.id, lot.id, used)); remaining -= used
            if not remaining: break
    change_request_status(db, request, 'issued' if request.kind == 'consumable' else 'borrowed',
                          require_empty_attachment=document is not None)
    for line_id, lot_id, quantity in allocations:
        updated = db.execute(update(StoreLot).where(StoreLot.id == lot_id, StoreLot.available >= quantity)
            .values(available=StoreLot.available - quantity).execution_options(synchronize_session=False))
        if updated.rowcount != 1:
            db.rollback(); raise HTTPException(409, 'Stock changed; refresh and try again')
        db.add(StoreAllocation(line_id=line_id, lot_id=lot_id, quantity=quantity, returned=0))
        lot=db.get(StoreLot,lot_id)
        db.add(StoreMovement(store_id=request.store_id,item_id=lot.item_id,lot_id=lot_id,request_id=request.id,actor_id=user.id,action='issue',quantity=quantity))
        event(db, 'issued_stock', user, request, lot, notes=f'{quantity} units')
    request.issued_by_id = user.id; request.issued_at = datetime.now(timezone.utc); request.due_at = payload.due_at
    if signature:
        record_actor_signature(db, request, user, 'store_manager', signature, save_for_reuse=payload.signature_base64 is not None)
    event(db, 'issued' if request.kind == 'consumable' else 'borrowed', user, request,
          notes=payload.notes if request.kind == 'consumable' else
          f'Borrower {request.requester_name} ({request.requester_contact}); due {payload.due_at.isoformat()}' +
          (f'; {payload.notes}' if payload.notes else ''))
    path = None
    try:
        if document:
            path = write_signed_document(request, *document)
            request.signed_document = path.name
            event(db, 'signed_paper_uploaded', user, request)
        db.commit()
    except Exception:
        db.rollback()
        if path:
            with suppress(OSError):
                path.unlink(missing_ok=True)
        raise
    return request_data(db, request)

@store.post('/requests/{request_id}/return')
def return_item(request_id: int, payload: ReturnIn, db: Session = Depends(get_db), user: User = Depends(require_roles('store_manager'))):
    request = transition(db, request_id, 'borrowed', user)
    if request.store_id not in managed_stores(db, user): raise HTTPException(403, 'Not your store')
    line = db.scalar(select(StoreRequestLine).where(StoreRequestLine.request_id == request.id, StoreRequestLine.item_id == payload.item_id))
    if not line or payload.quantity > line.quantity - line.returned:
        raise HTTPException(422, 'Return quantity exceeds outstanding quantity')
    remaining = payload.quantity
    allocations = db.scalars(select(StoreAllocation).where(StoreAllocation.line_id == line.id).order_by(StoreAllocation.id)).all()
    for allocation in allocations:
        quantity = min(remaining, allocation.quantity - allocation.returned)
        if not quantity: continue
        lot = db.get(StoreLot, allocation.lot_id)
        if not lot: raise HTTPException(409, 'Original delivery lot missing')
        allocation.returned += quantity; lot.available += quantity; remaining -= quantity
        db.add(StoreMovement(store_id=request.store_id,item_id=lot.item_id,lot_id=lot.id,request_id=request.id,actor_id=user.id,action='return',quantity=quantity))
        event(db, 'returned_stock', user, request, lot, notes=f'{quantity} units. {payload.notes or ""}')
        if not remaining: break
    if remaining: raise HTTPException(409, 'Issue allocation is incomplete')
    line.returned += payload.quantity
    lines = db.scalars(select(StoreRequestLine).where(StoreRequestLine.request_id == request.id)).all()
    if all(row.returned == row.quantity for row in lines):
        request.status = 'returned'; event(db, 'return_complete', user, request)
    db.commit(); return request_data(db, request)

def decode_signed_document(payload: DocumentIn) -> tuple[str, bytes]:
    suffix = Path(payload.filename).suffix.lower()
    if suffix not in {'.jpg', '.jpeg', '.png', '.pdf'}: raise HTTPException(422, 'Upload a JPG, PNG, or PDF')
    try: content = base64.b64decode(payload.content_base64, validate=True)
    except (ValueError, binascii.Error): raise HTTPException(422, 'Invalid file')
    if len(content) > DOCUMENT_LIMIT or not content: raise HTTPException(422, 'File must be 5 MB or smaller')
    valid = (suffix == '.pdf' and content.startswith(b'%PDF-')) or (suffix == '.png' and content.startswith(b'\x89PNG')) or (suffix in {'.jpg','.jpeg'} and content.startswith(b'\xff\xd8'))
    if not valid: raise HTTPException(422, 'File content does not match its type')
    return suffix, content


def write_signed_document(request: StoreRequest, suffix: str, content: bytes) -> Path:
    path = UPLOADS / f'{request.reference}-{secrets.token_hex(8)}{suffix}'
    try:
        UPLOADS.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    except OSError:
        with suppress(OSError):
            path.unlink(missing_ok=True)
        raise HTTPException(503, 'Could not save the signed form. No changes were made.')
    return path


@store.post('/requests/{request_id}/signed-document')
def signed_document(request_id: int, payload: DocumentIn, db: Session = Depends(get_db), user: User = Depends(require_roles('store_manager'))):
    lock_upload_writes(db)
    request = db.get(StoreRequest, request_id)
    if not request or request.store_id not in managed_stores(db, user): raise HTTPException(404, 'Request not found')
    if request.kind != 'consumable' or request.status != 'ready' or request.signed_document:
        raise HTTPException(409, 'Attach the signed form once, before issuing materials')
    if request.assigned_manager_id not in {None, user.id}:
        raise HTTPException(403, 'This request was sent to another store manager')
    path = write_signed_document(request, *decode_signed_document(payload))
    try:
        result = db.execute(update(StoreRequest).where(
            StoreRequest.id == request_id, StoreRequest.status == 'ready', StoreRequest.signed_document.is_(None),
            or_(StoreRequest.assigned_manager_id.is_(None), StoreRequest.assigned_manager_id == user.id),
        ).values(signed_document=path.name).execution_options(synchronize_session=False))
        if result.rowcount != 1:
            raise HTTPException(409, 'The request changed. Refresh to see the saved form.')
        event(db, 'signed_paper_uploaded', user, request)
        db.commit()
    except Exception:
        db.rollback()
        with suppress(OSError):
            path.unlink(missing_ok=True)
        raise
    return {'uploaded': True}

@store.get('/requests/{request_id}/signed-document')
def get_signed_document(request_id: int, db: Session = Depends(get_db), user: User = Depends(current_user)):
    request = request_for_view(db, request_id, user)
    if not request.signed_document: raise HTTPException(404, 'Document not found')
    path = UPLOADS / Path(request.signed_document).name
    if not path.is_file(): raise HTTPException(404, 'Document not found')
    return FileResponse(path, headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})
