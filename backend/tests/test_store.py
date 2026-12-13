import unittest
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from fastapi import HTTPException, Response
from pydantic import ValidationError

from app.core.database import Base
from app.models import (EquipmentUsageRequest, Facility, FacilityResource, MaintenanceRequest, Role, Status,
                        Store, StoreLot, StoreMovement, StoreRequest, User)
from app.router import (ChairAccessIn, create_resource, create_schedule, delete_schedule, ensure_user_role_scope,
                        maintenance_history, outsourced_maintenance_result, reject_maintenance, resolve_maintenance,
                        restore_resource, review_resource, set_chair_access, update_resource, update_schedule, update_user,
                        validate_user_facilities)
from app.schemas import (FacilityResourceIn, FacilityResourceUpdate, MaintenanceActionIn, MaintenanceResolutionIn,
                         ResourceActionIn, ResourceReviewIn, ScheduleCreate, ScheduleUpdate, UserUpdate)
from app.workspace_live import workspace_snapshot
from app.store import (AssignIn, DeanMarksIn, DecisionIn, DocumentIn, IssueIn, LineIn, LotIn, MaterialIn, PersonalSignatureIn, RequestIn,
                       ReturnIn, ReviewIn, StoreIn, accept_lot, add_lot,
                       assign_store, catalog, chair_review, coordinator_review, create_request,
                       create_store, dean_review, get_signed_document, issue, items, list_stores, loans, record_material, report, requests,
                       personal_signature_status, return_item, review_manager_receipt, review_store, save_dean_marks,
                       save_personal_signature, signed_document,
                       report_dates, store_live_summary, track_request, view_request_form_images, view_request_images)

SIGNATURE_PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jQ1sAAAAASUVORK5CYII='


class StoreFlowTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.users = {}
        for name in ('coordinator', 'store_controller', 'chair', 'dean', 'lab_admin', 'store_manager', 'lecturer', 'maintainer'):
            role = Role(name=name, permissions='[]')
            user = User(email=f'{name}@bdu.edu.et', full_name=name, password_hash='test', roles=[role],
                        must_change_password=False, is_active=True, assigned_facility_ids=[], pending_facility_ids=[])
            self.db.add(user); self.users[name] = user
        self.db.flush()
        self.store = create_store(StoreIn(name='Engineering Materials', location='Block A'), self.db, self.users['store_controller'])

    def tearDown(self):
        self.db.close(); self.engine.dispose()

    def material(self, kind):
        lot = record_material(self.store['id'], MaterialIn(name=f'{kind} test', category='test', kind=kind,
            unit='each', quantity=8, purchase_reference='PUR-001'), self.db, self.users['store_controller'])
        item = lot['item']
        assign_store(self.store['id'], AssignIn(manager_id=self.users['store_manager'].id), self.db, self.users['store_controller'])
        with self.assertRaises(HTTPException):
            accept_lot(lot['id'], self.db, self.users['store_manager'])
        with self.assertRaises(HTTPException):
            review_store(self.store['id'], ReviewIn(accepted=True), self.db, self.users['store_manager'])
        review_store(self.store['id'], ReviewIn(accepted=True, checked_lot_ids=[lot['id']]), self.db, self.users['store_manager'])
        return item, lot['id']

    def request(self, item, kind, position='staff'):
        return create_request(RequestIn(requester_name='Test Student', requester_contact='student@bdu.edu.et',
            department='Engineering', purpose='Class demonstration', kind=kind,
            requester_position=position, chair_id=self.users['chair'].id if position=='staff' else None,
            store_id=self.store['id'],
            lines=[LineIn(item_id=item['id'], quantity=3)]), self.db)

    def test_consumable_requires_chair_and_dean_before_issue(self):
        item, lot_id = self.material('consumable')
        request = self.request(item, 'consumable')
        row = self.db.query(StoreRequest).filter_by(reference=request['reference']).one()
        self.assertEqual(requests(skip=0,limit=25,db=self.db,user=self.users['store_manager'])['meta']['total'],0)
        chair_review(row.id, DecisionIn(approve=True), self.db, self.users['chair'])
        dean_review(row.id, DecisionIn(approve=True), self.db, self.users['dean'])
        self.assertEqual(row.assigned_manager_id,self.users['store_manager'].id)
        self.assertEqual(requests(skip=0,limit=25,db=self.db,user=self.users['store_manager'])['meta']['total'],1)
        with self.assertRaises(Exception):
            issue(row.id, IssueIn(), self.db, self.users['lab_admin'])
        issue(row.id, IssueIn(), self.db, self.users['store_manager'])
        self.assertEqual(self.db.get(StoreLot, lot_id).available, 5)
        self.assertEqual(row.status, 'issued')
        summary = report(store_id=self.store['id'], db=self.db, user=self.users['store_controller'])['summary']
        self.assertEqual((summary['received'], summary['consumed'], summary['on_hand']), (8, 3, 5))
        manager_report=report(db=self.db,user=self.users['store_manager'])
        self.assertEqual(manager_report['summary']['consumed'],3)
        self.assertEqual(manager_report['movements'][0]['reference'],row.reference)
        self.assertEqual(manager_report['movements'][0]['actor'],self.users['store_manager'].full_name)

    def test_durable_partial_return_restores_source_lot(self):
        item, lot_id = self.material('durable')
        request = self.request(item, 'durable')
        row = self.db.query(StoreRequest).filter_by(reference=request['reference']).one()
        with self.assertRaises(HTTPException):
            issue(row.id, IssueIn(due_at=datetime.now(timezone.utc)+timedelta(minutes=30)), self.db, self.users['store_manager'])
        issue(row.id, IssueIn(borrower_verified=True, due_at=datetime.now(timezone.utc)+timedelta(minutes=30)), self.db, self.users['store_manager'])
        self.assertEqual(self.db.get(StoreLot, lot_id).available, 5)
        active=loans(db=self.db,user=self.users['store_manager'])
        self.assertEqual(active['meta']['total'],1)
        self.assertEqual(active['data'][0]['requester_contact'],'student@bdu.edu.et')
        self.assertEqual(active['data'][0]['lines'][0]['quantity'],3)
        self.assertEqual(report(db=self.db,user=self.users['dean'])['movements'][0]['borrower'],'Test Student')
        return_item(row.id, ReturnIn(item_id=item['id'], quantity=2), self.db, self.users['store_manager'])
        self.assertEqual(self.db.get(StoreLot, lot_id).available, 7)
        self.assertEqual(row.status, 'borrowed')
        self.assertEqual(loans(db=self.db,user=self.users['store_manager'])['data'][0]['lines'][0]['returned'],2)
        return_item(row.id, ReturnIn(item_id=item['id'], quantity=1), self.db, self.users['store_manager'])
        self.assertEqual(self.db.get(StoreLot, lot_id).available, 8)
        self.assertEqual(row.status, 'returned')
        self.assertEqual(loans(db=self.db,user=self.users['store_manager'])['meta']['total'],0)
        self.assertEqual(loans(status='returned',db=self.db,user=self.users['store_manager'])['meta']['total'],1)

    def test_signed_form_only_for_confirmed_consumables_and_assigned_store_man(self):
        item,_=self.material('consumable')
        request=self.request(item,'consumable')
        row=self.db.query(StoreRequest).filter_by(reference=request['reference']).one()
        document=DocumentIn(filename='signed.jpg',content_base64='invalid')
        with self.assertRaises(HTTPException) as error:
            signed_document(row.id,document,self.db,self.users['store_manager'])
        self.assertEqual(error.exception.status_code,409)
        chair_review(row.id,DecisionIn(approve=True),self.db,self.users['chair'])
        dean_review(row.id,DecisionIn(approve=True),self.db,self.users['dean'])
        with self.assertRaises(HTTPException) as error:
            signed_document(row.id,document,self.db,self.users['lab_admin'])
        self.assertEqual(error.exception.status_code,404)
        with self.assertRaises(HTTPException) as error:
            signed_document(row.id,document,self.db,self.users['store_manager'])
        self.assertEqual(error.exception.status_code,422)

    def test_overdue_loan_only_visible_to_own_store_manager_and_dean(self):
        item,_=self.material('durable')
        request=self.request(item,'durable')
        row=self.db.query(StoreRequest).filter_by(reference=request['reference']).one()
        issue(row.id,IssueIn(borrower_verified=True,
            due_at=datetime.now(timezone.utc)+timedelta(minutes=1)),self.db,self.users['store_manager'])
        row.due_at=datetime.now(timezone.utc)-timedelta(minutes=1)
        self.db.commit()
        self.assertEqual(loans(status='overdue',db=self.db,user=self.users['store_manager'])['meta']['total'],1)
        self.assertEqual(loans(status='overdue',db=self.db,user=self.users['dean'])['meta']['total'],1)
        with self.assertRaises(HTTPException) as error:
            loans(status='overdue',db=self.db,user=self.users['chair'])
        self.assertEqual(error.exception.status_code,403)
        return_item(row.id,ReturnIn(item_id=item['id'],quantity=3),self.db,self.users['store_manager'])
        self.assertEqual(loans(status='overdue',db=self.db,user=self.users['store_manager'])['meta']['total'],0)

    def test_chair_and_dean_request_routes(self):
        item, _ = self.material('consumable')
        chair_request = self.request(item, 'consumable', 'chair')
        chair_row = self.db.query(StoreRequest).filter_by(reference=chair_request['reference']).one()
        self.assertEqual(chair_row.status, 'dean_review')
        dean_review(chair_row.id, DecisionIn(approve=True), self.db, self.users['dean'])
        self.assertEqual(chair_row.status, 'ready')
        dean_request = self.request(item, 'consumable', 'dean')
        dean_row = self.db.query(StoreRequest).filter_by(reference=dean_request['reference']).one()
        self.assertEqual(dean_row.status, 'coordinator_review')
        coordinator_review(dean_row.id, DecisionIn(approve=True), self.db, self.users['store_controller'])
        self.assertEqual(dean_row.status, 'ready')

    def test_only_selected_chair_can_review_staff_request(self):
        item, _ = self.material('consumable')
        request = self.request(item, 'consumable')
        row = self.db.query(StoreRequest).filter_by(reference=request['reference']).one()
        other = User(email='other.chair@bdu.edu.et', full_name='Other Chair', password_hash='test',
                     roles=[self.users['chair'].roles[0]], must_change_password=False,
                     is_active=True, assigned_facility_ids=[], pending_facility_ids=[])
        self.db.add(other)
        self.db.commit()
        self.assertEqual(requests(skip=0, limit=25, db=self.db, user=other)['meta']['total'], 0)
        with self.assertRaises(HTTPException) as error:
            chair_review(row.id, DecisionIn(approve=True), self.db, other)
        self.assertEqual(error.exception.status_code, 403)
        self.assertEqual(row.status, 'chair_review')

    def test_coordinator_can_grant_chair_to_existing_user_without_changing_primary_role(self):
        assistant=self.users['lab_admin']
        result=set_chair_access(assistant.id,ChairAccessIn(enabled=True),self.db,self.users['coordinator'])
        self.assertTrue(result['has_chair_access'])
        self.assertEqual({role.name for role in assistant.roles},{'lab_admin','chair'})
        result=set_chair_access(assistant.id,ChairAccessIn(enabled=False),self.db,self.users['coordinator'])
        self.assertFalse(result['has_chair_access'])
        self.assertEqual({role.name for role in assistant.roles},{'lab_admin'})
        dean=self.users['dean']
        set_chair_access(dean.id,ChairAccessIn(enabled=True),self.db,self.users['coordinator'])
        self.assertEqual({role.name for role in dean.roles},{'dean','chair'})

    def test_chair_role_only_confirms_assigned_requests(self):
        item,_=self.material('consumable')
        request=self.request(item,'consumable')
        row=self.db.query(StoreRequest).filter_by(reference=request['reference']).one()
        chair=self.users['chair']
        for operation in (lambda:list_stores(self.db,chair),lambda:items(self.db,chair),
                          lambda:report(db=self.db,user=chair)):
            with self.assertRaises(HTTPException) as error: operation()
            self.assertEqual(error.exception.status_code,403)
        with self.assertRaises(HTTPException) as error:
            chair_review(row.id,DecisionIn(approve=False,notes='No'),self.db,chair)
        self.assertEqual(error.exception.status_code,422)
        self.assertEqual(row.status,'chair_review')
        chair_review(row.id,DecisionIn(approve=True),self.db,chair)
        self.assertEqual(row.status,'dean_review')

    def test_same_person_cannot_confirm_as_chair_and_approve_as_dean(self):
        item,_=self.material('consumable')
        dean=self.users['dean']
        set_chair_access(dean.id,ChairAccessIn(enabled=True),self.db,self.users['coordinator'])
        request=create_request(RequestIn(requester_name='Staff Member',requester_contact='staff@bdu.edu.et',
            department='Engineering',purpose='Workshop practice',kind='consumable',chair_id=dean.id,
            store_id=self.store['id'],lines=[LineIn(item_id=item['id'],quantity=1)]),self.db)
        row=self.db.query(StoreRequest).filter_by(reference=request['reference']).one()
        chair_review(row.id,DecisionIn(approve=True),self.db,dean)
        with self.assertRaises(HTTPException) as error:
            dean_review(row.id,DecisionIn(approve=True),self.db,dean)
        self.assertEqual(error.exception.status_code,403)

    def test_dean_report_covers_all_stores_but_store_man_only_theirs(self):
        self.material('consumable')
        other=create_store(StoreIn(name='Second Materials Store',location='Block B'),self.db,self.users['store_controller'])
        lot=record_material(other['id'],MaterialIn(name='Copper wire',category='Electrical',kind='consumable',
            unit='roll',quantity=5,purchase_reference='PO-25'),self.db,self.users['store_controller'])
        manager=User(email='second.store@bdu.edu.et',full_name='Second Store Man',password_hash='test',
            roles=[self.users['store_manager'].roles[0]],must_change_password=False,is_active=True,
            assigned_facility_ids=[],pending_facility_ids=[])
        self.db.add(manager);self.db.flush()
        assign_store(other['id'],AssignIn(manager_id=manager.id),self.db,self.users['store_controller'])
        review_store(other['id'],ReviewIn(accepted=True,checked_lot_ids=[lot['id']]),self.db,manager)
        dean_report=report(db=self.db,user=self.users['dean'])
        first_report=report(db=self.db,user=self.users['store_manager'])
        self.assertEqual(dean_report['summary']['stores'],2)
        self.assertEqual(dean_report['summary']['on_hand'],13)
        self.assertEqual(report(db=self.db,user=self.users['dean'],movement_limit=1)['movements_meta']['total'],2)
        self.assertEqual(len(report(db=self.db,user=self.users['dean'],movement_skip=1,movement_limit=1)['movements']),1)
        self.assertEqual(first_report['summary']['stores'],1)
        self.assertEqual(first_report['summary']['on_hand'],8)
        with self.assertRaises(HTTPException) as error:
            report(store_id=other['id'],db=self.db,user=self.users['store_manager'])
        self.assertEqual(error.exception.status_code,403)

    def test_pending_approved_request_follows_store_man_reassignment(self):
        item,lot_id=self.material('consumable')
        request=self.request(item,'consumable')
        row=self.db.query(StoreRequest).filter_by(reference=request['reference']).one()
        chair_review(row.id,DecisionIn(approve=True),self.db,self.users['chair'])
        dean_review(row.id,DecisionIn(approve=True),self.db,self.users['dean'])
        replacement=User(email='replacement.store@bdu.edu.et',full_name='Replacement Store Man',password_hash='test',
            roles=[self.users['store_manager'].roles[0]],must_change_password=False,is_active=True,
            assigned_facility_ids=[],pending_facility_ids=[])
        self.db.add(replacement);self.db.flush()
        assign_store(self.store['id'],AssignIn(manager_id=replacement.id),self.db,self.users['store_controller'])
        self.assertEqual(row.assigned_manager_id,replacement.id)
        with self.assertRaises(HTTPException):
            issue(row.id,IssueIn(),self.db,self.users['store_manager'])
        review_store(self.store['id'],ReviewIn(accepted=True,checked_lot_ids=[lot_id]),self.db,replacement)
        issue(row.id,IssueIn(),self.db,replacement)
        self.assertEqual(self.db.get(StoreLot,lot_id).available,5)

    def test_store_manager_is_not_facility_assistant(self):
        with self.assertRaises(HTTPException):
            validate_user_facilities(self.db, {'store_manager'}, {1})

    def test_coordinator_records_material_before_handover(self):
        lot = record_material(self.store['id'], MaterialIn(name='Welding rods', category='Welding',
            kind='consumable', unit='box', quantity=12, purchase_reference='PO-22'),
            self.db, self.users['store_controller'])
        self.assertEqual(lot['status'], 'pending')
        self.assertEqual(catalog(self.db)['stores'], [])
        with self.assertRaises(HTTPException):
            create_request(RequestIn(requester_name='Staff Member', requester_contact='staff@bdu.edu.et',
                department='Engineering', purpose='Class practice', kind='consumable',
                chair_id=self.users['chair'].id, store_id=self.store['id'],
                lines=[LineIn(item_id=lot['item']['id'], quantity=2)]), self.db)
        assign_store(self.store['id'], AssignIn(manager_id=self.users['store_manager'].id), self.db, self.users['store_controller'])
        with self.assertRaises(HTTPException):
            review_store(self.store['id'], ReviewIn(accepted=True, checked_lot_ids=[]), self.db, self.users['store_manager'])
        review_store(self.store['id'], ReviewIn(accepted=True, checked_lot_ids=[lot['id']]), self.db, self.users['store_manager'])
        self.assertEqual(self.db.get(StoreLot, lot['id']).available, 12)
        self.assertEqual(catalog(self.db)['stores'][0]['id'], self.store['id'])

    def test_dean_marks_are_public_only_on_approved_consumables_and_preserved(self):
        png = SIGNATURE_PNG
        replacement = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNgYAAAAAMAASsJTYQAAAAASUVORK5CYII='
        dean = self.users['dean']
        with self.assertRaises(HTTPException) as missing_seal:
            save_dean_marks(DeanMarksIn(signature_base64=png), self.db, dean)
        self.assertEqual(missing_seal.exception.status_code, 422)
        with self.assertRaises(HTTPException) as invalid:
            save_dean_marks(DeanMarksIn(signature_base64=png, seal_base64='invalid'), self.db, dean)
        self.assertEqual(invalid.exception.status_code, 422)

        save_dean_marks(DeanMarksIn(signature_base64=png, seal_base64=png), self.db, dean)
        item, _ = self.material('consumable')
        request = self.request(item, 'consumable', 'chair')
        row = self.db.query(StoreRequest).filter_by(reference=request['reference']).one()
        self.assertNotIn('dean_marks', track_request(request['reference'], Response(), self.db))
        self.assertEqual(view_request_images(row.id, Response(), self.db, dean)['dean_marks']['seal'],
                         f'data:image/png;base64,{png}')
        dean_review(row.id, DecisionIn(approve=True), self.db, dean)
        used_version = row.dean_marks_id
        self.assertIsNotNone(used_version)

        replaced_signature = save_dean_marks(DeanMarksIn(signature_base64=replacement), self.db, dean)
        self.assertEqual(replaced_signature['images'],
                         {'signature': f'data:image/png;base64,{replacement}', 'seal': f'data:image/png;base64,{png}'})
        replaced_seal = save_dean_marks(DeanMarksIn(seal_base64=replacement), self.db, dean)
        self.assertEqual(replaced_seal['images'],
                         {'signature': f'data:image/png;base64,{replacement}', 'seal': f'data:image/png;base64,{replacement}'})
        response = Response()
        tracked = track_request(request['reference'], response, self.db)
        self.assertEqual(tracked['dean_marks']['signature'], f'data:image/png;base64,{png}')
        self.assertEqual(tracked['dean_marks']['seal'], f'data:image/png;base64,{png}')
        self.assertEqual(view_request_images(row.id, Response(), self.db, dean)['dean_marks'], tracked['dean_marks'])
        self.assertNotIn('dean_marks', view_request_images(row.id, Response(), self.db, self.users['store_manager']))
        self.assertEqual(view_request_form_images(row.id, Response(), self.db, self.users['store_manager'])['dean_marks'],
                         tracked['dean_marks'])
        with self.assertRaises(HTTPException):
            view_request_form_images(row.id, Response(), self.db, self.users['coordinator'])
        self.assertEqual(response.headers['cache-control'], 'private, no-store')
        self.assertEqual(row.dean_marks_id, used_version)

        rejected = self.request(item, 'consumable', 'chair')
        rejected_row = self.db.query(StoreRequest).filter_by(reference=rejected['reference']).one()
        dean_review(rejected_row.id, DecisionIn(approve=False, notes='Duplicate request'), self.db, dean)
        self.assertNotIn('dean_marks', track_request(rejected['reference'], Response(), self.db))

    def test_optional_signatures_follow_each_consumable_request_stage(self):
        item, _ = self.material('consumable')
        request = create_request(RequestIn(requester_name='Staff member', requester_contact='staff@bdu.edu.et',
            department='Engineering', purpose='Class demonstration', kind='consumable',
            chair_id=self.users['chair'].id, store_id=self.store['id'], signature_base64=SIGNATURE_PNG,
            lines=[LineIn(item_id=item['id'], quantity=1)]), self.db)
        image_url = f'data:image/png;base64,{SIGNATURE_PNG}'
        self.assertEqual(request['signatures'], {'requester': image_url})
        reference = request['reference']
        row = self.db.query(StoreRequest).filter_by(reference=reference).one()

        with self.assertRaises(HTTPException):
            chair_review(row.id, DecisionIn(approve=True, signature_base64='invalid'), self.db, self.users['chair'])
        self.assertEqual(row.status, 'chair_review')
        chair_review(row.id, DecisionIn(approve=True, signature_base64=SIGNATURE_PNG), self.db, self.users['chair'])
        dean_review(row.id, DecisionIn(approve=True), self.db, self.users['dean'])
        signatures = track_request(reference, Response(), self.db)['signatures']
        self.assertEqual(signatures, {'requester': image_url, 'chair': image_url})

        issue(row.id, IssueIn(signature_base64=SIGNATURE_PNG), self.db, self.users['store_manager'])
        tracked = track_request(reference, Response(), self.db)
        self.assertEqual(tracked['status'], 'issued')
        self.assertEqual(tracked['signatures'], {**signatures, 'store_manager': image_url})
        self.assertEqual(tracked['chair_name'], self.users['chair'].full_name)
        self.assertEqual(tracked['issued_by'], self.users['store_manager'].full_name)
        self.assertEqual(view_request_images(row.id, Response(), self.db, self.users['chair'])['signatures'],
                         {'chair': image_url})
        self.assertEqual(view_request_images(row.id, Response(), self.db, self.users['store_manager'])['signatures'],
                         {'store_manager': image_url})
        with self.assertRaises(HTTPException):
            view_request_images(row.id, Response(), self.db, self.users['lab_admin'])

    def test_signed_attachment_can_be_viewed_after_issue_and_cannot_be_replaced(self):
        item, _ = self.material('consumable')
        request = self.request(item, 'consumable')
        row = self.db.query(StoreRequest).filter_by(reference=request['reference']).one()
        chair, dean, manager = (self.users[role] for role in ('chair', 'dean', 'store_manager'))
        chair_review(row.id, DecisionIn(approve=True), self.db, chair)
        dean_review(row.id, DecisionIn(approve=True), self.db, dean)
        document = DocumentIn(filename='signed.png', content_base64=SIGNATURE_PNG)
        with TemporaryDirectory() as directory, patch('app.store.UPLOADS', Path(directory)):
            signed_document(row.id, document, self.db, manager)
            with self.assertRaises(HTTPException) as duplicate:
                signed_document(row.id, document, self.db, manager)
            self.assertEqual(duplicate.exception.status_code, 409)
            issue(row.id, IssueIn(), self.db, manager)
            with self.assertRaises(HTTPException) as locked:
                signed_document(row.id, document, self.db, manager)
            self.assertEqual(locked.exception.status_code, 409)
            for viewer in (chair, dean, manager):
                preview = get_signed_document(row.id, self.db, viewer)
                self.assertEqual(preview.media_type, 'image/png')
                self.assertTrue(Path(preview.path).is_file())
            with self.assertRaises(HTTPException):
                get_signed_document(row.id, self.db, self.users['lab_admin'])

    def test_staff_signatures_can_be_reused_and_replaced_without_changing_prior_forms(self):
        item, _ = self.material('consumable')
        chair, dean, manager = (self.users[role] for role in ('chair', 'dean', 'store_manager'))
        original_url = f'data:image/png;base64,{SIGNATURE_PNG}'
        replacement = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNgYAAAAAMAASsJTYQAAAAASUVORK5CYII='
        replacement_url = f'data:image/png;base64,{replacement}'

        first = self.request(item, 'consumable')
        row = self.db.query(StoreRequest).filter_by(reference=first['reference']).one()
        chair_review(row.id, DecisionIn(approve=True, signature_base64=SIGNATURE_PNG), self.db, chair)
        dean_review(row.id, DecisionIn(approve=True), self.db, dean)
        self.assertNotIn('store_manager', track_request(first['reference'], Response(), self.db)['signatures'])
        issue(row.id, IssueIn(signature_base64=SIGNATURE_PNG), self.db, manager)
        self.assertEqual(personal_signature_status('chair', Response(), self.db, chair)['image'], original_url)
        self.assertEqual(personal_signature_status('store_manager', Response(), self.db, manager)['image'], original_url)

        for signer, actor in (('chair', chair), ('store_manager', manager)):
            save_personal_signature(signer, PersonalSignatureIn(signature_base64=replacement), self.db, actor)
        with self.assertRaises(HTTPException):
            personal_signature_status('store_manager', Response(), self.db, chair)

        second = self.request(item, 'consumable')
        next_row = self.db.query(StoreRequest).filter_by(reference=second['reference']).one()
        chair_review(next_row.id, DecisionIn(approve=True, use_saved_signature=True), self.db, chair)
        dean_review(next_row.id, DecisionIn(approve=True), self.db, dean)
        issue(next_row.id, IssueIn(use_saved_signature=True), self.db, manager)
        self.assertEqual(track_request(first['reference'], Response(), self.db)['signatures'],
                         {'chair': original_url, 'store_manager': original_url})
        self.assertEqual(view_request_form_images(next_row.id, Response(), self.db, manager)['signatures'],
                         {'chair': replacement_url, 'store_manager': replacement_url})
        self.assertEqual(track_request(second['reference'], Response(), self.db)['signatures']['store_manager'],
                         replacement_url)

    def test_review_and_issue_saves_optional_attachment_in_same_operation(self):
        item, lot_id = self.material('consumable')
        request = self.request(item, 'consumable')
        row = self.db.query(StoreRequest).filter_by(reference=request['reference']).one()
        chair, dean, manager = (self.users[role] for role in ('chair', 'dean', 'store_manager'))
        chair_review(row.id, DecisionIn(approve=True), self.db, chair)
        dean_review(row.id, DecisionIn(approve=True), self.db, dean)
        invalid = DocumentIn(filename='signed.png', content_base64='invalid')
        with self.assertRaises(HTTPException):
            issue(row.id, IssueIn(signed_document=invalid), self.db, manager)
        self.assertEqual(row.status, 'ready')
        self.assertEqual(self.db.get(StoreLot, lot_id).available, 8)

        document = DocumentIn(filename='signed.png', content_base64=SIGNATURE_PNG)
        with TemporaryDirectory() as directory, patch('app.store.UPLOADS', Path(directory)):
            with patch('app.store.write_signed_document', side_effect=HTTPException(503, 'File unavailable')):
                with self.assertRaises(HTTPException):
                    issue(row.id, IssueIn(signed_document=document), self.db, manager)
            self.assertEqual(row.status, 'ready')
            self.assertEqual(self.db.get(StoreLot, lot_id).available, 8)

            issued = issue(row.id, IssueIn(signed_document=document), self.db, manager)
            self.assertEqual(issued['status'], 'issued')
            self.assertTrue(issued['has_signed_document'])
            self.assertEqual(self.db.get(StoreLot, lot_id).available, 5)
            self.assertTrue(Path(get_signed_document(row.id, self.db, manager).path).is_file())
            with self.assertRaises(HTTPException):
                issue(row.id, IssueIn(), self.db, manager)
            self.assertEqual(self.db.get(StoreLot, lot_id).available, 5)

    def test_request_tabs_partition_each_roles_queue_before_pagination(self):
        item, _ = self.material('consumable')
        first = self.request(item, 'consumable')
        second = self.request(item, 'consumable')
        chair = self.users['chair']
        dean = self.users['dean']
        manager = self.users['store_manager']
        coordinator = self.users['store_controller']

        def queue(user, bucket, skip=0):
            page = requests(skip=skip, limit=1, store_id=self.store['id'], db=self.db, user=user, bucket=bucket)
            return page['meta']['total'], [row['reference'] for row in page['data']]

        self.assertEqual(queue(chair, 'new'), (2, [second['reference']]))
        self.assertEqual(queue(chair, 'new', skip=1), (2, [first['reference']]))
        self.assertEqual(queue(chair, 'previous'), (0, []))
        row = self.db.query(StoreRequest).filter_by(reference=first['reference']).one()
        chair_review(row.id, DecisionIn(approve=True), self.db, chair)
        self.assertEqual(queue(chair, 'new'), (1, [second['reference']]))
        self.assertEqual(queue(chair, 'previous'), (1, [first['reference']]))
        self.assertEqual(queue(dean, 'new'), (1, [first['reference']]))
        dean_review(row.id, DecisionIn(approve=True), self.db, dean)
        self.assertEqual(queue(dean, 'new'), (0, []))
        self.assertEqual(queue(manager, 'new'), (1, [first['reference']]))
        issue(row.id, IssueIn(), self.db, manager)
        self.assertEqual(queue(manager, 'previous'), (1, [first['reference']]))
        self.assertEqual(queue(manager, 'new'), (0, []))

        coordinator_request = self.request(item, 'consumable', 'dean')
        row = self.db.query(StoreRequest).filter_by(reference=coordinator_request['reference']).one()
        self.assertEqual(queue(coordinator, 'new'), (1, [coordinator_request['reference']]))
        coordinator_review(row.id, DecisionIn(approve=True), self.db, coordinator)
        self.assertEqual(queue(coordinator, 'new'), (0, []))
        self.assertEqual(queue(coordinator, 'previous'), (3, [coordinator_request['reference']]))

    def test_dean_can_grant_and_revoke_materials_store_controller_access(self):
        dean = self.users['dean']
        workshop_controller = self.users['coordinator']
        ensure_user_role_scope(dean, {'store_controller'})
        with self.assertRaises(HTTPException):
            ensure_user_role_scope(workshop_controller, {'store_controller'})
        with self.assertRaises(HTTPException):
            list_stores(self.db, workshop_controller)
        update_user(workshop_controller.id, UserUpdate(role_names=['coordinator', 'store_controller']), self.db, dean)
        self.assertEqual(list_stores(self.db, workshop_controller)[0]['id'], self.store['id'])
        update_user(workshop_controller.id, UserUpdate(role_names=['coordinator']), self.db, dean)
        with self.assertRaises(HTTPException):
            list_stores(self.db, workshop_controller)

    def test_live_badges_follow_the_same_role_queues_as_new_requests(self):
        item, _ = self.material('consumable')
        chair, dean, manager = (self.users[role] for role in ('chair', 'dean', 'store_manager'))
        request = self.request(item, 'consumable')
        row = self.db.query(StoreRequest).filter_by(reference=request['reference']).one()
        store_id = self.store['id']
        initial = store_live_summary(self.db, chair)
        self.assertEqual(initial['new_requests'], {store_id: 1})
        self.assertEqual(store_live_summary(self.db, dean)['new_requests'], {})
        chair_review(row.id, DecisionIn(approve=True), self.db, chair)
        self.assertEqual(store_live_summary(self.db, chair)['new_requests'], {})
        self.assertEqual(store_live_summary(self.db, dean)['new_requests'], {store_id: 1})
        dean_review(row.id, DecisionIn(approve=True), self.db, dean)
        self.assertEqual(store_live_summary(self.db, manager)['new_requests'], {store_id: 1})
        issue(row.id, IssueIn(), self.db, manager)
        self.assertEqual(store_live_summary(self.db, manager)['new_requests'], {})
        self.assertGreater(store_live_summary(self.db, chair)['revision'], initial['revision'])

        add_lot(LotIn(item_id=item['id'], store_id=store_id, quantity=1, purchase_reference='LIVE-01'), self.db, manager)
        self.assertEqual(store_live_summary(self.db, manager)['stock_approvals'], {})
        self.assertEqual(store_live_summary(self.db, self.users['store_controller'])['stock_approvals'], {store_id: 1})

    def test_report_filters_material_and_dates_before_totals_and_pagination(self):
        item, lot_id = self.material('consumable')
        controller = self.users['store_controller']
        manager = self.users['store_manager']
        second = record_material(self.store['id'], MaterialIn(
            name='Drill bit', category='Tools', kind='durable', quantity=4, purchase_reference='REPORT-02',
        ), self.db, controller)
        accept_lot(second['id'], self.db, manager)
        request = self.request(item, 'consumable')
        row = self.db.query(StoreRequest).filter_by(reference=request['reference']).one()
        chair_review(row.id, DecisionIn(approve=True), self.db, self.users['chair'])
        dean_review(row.id, DecisionIn(approve=True), self.db, self.users['dean'])
        issue(row.id, IssueIn(), self.db, manager)
        target_day = date(2026, 12, 13)
        for movement in self.db.query(StoreMovement).all():
            # December 12 at 22:00 UTC is already December 13 in Addis Ababa.
            movement.created_at = datetime(2026, 12, 12, 22, tzinfo=timezone.utc) if movement.lot_id == lot_id else datetime(2026, 12, 13, 3, tzinfo=timezone.utc)
        self.db.commit()

        filtered = report(store_id=self.store['id'], item_id=item['id'], start=target_day, end=target_day,
                          movement_limit=1, db=self.db, user=manager)
        self.assertEqual({material['id'] for material in filtered['materials']}, {item['id'], second['item']['id']})
        self.assertEqual(filtered['summary']['on_hand'], 5)
        self.assertEqual(filtered['summary']['received'], 8)
        self.assertEqual(filtered['summary']['consumed'], 3)
        self.assertEqual(filtered['movements_meta']['total'], 2)
        self.assertEqual([movement['action'] for movement in filtered['movements']], ['issue'])
        next_page = report(item_id=item['id'], start=target_day, end=target_day, movement_skip=1,
                           movement_limit=1, db=self.db, user=manager)
        self.assertEqual([movement['action'] for movement in next_page['movements']], ['receipt'])
        past = report(item_id=item['id'], end=target_day-timedelta(days=1), db=self.db, user=manager)
        self.assertEqual(past['summary']['on_hand'], 5)
        self.assertEqual(past['movements_meta']['total'], 0)
        self.assertEqual(report_dates('week', target_day), (date(2026, 12, 7), target_day))
        self.assertEqual(report_dates('month', target_day), (date(2026, 12, 1), target_day))
        self.assertEqual(report_dates('year', target_day), (date(2026, 1, 1), target_day))

    def test_workshop_live_updates_only_include_the_signed_in_roles_work(self):
        coordinator = self.users['coordinator']
        assistant = self.users['lab_admin']
        manager = self.users['store_manager']
        facility = Facility(name='Equipment lab', kind='laboratory', capacity=20, location='Block D')
        self.db.add(facility)
        self.db.flush()
        assistant.assigned_facility_id = facility.id
        resource = FacilityResource(facility_id=facility.id, name='Motor', category='Electrical')
        self.db.add(resource)
        self.db.flush()
        baseline = workspace_snapshot(self.db, coordinator)
        self.assertIsNone(baseline['store'])
        self.assertEqual(workspace_snapshot(self.db, manager)['workshop'], {})
        self.assertEqual(workspace_snapshot(self.db, assistant)['workshop']['equipment']['pending'], 1)
        usage = EquipmentUsageRequest(facility_id=facility.id, resource_id=resource.id,
                                      requester_id=assistant.id, quantity=1, purpose='Class practice')
        maintenance = MaintenanceRequest(facility_id=facility.id, resource_id=resource.id,
                                         requester_id=assistant.id, title='Motor fault')
        self.db.add_all([usage, maintenance])
        self.db.flush()
        updated = workspace_snapshot(self.db, coordinator)['workshop']
        self.assertEqual(updated['equipment']['pending'], 1)
        self.assertEqual(updated['maintenance']['pending'], 1)
        self.assertNotEqual(updated['equipment']['revision'], baseline['workshop']['equipment']['revision'])
        self.assertEqual(workspace_snapshot(self.db, assistant)['workshop']['maintenance']['pending'], 0)
        maintenance.status = Status.completed
        self.db.flush()
        self.assertEqual(workspace_snapshot(self.db, assistant)['workshop']['maintenance']['pending'], 1)

    def test_closed_maintenance_retains_result_reason_and_history(self):
        maintainer = self.users['maintainer']
        coordinator = self.users['coordinator']
        assistant = self.users['lab_admin']
        fixed = MaintenanceRequest(title='Replace motor bearing', requester_id=assistant.id,
                                   technician_id=maintainer.id, status=Status.in_progress)
        unfixed = MaintenanceRequest(title='Repair controller', requester_id=assistant.id, status=Status.approved)
        rejected = MaintenanceRequest(title='Duplicate report', requester_id=assistant.id, status=Status.pending)
        self.db.add_all([fixed, unfixed, rejected])
        self.db.flush()

        with self.assertRaises(HTTPException):
            resolve_maintenance(fixed.id, MaintenanceResolutionIn(resolution='fixed', notes='  '), self.db, maintainer)
        self.assertEqual(fixed.status, Status.in_progress)
        resolve_maintenance(fixed.id, MaintenanceResolutionIn(resolution='fixed', notes=' Replaced the worn bearing '),
                            self.db, maintainer)
        outsourced_maintenance_result(unfixed.id, MaintenanceResolutionIn(
            resolution='not_fixed', notes='Replacement board unavailable'), self.db, coordinator)
        reject_maintenance(rejected.id, MaintenanceActionIn(notes='A report already exists for this fault'),
                           self.db, coordinator)

        for item, outcome, reason in ((fixed,'fixed','Replaced the worn bearing'),
                                      (unfixed,'outsourced_not_fixed','Replacement board unavailable'),
                                      (rejected,'rejected','A report already exists for this fault')):
            self.assertEqual(item.completion_notes, reason)
            history = maintenance_history(item.id, self.db, assistant)['data']
            self.assertEqual(history[-1]['action'], outcome)
            self.assertEqual(history[-1]['notes'], reason)

    def test_resources_can_register_by_quantity_or_with_at_most_50_serials(self):
        coordinator, assistant = (self.users[role] for role in ('coordinator','lab_admin'))
        facility = Facility(name='Registration workshop', kind='workshop', capacity=20, location='Block E')
        self.db.add(facility)
        self.db.flush()
        assistant.assigned_facility_id = facility.id
        bulk = create_resource(FacilityResourceIn(facility_id=facility.id, name='Washers', category='Hardware', quantity=200),
                               self.db, coordinator)
        self.assertEqual((bulk['quantity'], bulk['assets']), (200, []))
        review_resource(bulk['id'], ResourceReviewIn(decision='accepted', notes='Count verified'), self.db, assistant)
        increased = update_resource(bulk['id'], FacilityResourceUpdate(quantity=250, asset_identifiers=[]), self.db, coordinator)
        self.assertEqual((increased['quantity'], increased['assets']), (250, []))
        self.assertIn('50 added', increased['pending_change_summary'])
        restored = restore_resource(bulk['id'], ResourceActionIn(notes='Restore the accepted count'), self.db, coordinator)
        self.assertEqual((restored['quantity'], restored['assets']), (200, []))

        serials = [f'SERIAL-{index}' for index in range(50)]
        with self.assertRaises(ValidationError):
            FacilityResourceIn(facility_id=facility.id, name='Meters', category='Electrical', quantity=51,
                               asset_identifiers=[*serials, 'ONE-EXTRA'])
        tracked = create_resource(FacilityResourceIn(facility_id=facility.id, name='Meters', category='Electrical',
                                                    quantity=50, asset_identifiers=serials), self.db, coordinator)
        self.assertEqual(len(tracked['assets']), 50)
        with self.assertRaises(HTTPException) as capped:
            update_resource(tracked['id'], FacilityResourceUpdate(quantity=51, asset_identifiers=[*serials,'ONE-EXTRA']),
                            self.db, coordinator)
        self.assertEqual(capped.exception.status_code, 422)

    def test_shared_account_submits_stock_for_independent_approval(self):
        coordinator = self.users['store_controller']
        manager = self.users['store_manager']
        manager.roles.extend(self.users['lab_admin'].roles)
        facility = Facility(name='Teaching lab', kind='laboratory', capacity=20, location='Block B')
        self.db.add(facility)
        self.db.flush()
        combined_roles = {'lab_admin', 'store_manager'}
        ensure_user_role_scope(self.users['coordinator'], combined_roles)
        validate_user_facilities(self.db, combined_roles, {facility.id})
        manager.assigned_facility_id = facility.id
        store_id = self.store['id']
        assign_store(store_id, AssignIn(manager_id=manager.id), self.db, coordinator)
        review_store(store_id, ReviewIn(accepted=True), self.db, manager)
        lot = record_material(store_id, MaterialIn(name='Cable', category='Electrical',
            kind='consumable', unit='metre', quantity=12, purchase_reference='PO-30'), self.db, manager)
        self.assertEqual(lot['status'], 'pending_approval')
        self.assertEqual(lot['available'], 0)
        self.assertEqual(catalog(self.db)['items'], [])
        with self.assertRaises(HTTPException):
            accept_lot(lot['id'], self.db, manager)
        with self.assertRaises(HTTPException):
            review_manager_receipt(lot['id'], DecisionIn(approve=True), self.db, manager)
        approved = review_manager_receipt(lot['id'], DecisionIn(approve=True), self.db, coordinator)
        self.assertEqual(approved['available'], 12)
        self.assertEqual(catalog(self.db)['items'][0]['available'], 12)
        with self.assertRaises(HTTPException):
            review_manager_receipt(lot['id'], DecisionIn(approve=True), self.db, coordinator)

    def test_manager_can_reuse_catalog_material_in_another_store(self):
        item, _ = self.material('consumable')
        controller = self.users['store_controller']
        manager = self.users['store_manager']
        other = create_store(StoreIn(name='Second store', location='Block B'), self.db, controller)
        assign_store(other['id'], AssignIn(manager_id=manager.id), self.db, controller)
        review_store(other['id'], ReviewIn(accepted=True), self.db, manager)
        entry = LotIn(item_id=item['id'], store_id=other['id'], quantity=2, purchase_reference='PO-REUSE')
        first = add_lot(entry, self.db, manager)
        next_delivery = add_lot(entry, self.db, manager)
        self.assertNotEqual(first['id'], next_delivery['id'])
        for lot in (first, next_delivery):
            self.assertEqual(lot['item']['id'], item['id'])
            self.assertEqual(lot['store_id'], other['id'])
            self.assertEqual(lot['status'], 'pending_approval')
            self.assertEqual(lot['available'], 0)

    def test_lecturer_can_manage_only_their_own_class_schedule(self):
        lecturer = self.users['lecturer']
        other = self.users['lab_admin']
        other.roles.extend(lecturer.roles)
        facility = Facility(name='Class lab', kind='laboratory', capacity=20, location='Block C')
        self.db.add(facility)
        self.db.flush()
        start = datetime.now().date() + timedelta(days=7)
        payload = ScheduleCreate(title='Lab demonstration', schedule_type='class', facility_id=facility.id,
            instructor_name='Another name', student_group='Group A', schedule_days=[start.weekday()],
            period_start=start, period_end=start + timedelta(days=14), time_from=time(8), time_to=time(10))
        schedule = create_schedule(payload, self.db, lecturer)
        self.assertEqual(schedule['instructor_id'], lecturer.id)
        self.assertEqual(schedule['instructor_name'], lecturer.full_name)
        with self.assertRaises(HTTPException) as denied:
            delete_schedule(schedule['id'], self.db, other)
        self.assertEqual(denied.exception.status_code, 403)
        updated = update_schedule(schedule['id'], ScheduleUpdate(title='Updated lab class'), self.db, lecturer)
        self.assertEqual(updated['title'], 'Updated lab class')
        delete_schedule(schedule['id'], self.db, lecturer)

    def test_handover_requires_every_recorded_material(self):
        first = record_material(self.store['id'], MaterialIn(name='Steel bar', category='Metal',
            kind='consumable', unit='piece', quantity=10, purchase_reference='PO-23'),
            self.db, self.users['store_controller'])
        assign_store(self.store['id'], AssignIn(manager_id=self.users['store_manager'].id), self.db, self.users['store_controller'])
        second = record_material(self.store['id'], MaterialIn(name='Drill press', category='Tools',
            kind='durable', unit='piece', quantity=2, purchase_reference='PO-24'),
            self.db, self.users['store_controller'])
        with self.assertRaises(HTTPException):
            review_store(self.store['id'], ReviewIn(accepted=True, checked_lot_ids=[first['id']]),
                         self.db, self.users['store_manager'])
        review_store(self.store['id'], ReviewIn(accepted=True,
            checked_lot_ids=[first['id'], second['id']]), self.db, self.users['store_manager'])
        self.assertEqual(self.db.get(StoreLot, first['id']).available, 10)
        self.assertEqual(self.db.get(StoreLot, second['id']).available, 2)


if __name__ == '__main__':
    unittest.main()
