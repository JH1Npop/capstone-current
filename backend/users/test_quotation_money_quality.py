"""Sales analytics adds up quotation totals it can read and counts the ones it cannot."""
from decimal import Decimal

from django.test import TestCase

from services.models import QuotationRecord, ServiceRequest, ServiceTicket, ServiceType
from services.business_time import business_today
from users.analytics_workspaces import _quotation_amount, _quotation_money
from users.models import User


class QuotationMoneyQualityTests(TestCase):
    def test_amount_text_is_read_only_when_it_is_a_clean_amount(self):
        self.assertEqual(_quotation_amount('PHP 164,540.00'), Decimal('164540.00'))
        self.assertEqual(_quotation_amount('₱1,500'), Decimal('1500'))
        self.assertEqual(_quotation_amount('1500.50'), Decimal('1500.50'))
        for bad in ['1,500,00', 'about 5k', '', None, '1,50']:
            self.assertIsNone(_quotation_amount(bad), bad)

    def test_accepted_and_open_value_with_unreadable_totals_counted(self):
        client = User.objects.create_user(username='qm-client', password='x', role='client')
        service = ServiceType.objects.create(name='QM Solar', estimated_duration=60)

        def quotation(status, total):
            request = ServiceRequest.objects.create(client=client, service_type=service, description='q')
            ticket = ServiceTicket.objects.create(request=request, scheduled_date=business_today())
            return QuotationRecord.objects.create(ticket=ticket, client=client, status=status, total_amount=total)

        quotation('Accepted', 'PHP 100,000.00')
        quotation('Accepted', '1,500,00')
        quotation('Sent', '₱25,000')
        quotation('Rejected', 'PHP 9,999.00')
        quotation('Draft', 'PHP 1.00')

        result = _quotation_money(QuotationRecord.objects.all())
        self.assertEqual(result['quotation_accepted_amount'], Decimal('100000.00'))
        self.assertEqual(result['quotation_accepted_count'], 1)
        self.assertEqual(result['quotation_open_amount'], Decimal('25000'))
        self.assertEqual(result['quotation_unreadable_total'], 1)
