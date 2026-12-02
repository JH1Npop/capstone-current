"""One job from the client's request to the final payment, with a required deposit.

Request → approval → site inspection → quotation (30% deposit) → client accepts → dispatch refused
until the whole deposit is recorded → trip, arrival, work, completion → purchase record → final
payment → fully paid. Every step goes through the real API as the real role, and the client's own
views (quotation, purchase records, timeline) are checked along the way.
"""
from datetime import timedelta
from decimal import Decimal

from rest_framework.test import APITestCase

from services.business_time import business_today
from services.models import QuotationRecord, SalesRecord, ServiceRequest, ServiceTicket, ServiceType, TechnicianSkill
from users.models import User

from .proof_fixtures import completion_photo

SITE = {'latitude': '14.576400', 'longitude': '121.085100'}


class DepositToFinalPaymentJourneyTests(APITestCase):
    def setUp(self):
        self.office = User.objects.create_superuser(username='dj-office', email='office@dj.test', password='x', role='admin', first_name='Olive')
        self.owner = User.objects.create_user(username='dj-client', email='client@dj.test', password='x', role='client', first_name='Carla')
        self.tech = User.objects.create_user(username='dj-tech', password='x', role='technician', first_name='Tomas')
        self.service = ServiceType.objects.create(
            name='DJ Solar Install', estimated_duration=240, estimated_cost=Decimal('100000.00'),
            requires_site_inspection=True, deposit_policy='percentage', deposit_value=30,
            procedures=[{'title': 'Mount array'}, {'title': 'Wire inverter'}],
        )
        TechnicianSkill.objects.create(technician=self.tech, service_type=self.service)

    def as_(self, user):
        self.client.force_authenticate(user)
        return self.client

    def ok(self, response, expected=(200, 201)):
        expected = expected if isinstance(expected, tuple) else (expected,)
        self.assertIn(response.status_code, expected, getattr(response, 'data', response.content))
        return response

    def assign(self, ticket, stage, day=None):
        return self.as_(self.office).post(f'/api/services/service-tickets/{ticket.id}/assign/', {
            'technician_id': self.tech.id, 'dispatch_stage': stage, 'scheduled_date': (day or business_today()).isoformat(),
        }, format='json')

    def travel_and_arrive(self, ticket):
        self.ok(self.as_(self.tech).post(f'/api/technician/jobs/{ticket.id}/start-navigation/', {}, format='json'))
        self.ok(self.as_(self.tech).post(f'/api/technician/jobs/{ticket.id}/arrive/', SITE, format='json'))
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, 'Arrived on Site')

    def office_notes(self, title):
        from notifications.models import Notification

        return Notification.objects.filter(user=self.office, title=title)

    def timeline_titles(self, user, ticket):
        events = self.ok(self.as_(user).get(f'/api/services/service-tickets/{ticket.id}/timeline/')).data['events']
        return [event['title'] for event in events]

    def test_request_to_final_payment_with_a_deposit(self):
        # 1. The client asks for the service.
        created = self.ok(self.as_(self.owner).post('/api/services/service-requests/', {
            'service_type': self.service.id, 'description': 'Install a 5 kW system', 'priority': 'Normal',
            'location_address': '1 Deposit Street', 'location_city': 'Pasig', 'location_province': 'Metro Manila',
            'preferred_date': (business_today() + timedelta(days=1)).isoformat(), **SITE,
        }, format='json'), 201)
        request_obj = ServiceRequest.objects.get(pk=created.data['id'])
        self.assertEqual(request_obj.status, 'Pending')

        # 2. The office approves it: an inspection visit comes first.
        self.ok(self.as_(self.office).post(f'/api/services/service-requests/{request_obj.id}/approve/', {}, format='json'))
        ticket = ServiceTicket.objects.filter(request=request_obj).latest('id')
        self.ok(self.assign(ticket, 'inspection'))
        ticket.refresh_from_db()
        self.assertEqual((ticket.ticket_type, ticket.status), ('inspection', 'For Inspection'))

        # 3. The technician inspects the site.
        self.travel_and_arrive(ticket)
        report = self.ok(self.as_(self.tech).post('/api/services/inspections/', {
            'ticket': ticket.id, 'site_accessible': True, 'electrical_adequate': True,
            'safety_equipment_present': True, 'recommendation': 'Approved', 'checklist_items': [],
        }, format='json'), 201)
        self.ok(self.as_(self.tech).post(f"/api/services/inspections/{report.data['id']}/complete/", {}, format='json'))
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, 'Inspection Completed')

        # The office is told what to do next: send a quotation (linked to the ticket).
        code = f'TKT-{ticket.id:04d}'
        self.assertEqual(self.office_notes(f'Send a quotation for {code}').count(), 1)
        self.assertIn('prepare and send the quotation in Documents', self.office_notes(f'Send a quotation for {code}').first().message)

        # 4. The office sends the quotation; the service's 30% deposit applies.
        quotation = self.ok(self.as_(self.office).post('/api/services/quotations/', {
            'ticket': ticket.id, 'client': self.owner.id, 'total_amount': 'PHP 100,000.00', 'status': 'Sent',
        }, format='json'), 201).data
        self.assertEqual(Decimal(str(quotation['required_deposit_amount'])), Decimal('30000.00'))
        self.assertEqual(quotation['balance_amount'], 'PHP 70,000.00')

        # 5. The client sees it and accepts.
        listed = self.ok(self.as_(self.owner).get('/api/services/quotations/', {'ticket_id': ticket.id})).data
        client_view = (listed if isinstance(listed, list) else listed.get('results', []))[0]
        self.assertEqual(client_view['status'], 'Sent')
        self.assertEqual(Decimal(str(client_view['required_deposit_amount'])), Decimal('30000.00'))
        self.ok(self.as_(self.owner).post(f"/api/services/quotations/{quotation['id']}/respond/", {'decision': 'accept'}, format='json'))
        self.assertEqual(QuotationRecord.objects.get(pk=quotation['id']).status, 'Accepted')
        accepted_note = self.office_notes(f'Quotation accepted for {code}').first()
        self.assertIsNotNone(accepted_note)
        self.assertIn('Record the PHP 30,000.00 deposit in Documents', accepted_note.message)

        # 6. Service (next day) cannot be approved or dispatched until the whole deposit is recorded.
        tomorrow = business_today() + timedelta(days=1)

        def approve_service():
            return self.as_(self.office).post(f'/api/services/service-tickets/{ticket.id}/inspection_decision/', {
                'decision': 'approve_service', 'scheduled_date': tomorrow.isoformat(),
            }, format='json')

        refused = approve_service()
        self.assertEqual(refused.status_code, 400, refused.data)
        self.assertIn('Record the remaining PHP 30,000.00 deposit', str(refused.data))

        pay_url = f"/api/services/quotations/{quotation['id']}/deposit-payments/"
        partial = self.ok(self.as_(self.office).post(pay_url, {
            'amount': '10000.00', 'paid_on': business_today().isoformat(), 'method': 'gcash', 'reference': 'GC-1',
        }, format='json'), (200, 201)).data
        self.assertEqual(partial['deposit_status'], 'partial')
        still_refused = approve_service()
        self.assertEqual(still_refused.status_code, 400)
        self.assertIn('Record the remaining PHP 20,000.00 deposit', str(still_refused.data))

        paid = self.ok(self.as_(self.office).post(pay_url, {
            'amount': '20000.00', 'paid_on': business_today().isoformat(), 'method': 'bank_transfer', 'reference': 'BT-2',
        }, format='json'), (200, 201)).data
        self.assertEqual(paid['deposit_status'], 'paid')
        self.assertEqual(self.office_notes(f'Deposit paid for {code}').count(), 1)  # once, on the payment that completes it
        over = self.as_(self.office).post(pay_url, {'amount': '1.00', 'paid_on': business_today().isoformat(), 'method': 'cash'}, format='json')
        self.assertEqual(over.status_code, 400)  # nothing more than the required deposit

        self.ok(approve_service())
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, 'Ready for Service')
        self.ok(self.assign(ticket, 'service', tomorrow))
        ticket.refresh_from_db()
        self.assertEqual(ticket.technician_id, self.tech.id)

        # 7. Trip, arrival, the work and completion.
        self.travel_and_arrive(ticket)
        self.ok(self.as_(self.tech).post(f'/api/technician/jobs/{ticket.id}/status/', {'status': 'in_progress'}, format='json'))
        self.ok(self.as_(self.tech).post('/api/checklist/', {
            'jobId': ticket.id,
            'completed': {'0': True, '1': True},
            'checklist_items': [{'index': index, 'label': f'Step {index + 1}', 'completed': True} for index in range(2)],
            'notes': 'Installed and tested.', 'maintenance_required': False,
        }, format='json'))
        self.ok(self.as_(self.tech).post(f'/api/services/service-tickets/{ticket.id}/complete_work/', {
            'completion_photo_files': completion_photo(), 'completion_notes': 'System producing power.',
        }, format='multipart'))
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, 'Completed')

        # 8. The purchase record: the deposit already counts toward the agreed total.
        office = self.as_(self.office)
        record = self.ok(office.post('/api/services/sales-records/prepare/', {'ticket_id': ticket.id}, format='json'), (200, 201)).data
        if record.get('agreed_total') in (None, ''):
            self.ok(office.patch(f"/api/services/sales-records/{record['id']}/", {'agreed_total': '100000.00', 'currency_code': 'PHP'}, format='json'))
        self.ok(office.post(f"/api/services/sales-records/{record['id']}/confirm/", {}, format='json'))
        confirmed = self.ok(office.get(f"/api/services/sales-records/{record['id']}/")).data
        self.assertEqual(Decimal(str(confirmed['agreed_total'])), Decimal('100000.00'))
        self.assertEqual(Decimal(str(confirmed['amount_paid'])), Decimal('30000.00'), confirmed)
        self.assertEqual(Decimal(str(confirmed['balance_due'])), Decimal('70000.00'))
        self.assertEqual(confirmed['payment_status'], 'partial')

        # An overpayment is refused; the exact balance settles it.
        too_much = office.post(f"/api/services/sales-records/{record['id']}/payments/", {
            'amount': '70000.01', 'paid_on': business_today().isoformat(), 'method': 'cash',
        }, format='json')
        self.assertEqual(too_much.status_code, 400)
        self.ok(office.post(f"/api/services/sales-records/{record['id']}/payments/", {
            'amount': '70000.00', 'paid_on': business_today().isoformat(), 'method': 'cash', 'reference': 'OR-77',
        }, format='json'), 201)
        settled = self.ok(office.get(f"/api/services/sales-records/{record['id']}/")).data
        self.assertEqual(settled['payment_status'], 'paid')
        self.assertEqual(Decimal(str(settled['balance_due'])), Decimal('0.00'))

        # 9. What the client sees at the end.
        mine = self.ok(self.as_(self.owner).get('/api/services/sales-records/')).data
        rows = mine if isinstance(mine, list) else mine.get('results', [])
        own = next(row for row in rows if row['id'] == record['id'])
        self.assertEqual(own['payment_status'], 'paid')
        self.assertNotIn('OR-77', str(own))  # payment references are office-only

        titles = self.timeline_titles(self.owner, ticket)
        number = QuotationRecord.objects.get(pk=quotation['id']).quotation_number or f"#{quotation['id']}"
        for expected in [
            f'Quotation {number} sent',
            f'Quotation {number} accepted by the client',
            'Deposit of PHP 10,000.00 recorded',
            'Deposit of PHP 20,000.00 recorded',
            f"Purchase record {settled['record_number']} confirmed",
            f"{settled['record_number']} fully paid",
            'Completed',
            'Site inspection report submitted',
        ]:
            self.assertIn(expected, titles)
        self.assertNotIn('Payment of PHP 70,000.00 recorded', titles)  # individual sale payments are office-only
        self.assertIn('Payment of PHP 70,000.00 recorded', self.timeline_titles(self.office, ticket))
        self.assertEqual(SalesRecord.objects.filter(ticket=ticket, status='confirmed').count(), 1)

    def quotation_for_answer(self, *, deposit):
        service = self.service if deposit else ServiceType.objects.create(name='DJ Cleaning', estimated_duration=60)
        request_obj = ServiceRequest.objects.create(client=self.owner, service_type=service, description='q', status='Approved')
        ticket = ServiceTicket.objects.create(
            request=request_obj, technician=self.tech, scheduled_date=business_today(),
            status='Inspection Completed', ticket_type='inspection',
        )
        quotation = QuotationRecord.objects.create(
            ticket=ticket, client=self.owner, quotation_number=f'DJ-{ticket.id}', total_amount='PHP 10,000.00', status='Sent',
            deposit_policy=service.deposit_policy, deposit_value=service.deposit_value,
            required_deposit_amount=Decimal('3000.00') if deposit else Decimal('0'),
        )
        return ticket, quotation

    def test_declined_quotation_tells_the_office_to_revise(self):
        ticket, quotation = self.quotation_for_answer(deposit=True)
        self.ok(self.as_(self.owner).post(f'/api/services/quotations/{quotation.id}/respond/', {'decision': 'decline', 'note': 'Too costly.'}, format='json'))
        note = self.office_notes(f'Quotation declined for TKT-{ticket.id:04d}').get()
        self.assertIn('Reason: Too costly.', note.message)
        self.assertIn('Revise it and send it again', note.message)
        self.assertEqual(note.ticket_id, ticket.id)

    def test_accepted_quotation_without_deposit_says_service_can_be_approved(self):
        ticket, quotation = self.quotation_for_answer(deposit=False)
        self.ok(self.as_(self.owner).post(f'/api/services/quotations/{quotation.id}/respond/', {'decision': 'accept'}, format='json'))
        note = self.office_notes(f'Quotation accepted for TKT-{ticket.id:04d}').get()
        self.assertIn('No deposit is needed', note.message)
