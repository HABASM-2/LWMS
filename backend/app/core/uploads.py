from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

UPLOAD_ROOT = Path(__file__).resolve().parents[2] / 'uploads'


def lock_upload_writes(db: Session) -> None:
    if db.get_bind().dialect.name == 'postgresql':
        if not db.scalar(text('SELECT pg_try_advisory_xact_lock(810026)')):
            raise HTTPException(409, 'Another upload or database reset is in progress. Try again shortly.')
    elif db.get_bind().dialect.name == 'sqlite':
        # Acquire SQLite's writer reservation before changing files.
        db.execute(text('UPDATE database_reset_state SET id = id WHERE 1 = 0'))
