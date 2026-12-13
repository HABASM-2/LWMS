import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi import HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session

from app.core.database import Base
from app.core.security import create_token, hash_password, session_generation
from app.database_reset import ResetConfirmation, ResetPassword, execute_reset, reset_preview, verify_reset
from app.dependencies import current_user
from app.models import DeanAuthorizationMarks, Facility, Role, Store, User
from app.router import change_password, login
from app.schemas import Login, PasswordChange


class DatabaseResetTests(unittest.TestCase):
    def test_signed_in_user_can_change_their_own_password(self):
        engine = create_engine('sqlite://')
        Base.metadata.create_all(engine)
        try:
            with Session(engine) as db:
                user = User(email='staff@example.com', full_name='Test Staff', password_hash=hash_password('original-password'),
                            must_change_password=True, roles=[Role(name='lecturer')])
                db.add(user)
                db.commit()
                for current, new in [('incorrect', 'replacement-password'), ('original-password', 'original-password')]:
                    with self.assertRaises(HTTPException):
                        change_password(PasswordChange(current_password=current, new_password=new), user, db)
                change_password(PasswordChange(current_password='original-password', new_password='replacement-password'), user, db)
                self.assertFalse(user.must_change_password)
                with self.assertRaises(HTTPException):
                    login(Login(email=user.email, password='original-password'), db)
                self.assertTrue(login(Login(email=user.email, password='replacement-password'), db).access_token)
        finally:
            engine.dispose()

    def test_reset_keeps_only_current_dean_and_invalidates_old_sessions(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            uploads = root / 'uploads'
            (uploads / 'store').mkdir(parents=True)
            (uploads / 'store' / 'sample.pdf').write_bytes(b'temporary test attachment')
            engine = create_engine(f'sqlite:///{(root / "test.db").as_posix()}')

            @event.listens_for(engine, 'connect')
            def enforce_foreign_keys(connection, _):
                connection.execute('PRAGMA foreign_keys=ON')

            Base.metadata.create_all(engine)
            try:
                with Session(engine) as db, patch('app.database_reset.UPLOAD_ROOT', uploads):
                    dean_role = Role(name='dean')
                    coordinator_role = Role(name='coordinator')
                    dean = User(email='dean@example.com', full_name='Test Dean', password_hash=hash_password('test-password'),
                                must_change_password=False, roles=[dean_role, coordinator_role])
                    other = User(email='other@example.com', full_name='Test Officer', password_hash='unused', roles=[coordinator_role])
                    db.add_all([dean, other])
                    db.flush()
                    facility = Facility(name='Test workshop', kind='workshop', location='Test building', capacity=8, manager_id=other.id)
                    db.add(facility)
                    db.flush()
                    dean.assigned_facility_id = facility.id
                    dean.assigned_facility_ids = [facility.id]
                    dean.pending_facility_ids = [facility.id]
                    db.add_all([
                        Store(name='Test store', location='Test building', created_by_id=other.id),
                        DeanAuthorizationMarks(dean_id=dean.id, signature=b'temporary', seal=b'temporary'),
                    ])
                    db.commit()
                    old_other_id = other.id
                    old_dean_id = dean.id
                    old_token = create_token(str(old_other_id), ['coordinator'])
                    preview = reset_preview(Response(), db, dean)
                    self.assertEqual(preview['other_accounts'], 1)
                    self.assertEqual(preview['uploaded_files'], 1)
                    with self.assertRaises(HTTPException):
                        verify_reset(ResetPassword(password='incorrect'), Response(), db, dean)
                    proof = verify_reset(ResetPassword(password='test-password'), Response(), db, dean)
                    payload = ResetConfirmation(**proof, phrase='RESET LWMS', acknowledge_data_loss=True)
                    result = execute_reset(payload, db, dean)
                    self.assertTrue(result['uploads_cleared'])
                    self.assertFalse(uploads.exists())
                    self.assertEqual(list(root.glob('uploads.reset-*')), [])

                    accounts = db.scalars(select(User)).all()
                    self.assertEqual([user.id for user in accounts], [old_dean_id])
                    kept = accounts[0]
                    self.assertIsNone(kept.assigned_facility_id)
                    self.assertEqual(kept.pending_facility_ids, [])
                    self.assertEqual([role.name for role in kept.roles], ['dean'])
                    for table in Base.metadata.tables.values():
                        if table.name not in {'roles', 'users', 'user_roles', 'database_reset_state'}:
                            self.assertEqual(db.scalar(select(func.count()).select_from(table)), 0, table.name)
                    self.assertIsNotNone(session_generation(db))
                    with self.assertRaises(HTTPException):
                        execute_reset(payload, db, kept)
                    db.rollback()
                    db.add(User(id=old_other_id, email='new@example.com', full_name='New Officer', password_hash='unused'))
                    db.commit()
                    with self.assertRaises(HTTPException):
                        current_user(HTTPAuthorizationCredentials(scheme='Bearer', credentials=old_token), db)
                    token = login(Login(email='dean@example.com', password='test-password'), db)
                    self.assertEqual(current_user(HTTPAuthorizationCredentials(
                        scheme='Bearer', credentials=token.access_token), db).id, old_dean_id)
            finally:
                engine.dispose()
