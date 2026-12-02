from django.test import SimpleTestCase
from rest_framework import serializers

from services.serializers.commercial_records import QuotationRecordSerializer


class QuotationTotalFormatTests(SimpleTestCase):
    """A mistyped total must be refused instead of being read as a different amount."""

    def setUp(self):
        self.serializer = QuotationRecordSerializer()

    def test_accepts_normal_amounts(self):
        for value in ('', None, '1500', '1500.5', '10000.00', '1,500.00', '100,000', 'PHP 5,000.00', 'PHP 100000', '₱1,500'):
            with self.subTest(value=value):
                self.assertEqual(self.serializer.validate_total_amount(value), value)

    def test_refuses_misplaced_commas_and_text(self):
        for value in ('1,500,00', '15,00', '1,50,000', '1.500,00', '1500.005', 'about 1500', 'PHP'):
            with self.subTest(value=value):
                with self.assertRaises(serializers.ValidationError):
                    self.serializer.validate_total_amount(value)
