import asyncio
from collections.abc import Callable
from time import time

from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from .config import settings
from .database import SessionLocal
from .security import decode_token, session_generation
from ..models import User


def authorized_live_snapshot(user_id: int, generation: str | None, snapshot: Callable[[Session, User], dict]):
    with SessionLocal() as db:
        user = db.get(User, user_id)
        if not user or not user.is_active or user.must_change_password or generation != session_generation(db):
            raise HTTPException(403, 'Live updates require an active session')
        return snapshot(db, user)


async def serve_live_updates(websocket: WebSocket, snapshot: Callable[[Session, User], dict]):
    origin = websocket.headers.get('origin')
    scheme = 'https' if websocket.url.scheme == 'wss' else 'http'
    same_origin = f'{scheme}://{websocket.url.netloc}'
    if origin and origin != same_origin and origin not in settings().origins:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    try:
        token = await asyncio.wait_for(websocket.receive_text(), timeout=5)
        payload = decode_token(token)
        user_id = int(payload['sub'])
        expires_at = float(payload['exp'])
        last = None
        last_sent = 0.0
        while time() < expires_at:
            update = await run_in_threadpool(authorized_live_snapshot, user_id, payload.get('generation'), snapshot)
            now = asyncio.get_running_loop().time()
            if update != last or now - last_sent >= 25:
                await websocket.send_json(update)
                last, last_sent = update, now
            try:
                message = await asyncio.wait_for(websocket.receive(), timeout=3)
            except asyncio.TimeoutError:
                continue
            if message['type'] == 'websocket.disconnect':
                return
            break
        await websocket.close(code=1008)
    except (HTTPException, KeyError, TypeError, ValueError, asyncio.TimeoutError):
        await websocket.close(code=1008)
    except WebSocketDisconnect:
        pass
