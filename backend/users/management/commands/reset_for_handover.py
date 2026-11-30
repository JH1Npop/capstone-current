"""Clear all test activity before handing a deployment to the client.

Deletes every account except the superadmin (and any --keep usernames), plus all
requests, tickets, sales, documents, messages, notifications, analytics and logs.
Keeps the service catalog, inventory items with their stock and ledger, business
settings, landing page, document templates, SLA rules and calendar closures.
Restarts the ID counters, so the next ticket is TKT-0001 and the next request is
REQ-0001.

Dry run by default: it only prints what would be deleted. Add --confirm to delete.
"""

from contextlib import contextmanager

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.core.management.color import no_style
from django.db import connection, transaction
from django.db.models.signals import post_delete, pre_delete

# Deleted in this order so PROTECT foreign keys are cleared before their targets.
# Rows that cascade from tickets, requests or users are counted under their parent.
ACTIVITY_MODELS = [
    'services.SalesPayment',
    'services.SalesRecordLine',
    'services.SalesRecord',
    'services.DocumentAttachment',
    'services.DocumentOutput',
    'services.DocumentInstance',
    'services.GeneratedDocument',
    'inventory.EquipmentReturnRequestItem',
    'inventory.EquipmentReturnRequest',
    'inventory.InventoryReservation',
    'notifications.Notification',
    'messages_app.Message',
    'messages_app.CustomerSupportCase',
    'services.AfterSalesCaseEvent',
    'services.AfterSalesCase',
    'services.MaintenanceSchedule',
    'services.InstalledEquipment',
    'services.SolarProjectProfile',
    'services.SolarEstimate',
    'services.ServiceTicket',
    'services.ServiceRequest',
    'services.ServiceAnalytics',
    'services.TechnicianPerformance',
    'services.DemandForecast',
    'services.ServiceTrend',
    'services.TechnicianLocationHistory',
]

# Cleared last, because deleting the rows above can still write log entries.
LOG_MODELS = ['users.ActivityLog', 'users.ChangeLog']

# Apps whose ID counters are restarted after the reset.
LOCAL_APPS = ['users', 'services', 'inventory', 'notifications', 'messages_app', 'progress', 'history']


@contextmanager
def _quiet_delete_signals():
    """Skip per-row change logs and live pushes while deleting; the logs are wiped anyway."""
    from notifications.signals import push_notification_deleted
    from services.signals import reconcile_removed_crew_availability
    from users.signals import changelog_pre_delete

    Notification = apps.get_model('notifications', 'Notification')
    TicketCrewAssignment = apps.get_model('services', 'TicketCrewAssignment')
    pre_delete.disconnect(changelog_pre_delete)
    post_delete.disconnect(push_notification_deleted, sender=Notification)
    post_delete.disconnect(reconcile_removed_crew_availability, sender=TicketCrewAssignment)
    try:
        yield
    finally:
        pre_delete.connect(changelog_pre_delete)
        post_delete.connect(push_notification_deleted, sender=Notification)
        post_delete.connect(reconcile_removed_crew_availability, sender=TicketCrewAssignment)


class Command(BaseCommand):
    help = 'Delete all test activity and accounts (except the superadmin) before a client handover.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--keep', action='append', default=[], metavar='USERNAME',
            help='Also keep this account. Repeat for more than one.',
        )
        parser.add_argument(
            '--confirm', action='store_true',
            help='Actually delete. Without it the command only prints what would be deleted.',
        )

    def handle(self, *args, **options):
        User = apps.get_model('users', 'User')
        db = connection.settings_dict
        self.stdout.write(f"Database: {connection.vendor} {db.get('HOST') or db.get('NAME')}")

        superadmins = list(User.objects.filter(role='superadmin'))
        if not superadmins:
            raise CommandError('No superadmin account exists. Nothing was deleted.')

        keep_names = [name.strip() for name in options['keep'] if name.strip()]
        found = set(User.objects.filter(username__in=keep_names).values_list('username', flat=True))
        missing = [name for name in keep_names if name not in found]
        if missing:
            raise CommandError(f"These --keep accounts don't exist: {', '.join(missing)}. Nothing was deleted.")

        keep_ids = {user.pk for user in superadmins} | set(
            User.objects.filter(username__in=keep_names).values_list('pk', flat=True)
        )
        kept = User.objects.filter(pk__in=keep_ids).order_by('pk')
        removed_users = User.objects.exclude(pk__in=keep_ids)

        self.stdout.write('\nAccounts kept:')
        for user in kept:
            self.stdout.write(f'  {user.username} ({user.role})')
        self.stdout.write('\nRows to delete:')
        for label in ACTIVITY_MODELS + LOG_MODELS:
            count = apps.get_model(label).objects.count()
            if count:
                self.stdout.write(f'  {label}: {count}')
        self.stdout.write(f'  users.User: {removed_users.count()}')

        if not options['confirm']:
            self.stdout.write(self.style.WARNING('\nDry run only. Nothing was deleted. Add --confirm to delete.'))
            return

        with transaction.atomic(), _quiet_delete_signals():
            SalesRecord = apps.get_model('services', 'SalesRecord')
            SalesRecord.objects.update(replaces=None)
            for label in ACTIVITY_MODELS:
                apps.get_model(label).objects.all().delete()
            apps.get_model('inventory', 'InventoryItem').objects.update(reserved_quantity=0)
            removed_users.delete()
            for label in LOG_MODELS:
                apps.get_model(label).objects.all().delete()
            self._restart_id_counters()

        self.stdout.write(self.style.SUCCESS(
            '\nReset complete. The next request is REQ-0001 and the next ticket is TKT-0001.'
        ))

    def _restart_id_counters(self):
        """Set every local table's ID counter to its highest remaining ID, or 1 when empty."""
        models = [model for app in LOCAL_APPS for model in apps.get_app_config(app).get_models()]
        with connection.cursor() as cursor:
            if connection.vendor == 'sqlite':
                for model in models:
                    table = connection.ops.quote_name(model._meta.db_table)
                    pk = connection.ops.quote_name(model._meta.pk.column)
                    cursor.execute(
                        f'UPDATE sqlite_sequence SET seq = (SELECT COALESCE(MAX({pk}), 0) FROM {table}) '
                        'WHERE name = %s',
                        [model._meta.db_table],
                    )
            else:
                for statement in connection.ops.sequence_reset_sql(no_style(), models):
                    cursor.execute(statement)
