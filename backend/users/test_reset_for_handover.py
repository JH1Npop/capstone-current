import datetime
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from inventory.models import InventoryCategory, InventoryItem
from notifications.models import Notification
from services.models import ServiceRequest, ServiceTicket, ServiceType
from users.models import ActivityLog, User


class ResetForHandoverTests(TestCase):
    def setUp(self):
        self.superadmin = User.objects.create_user('owner', 'owner@example.com', 'x', role='superadmin')
        self.support = User.objects.create_user('support', 'support@example.com', 'x', role='admin')
        self.client_user = User.objects.create_user('client1', 'client1@example.com', 'x', role='client')
        self.technician = User.objects.create_user('tech1', 'tech1@example.com', 'x', role='technician')
        self.service_type = ServiceType.objects.create(name='Handover Test Service')
        category = InventoryCategory.objects.create(name='Handover Test Category')
        self.item = InventoryItem.objects.create(
            name='Panel', sku='HANDOVER-1', category=category, quantity=10, reserved_quantity=3,
        )
        request = ServiceRequest.objects.create(
            client=self.client_user, service_type=self.service_type, description='Test job',
        )
        self.ticket = ServiceTicket.objects.create(
            request=request, technician=self.technician, scheduled_date=datetime.date.today(),
        )
        Notification.objects.create(user=self.client_user, title='Hello', message='Test')

    def run_reset(self, *args):
        call_command('reset_for_handover', *args, stdout=StringIO())

    def test_dry_run_deletes_nothing(self):
        self.run_reset()
        self.assertEqual(User.objects.count(), 4)
        self.assertEqual(ServiceTicket.objects.count(), 1)

    def test_confirm_clears_activity_and_keeps_setup(self):
        services_before = ServiceType.objects.count()
        self.run_reset('--confirm', '--keep', 'support')

        self.assertEqual(
            set(User.objects.values_list('username', flat=True)), {'owner', 'support'},
        )
        self.assertFalse(ServiceRequest.objects.exists())
        self.assertFalse(ServiceTicket.objects.exists())
        self.assertFalse(Notification.objects.exists())
        self.assertFalse(ActivityLog.objects.exists())
        self.assertEqual(ServiceType.objects.count(), services_before)
        self.item.refresh_from_db()
        self.assertEqual((self.item.quantity, self.item.reserved_quantity), (10, 0))

    def test_numbering_restarts_at_one(self):
        self.run_reset('--confirm')
        request = ServiceRequest.objects.create(
            client=self.superadmin, service_type=self.service_type, description='First real job',
        )
        ticket = ServiceTicket.objects.create(request=request, scheduled_date=datetime.date.today())
        self.assertEqual((request.id, ticket.id), (1, 1))

    def test_unknown_keep_account_aborts(self):
        with self.assertRaises(CommandError):
            self.run_reset('--confirm', '--keep', 'nobody')
        self.assertEqual(User.objects.count(), 4)

    def test_aborts_without_superadmin(self):
        self.superadmin.delete()
        with self.assertRaises(CommandError):
            self.run_reset('--confirm')
        self.assertEqual(ServiceTicket.objects.count(), 1)
