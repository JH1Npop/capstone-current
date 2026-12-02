"""The TDS the technician fills on the inspection is the same record the office opens in Documents.

Technician saves the TDS on the inspection visit → the Documents prefill carries it → the office
edits it in Documents (same record, PATCH) → the technician sees the office's change.
"""
from rest_framework.test import APITestCase

from services.business_time import business_today
from services.models import ServiceRequest, ServiceTicket, ServiceType, TechnicalDataSheet
from users.models import User


class TdsInspectionToDocumentsTests(APITestCase):
    def setUp(self):
        self.office = User.objects.create_superuser(username='tds-office', email='o@tds.test', password='x', role='admin')
        self.owner = User.objects.create_user(username='tds-client', password='x', role='client')
        self.tech = User.objects.create_user(username='tds-tech', password='x', role='technician')
        service = ServiceType.objects.create(name='TDS Solar', estimated_duration=60, requires_site_inspection=True)
        request = ServiceRequest.objects.create(client=self.owner, service_type=service, description='t', status='Approved')
        self.ticket = ServiceTicket.objects.create(
            request=request, technician=self.tech, scheduled_date=business_today(),
            status='Arrived on Site', ticket_type='inspection',
        )

    def as_(self, user):
        self.client.force_authenticate(user)
        return self.client

    def test_technician_tds_reaches_documents_and_office_edits_come_back(self):
        sheet = self.as_(self.tech).post('/api/services/technical-data-sheets/', {
            'ticket': self.ticket.id, 'premise_type': 'Residential', 'rooftop_type': 'Metal sheet',
            'average_monthly_electric_bill': '4500', 'private_or_government_type': 'Private',
        }, format='json')
        self.assertIn(sheet.status_code, (200, 201), sheet.data)

        prefill = self.as_(self.office).get(f'/api/services/service-tickets/{self.ticket.id}/document-prefill/')
        self.assertEqual(prefill.status_code, 200)
        tds = prefill.data['technical_data_sheet']
        self.assertEqual(tds['id'], sheet.data['id'])
        self.assertEqual(tds['premise_type'], 'Residential')
        self.assertEqual(tds['rooftop_type'], 'Metal sheet')

        edited = self.as_(self.office).patch(f"/api/services/technical-data-sheets/{sheet.data['id']}/", {
            'rooftop_type': 'Concrete',
        }, format='json')
        self.assertEqual(edited.status_code, 200, edited.data)
        self.assertEqual(TechnicalDataSheet.objects.filter(ticket=self.ticket).count(), 1)  # one shared record

        seen = self.as_(self.tech).get('/api/services/technical-data-sheets/', {'ticket': self.ticket.id}).data
        rows = seen if isinstance(seen, list) else seen.get('results', [])
        self.assertEqual(rows[0]['rooftop_type'], 'Concrete')
        self.assertEqual(rows[0]['private_or_government_type'], 'Private')  # untouched by the office edit

        # Documents now shows and saves "Private / Government" too.
        self.as_(self.office).patch(f"/api/services/technical-data-sheets/{sheet.data['id']}/", {
            'private_or_government_type': 'Government',
        }, format='json')
        refreshed = self.as_(self.tech).get('/api/services/technical-data-sheets/', {'ticket': self.ticket.id}).data
        rows = refreshed if isinstance(refreshed, list) else refreshed.get('results', [])
        self.assertEqual(rows[0]['private_or_government_type'], 'Government')
