from datetime import datetime, timedelta, timezone
import jwt
from fastapi import HTTPException, status
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.orm import Session
from .config import settings
from ..models import DatabaseResetState
password_hash = PasswordHash.recommended()
def hash_password(value: str) -> str: return password_hash.hash(value)
def verify_password(value: str, hashed: str) -> bool: return password_hash.verify(value, hashed)
def session_generation(db: Session) -> str | None:
    return db.scalar(select(DatabaseResetState.generation).where(DatabaseResetState.id == 1))


def create_token(subject: str, roles: list[str], generation: str | None = None) -> str:
    payload = {"sub": subject, "roles": roles, "generation": generation,
               "exp": datetime.now(timezone.utc)+timedelta(minutes=settings().jwt_expire_minutes)}
    return jwt.encode(payload, settings().jwt_secret, algorithm="HS256")
def decode_token(token: str) -> dict:
    try: return jwt.decode(token, settings().jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError: raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired access token")
