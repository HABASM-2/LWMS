import logging
import os
import re
import secrets
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

import jwt
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.sql.ddl import sort_tables

from .core.config import settings
from .core.database import Base, get_db
from .core.security import decode_token, session_generation, verify_password
from .core.uploads import UPLOAD_ROOT, lock_upload_writes
from .dependencies import require_roles
from .models import DatabaseResetState, Role, User, user_roles

reset = APIRouter(prefix='/api/v1/settings/database-reset', tags=['dean settings'])
log = logging.getLogger(__name__)
PROTECTED_TABLES = {'roles', 'users', 'user_roles', 'database_reset_state'}
dean_user = require_roles('dean')


class ResetPassword(BaseModel):
    password: str = Field(min_length=1, max_length=1024)


class ResetConfirmation(BaseModel):
    confirmation_token: str = Field(max_length=2048)
    phrase: Literal['RESET LWMS']
    acknowledge_data_loss: Literal[True]


def safe_upload_directory(path: Path) -> None:
    if path.is_symlink() or path.is_junction() or (path.exists() and not path.is_dir()):
        raise HTTPException(409, 'The upload directory is not a regular application directory.')
    if path.resolve() != path.parent.resolve() / path.name:
        raise HTTPException(409, 'The upload directory is outside its expected location.')


def require_reset_dean(user: User):
    if user.must_change_password:
        raise HTTPException(403, 'Change your initial password before resetting LWMS.')


@reset.get('')
def reset_preview(response: Response, db: Session = Depends(get_db), user: User = Depends(dean_user)):
    require_reset_dean(user)
    response.headers['Cache-Control'] = 'private, no-store'
    safe_upload_directory(UPLOAD_ROOT)
    return {
        'retained_account': user.email,
        'other_accounts': db.scalar(select(func.count(User.id)).where(User.id != user.id)),
        'records': sum(db.scalar(select(func.count()).select_from(table)) or 0
                       for table in Base.metadata.tables.values() if table.name not in PROTECTED_TABLES),
        'uploaded_files': sum(len(files) for _, _, files in os.walk(UPLOAD_ROOT, followlinks=False)),
    }


@reset.post('/verify')
def verify_reset(payload: ResetPassword, response: Response, db: Session = Depends(get_db),
                 user: User = Depends(dean_user)):
    require_reset_dean(user)
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(401, 'Your current password is incorrect.')
    response.headers['Cache-Control'] = 'private, no-store'
    return {'confirmation_token': jwt.encode({
        'purpose': 'database-reset', 'dean_id': user.id, 'generation': session_generation(db),
        'exp': datetime.now(timezone.utc) + timedelta(minutes=5),
    }, settings().jwt_secret, algorithm='HS256')}


def purge_upload_archive(path: Path) -> bool:
    try:
        safe_upload_directory(path)
        if path.exists():
            shutil.rmtree(path)
        return True
    except (OSError, HTTPException):
        log.exception('Could not purge reset upload archive')
        return False


@reset.post('')
def execute_reset(payload: ResetConfirmation, db: Session = Depends(get_db), user: User = Depends(dean_user)):
    require_reset_dean(user)
    authorization = decode_token(payload.confirmation_token)
    owner_id = user.id
    if authorization.get('purpose') != 'database-reset' or authorization.get('dean_id') != owner_id:
        raise HTTPException(403, 'Verify your password for this reset first.')
    db.rollback()
    try:
        lock_upload_writes(db)
        if db.get_bind().dialect.name == 'postgresql':
            names = ', '.join(table.name for table in Base.metadata.tables.values())
            db.execute(text(f'LOCK TABLE {names} IN EXCLUSIVE MODE NOWAIT'))
    except OperationalError as error:
        db.rollback()
        raise HTTPException(409, 'LWMS is busy. Try the reset again after current changes finish.') from error
    acting_user = db.get(User, owner_id)
    if not acting_user or not acting_user.is_active or acting_user.must_change_password or not any(
        role.name == 'dean' for role in acting_user.roles
    ):
        raise HTTPException(403, 'Only the active Dean can reset LWMS.')
    previous_generation = session_generation(db)
    if authorization.get('generation') != previous_generation:
        raise HTTPException(409, 'The database changed. Start the confirmation again.')
    dean_role_id = next(role.id for role in acting_user.roles if role.name == 'dean')
    previous_state = db.get(DatabaseResetState, 1)
    pending_archives = set(previous_state.pending_upload_archives or []) if previous_state else set()
    generation = secrets.token_hex(16)
    archive = UPLOAD_ROOT.with_name(f'{UPLOAD_ROOT.name}.reset-{generation}')
    safe_upload_directory(UPLOAD_ROOT)
    safe_upload_directory(archive)
    if archive.exists():
        raise HTTPException(409, 'Could not reserve a location for the upload cleanup.')
    moved = False
    try:
        if UPLOAD_ROOT.exists():
            UPLOAD_ROOT.rename(archive)
            moved = True
            pending_archives.add(generation)
        db.execute(update(User).values(assigned_facility_id=None, assigned_facility_ids=[], pending_facility_ids=[]))
        # User-to-facility pointers were cleared above, so the other FK can determine deletion order.
        ordered = sort_tables(Base.metadata.tables.values(), skip_fn=lambda fk:
                              fk.parent.table.name == 'users' and fk.column.table.name == 'facilities')
        for table in reversed(ordered):
            if table.name not in PROTECTED_TABLES:
                db.execute(delete(table))
        db.execute(delete(user_roles))
        db.execute(delete(User).where(User.id != owner_id))
        db.execute(insert(user_roles).values(user_id=owner_id, role_id=dean_role_id))
        if previous_state:
            previous_state.generation = generation
            previous_state.pending_upload_archives = sorted(pending_archives)
        else:
            db.add(DatabaseResetState(id=1, generation=generation, pending_upload_archives=sorted(pending_archives)))
        db.commit()
    except Exception as error:
        try:
            if moved:
                archive.rename(UPLOAD_ROOT)
        finally:
            db.rollback()
        if isinstance(error, OSError):
            raise HTTPException(409, 'An uploaded file is busy. Close it and try the reset again.') from error
        raise

    remaining = [key for key in pending_archives if not re.fullmatch(r'[a-f0-9]{32}', key)
                 or not purge_upload_archive(UPLOAD_ROOT.with_name(f'{UPLOAD_ROOT.name}.reset-{key}'))]
    try:
        db.execute(update(DatabaseResetState).where(DatabaseResetState.generation == generation)
                   .values(pending_upload_archives=remaining))
        db.commit()
    except OperationalError:
        db.rollback()
        log.exception('Could not update the reset cleanup status')
    return {'reset': True, 'uploads_cleared': not remaining}
