"""GET /api/services/service-tickets/{id}/timeline/: one job's full timeline, filtered per viewer.

Client: own job only; sent quotations (never drafts), deposit payments without staff fields, the
confirmed purchase record and "fully paid" but not each sale payment, no arrival logs, no equipment.
Technician: no money at all. Office: what its capabilities allow. The old status list was cut at
10 rows; the timeline has every status change.
"""
from datetime import date

from ._imports import *  # noqa: F403,F405
from inventory.models import InventoryCategory, InventoryItem, InventoryTransaction
from progress.models import TicketProgress
from services.business_time import business_today
from services.models import ArrivalValidationLog, QuotationRecord, SalesPayment, SalesRecord, ServiceStatusHistory
from users.rbac import DOCUMENTS_VIEW, INVENTORY_VIEW


class TicketTimelineTests(APITestCase):
    def setUp(self):
        mk = User.objects.create_user
        self.owner = mk(username='tl-owner', password='x', role='client', first_name='Owner')
        self.stranger = mk(username='tl-stranger', password='x', role='client')
        self.superadmin = mk(username='tl-super', password='x', role='superadmin', first_name='Stella')
        self.tech = mk(username='tl-tech', password='x', role='technician', status='active', first_name='Julius')
        self.ticket_admin = mk(username='tl-ticket-admin', password='x', role='admin')
        UserCapabilityGrant.objects.create(user=self.ticket_admin, capability_code=SUPERVISOR_TICKETS_VIEW)
        self.money_admin = mk(username='tl-money-admin', password='x', role='admin')
        UserCapabilityGrant.objects.create(user=self.money_admin, capability_code=SUPERVISOR_TICKETS_VIEW)
        UserCapabilityGrant.objects.create(user=self.money_admin, capability_code=DOCUMENTS_VIEW)
        self.inventory_admin = mk(username='tl-inventory-admin', password='x', role='admin')
        UserCapabilityGrant.objects.create(user=self.inventory_admin, capability_code=INVENTORY_VIEW)

        service = ServiceType.objects.create(name='Timeline service', estimated_duration=60)
        request = ServiceRequest.objects.create(client=self.owner, service_type=service, description='t', status='Approved')
        self.ticket = ServiceTicket.objects.create(
            request=request, technician=self.tech, scheduled_date=business_today(), status='Completed',
        )
        for index in range(12):
            ServiceStatusHistory.objects.create(ticket=self.ticket, status='In Progress', changed_by=self.tech, notes=f'step {index}')
        TicketProgress.objects.create(ticket=self.ticket, updated_by=self.tech, comment='Rails mounted', percent_complete=40)

        self.service = service
        accepted = QuotationRecord.objects.create(
            ticket=self.ticket, client=self.owner, quotation_number='QT-SENT', total_amount='PHP 10,000.00', status='Accepted',
            client_responded_at=timezone.now(),
        )
        SalesPayment.objects.create(
            quotation=accepted, kind='deposit', amount=Decimal('3000.00'), paid_on=business_today(), method='gcash',
            reference='REF-SECRET', notes='staff only note', recorded_by=self.superadmin,
        )
        SalesPayment.objects.create(
            quotation=accepted, kind='deposit', amount=Decimal('999.00'), paid_on=business_today(), method='cash',
            recorded_by=self.superadmin, is_voided=True, void_reason='typo',
        )
        record = SalesRecord.objects.create(
            ticket=self.ticket, client=self.owner, quotation=accepted, record_number='SR-TL-1', status='confirmed',
            sale_date=date.today(), currency_code='PHP', agreed_total=Decimal('7000.00'), confirmed_at=timezone.now(),
        )
        SalesPayment.objects.create(
            sales_record=record, kind='sale', amount=Decimal('7000.00'), paid_on=business_today(), method='cash',
            reference='SALE-REF', recorded_by=self.superadmin,
        )
        ArrivalValidationLog.objects.create(
            ticket=self.ticket, technician=self.tech, performed_by=self.tech, action='arrival_attempt',
            distance_meters=42003.9, radius_meters=30, validation_result='failed', validation_enabled=True,
        )
        category = InventoryCategory.objects.create(name='Timeline parts')
        item = InventoryItem.objects.create(name='Timeline bracket', sku='TL-1', category=category, quantity=10)
        InventoryTransaction.objects.create(
            item=item, transaction_type='reservation', quantity=2, service_ticket=self.ticket, performed_by=self.superadmin,
        )

    def timeline(self, user):
        self.client.force_authenticate(user)
        response = self.client.get(f'/api/services/service-tickets/{self.ticket.id}/timeline/')
        return response

    def events(self, user):
        response = self.timeline(user)
        self.assertEqual(response.status_code, 200, getattr(response, 'data', None))
        return response.data['events']

    @staticmethod
    def titles(events):
        return [event['title'] for event in events]

    @staticmethod
    def kinds(events):
        return {event['kind'] for event in events}

    def test_office_sees_every_source_and_every_status_change(self):
        events = self.events(self.superadmin)
        self.assertEqual(len([event for event in events if event['kind'] == 'status']), 12)
        self.assertTrue({'request', 'status', 'progress', 'quotation', 'payment', 'sales', 'arrival', 'equipment'} <= self.kinds(events))
        titles = self.titles(events)
        self.assertIn('Quotation QT-SENT accepted by the client', titles)
        self.assertIn('Payment of PHP 7,000.00 recorded', titles)
        self.assertIn('SR-TL-1 fully paid', titles)
        self.assertNotIn('Deposit of PHP 999.00 recorded', titles)  # voided entries never show
        timestamps = [event['timestamp'] for event in events]
        self.assertEqual(timestamps, sorted(timestamps, reverse=True))
        self.assertEqual(len({event['id'] for event in events}), len(events))

    def test_client_sees_their_money_without_staff_details(self):
        events = self.events(self.owner)
        titles = self.titles(events)
        self.assertIn('Quotation QT-SENT sent', titles)
        self.assertIn('Deposit of PHP 3,000.00 recorded', titles)
        self.assertIn('Purchase record SR-TL-1 confirmed', titles)
        self.assertIn('SR-TL-1 fully paid', titles)
        self.assertNotIn('Payment of PHP 7,000.00 recorded', titles)  # sale payments are office-only for clients
        self.assertFalse({'arrival', 'equipment'} & self.kinds(events))
        text = str(events)
        for secret in ('REF-SECRET', 'SALE-REF', 'staff only note', 'typo', 'Stella'):
            self.assertNotIn(secret, text)

    def test_a_draft_quotation_is_office_only(self):
        request = ServiceRequest.objects.create(client=self.owner, service_type=self.service, description='d', status='Approved')
        self.ticket = ServiceTicket.objects.create(request=request, technician=self.tech, scheduled_date=business_today(), status='Inspection Completed')
        QuotationRecord.objects.create(ticket=self.ticket, client=self.owner, quotation_number='QT-DRAFT', total_amount='5000', status='Draft')
        self.assertIn('Quotation QT-DRAFT drafted', self.titles(self.events(self.superadmin)))
        self.assertNotIn('quotation', self.kinds(self.events(self.owner)))

    def test_a_voided_purchase_record_is_office_only(self):
        SalesRecord.objects.create(
            ticket=self.ticket, client=self.owner, record_number='SR-TL-VOID', status='voided',
            sale_date=date.today(), currency_code='PHP', agreed_total=Decimal('500.00'),
            confirmed_at=timezone.now(), voided_at=timezone.now(), void_reason='wrong total',
        )
        self.assertIn('Purchase record SR-TL-VOID voided', self.titles(self.events(self.superadmin)))
        client_text = str(self.events(self.owner))
        self.assertNotIn('SR-TL-VOID', client_text)
        self.assertNotIn('wrong total', client_text)

    def test_quotation_sent_time_comes_from_the_activity_log(self):
        from users.models import ActivityLog

        quotation = QuotationRecord.objects.get(ticket=self.ticket)
        sent_at = timezone.now() - timedelta(days=3)
        entry = ActivityLog.objects.create(
            actor=self.superadmin, category='documents', action='update', target_app_label='services',
            target_model='quotationrecord', target_id=quotation.id, message='sent',
            metadata={'field_name': 'status', 'old_value': 'Draft', 'new_value': 'Sent'},
        )
        ActivityLog.objects.filter(pk=entry.pk).update(created_at=sent_at)
        sent = next(event for event in self.events(self.superadmin) if event['title'] == 'Quotation QT-SENT sent')
        self.assertEqual(sent['timestamp'][:16], sent_at.isoformat()[:16])

    def test_another_client_gets_not_found(self):
        self.assertEqual(self.timeline(self.stranger).status_code, 404)

    def test_technician_sees_the_work_but_no_money(self):
        events = self.events(self.tech)
        self.assertFalse({'quotation', 'payment', 'sales'} & self.kinds(events))
        self.assertTrue({'status', 'progress', 'equipment', 'arrival'} <= self.kinds(events))

    def test_office_without_documents_capability_sees_no_money(self):
        events = self.events(self.ticket_admin)
        self.assertFalse({'quotation', 'payment', 'sales', 'equipment'} & self.kinds(events))
        self.assertIn('status', self.kinds(events))

    def test_office_with_documents_capability_sees_money_but_not_equipment(self):
        kinds = self.kinds(self.events(self.money_admin))
        self.assertTrue({'quotation', 'payment', 'sales'} <= kinds)
        self.assertNotIn('equipment', kinds)

    def test_inventory_only_admin_cannot_open_ticket_timelines(self):
        self.assertEqual(self.timeline(self.inventory_admin).status_code, 403)

    def test_one_failing_source_does_not_blank_the_timeline(self):
        from services import ticket_timeline

        def broken(*_args):
            raise RuntimeError('boom')

        sources = tuple(broken if source.__name__ == '_quotation_events' else source for source in ticket_timeline.SOURCES)
        with patch.object(ticket_timeline, 'SOURCES', sources), self.assertLogs('services.ticket_timeline', level='ERROR'):
            events = self.events(self.superadmin)
        self.assertIn('status', self.kinds(events))
        self.assertNotIn('quotation', self.kinds(events))
