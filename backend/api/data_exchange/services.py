"""Services catalog in Excel.

Checked and saved by the same ``ServiceTypeSerializer`` the Services page uses.
Checklist steps, tools and inspection checks are structured lists, so Excel
shows them for reference only; they are still edited on the Services page.
"""

from services.models import ServiceType
from services.serializers import ServiceTypeSerializer
from users.rbac import SERVICE_CATALOG_MANAGE_CAPABILITIES, SERVICE_CATALOG_VIEW_CAPABILITIES

from .engine import Dataset, flatten_errors
from .workbook import Column

YES_NO = ((True, 'Yes'), (False, 'No'))

SERIALIZER_FIELDS = (
    'name', 'category', 'description', 'estimated_duration', 'estimated_cost', 'max_daily_assignments',
    'requires_site_inspection', 'deposit_policy', 'deposit_value', 'is_active', 'display_order', 'color',
)
NOT_BLANK = ('name', 'estimated_duration', 'estimated_cost', 'max_daily_assignments',
             'requires_site_inspection', 'deposit_policy', 'deposit_value', 'is_active')
DEFAULTS_ON_CREATE = ('estimated_duration', 'estimated_cost', 'max_daily_assignments', 'requires_site_inspection',
                      'deposit_policy', 'deposit_value', 'is_active', 'display_order', 'color')


def _titles(steps):
    titles = []
    for step in steps or []:
        title = step.get('title') or step.get('name') if isinstance(step, dict) else str(step)
        if title:
            titles.append(str(title))
    return '; '.join(f'{index}. {title}' for index, title in enumerate(titles, start=1))


class ServicesDataset(Dataset):
    name = 'services'
    label = 'Services'
    natural_key = 'name'
    activity_category = 'settings'
    view_capabilities = SERVICE_CATALOG_VIEW_CAPABILITIES
    manage_capabilities = SERVICE_CATALOG_MANAGE_CAPABILITIES

    columns = (
        Column('id', 'ID', kind='int', editable=False, width=8, help='Leave empty for a new service.'),
        Column('name', 'Name', required=True, width=30, help='Unique service name.'),
        Column('category', 'Category', width=18, help='For example Solar, Air Conditioning, FDAS.'),
        Column('description', 'Description', width=40),
        Column('estimated_duration', 'Duration (minutes)', kind='int', width=12, help='480 minutes is one work day.'),
        Column('estimated_cost', 'Estimated cost', kind='decimal', width=14),
        Column('max_daily_assignments', 'Max per technician per day', kind='int', width=12),
        Column('requires_site_inspection', 'Needs site inspection', kind='choice', choices=YES_NO, width=12),
        Column('deposit_policy', 'Deposit rule', kind='choice', choices=tuple(ServiceType.DEPOSIT_POLICY_CHOICES), width=22),
        Column('deposit_value', 'Deposit value', kind='decimal', width=12,
               help='A percentage or a PHP amount, depending on the deposit rule.'),
        Column('maintenance_service', 'Maintenance visit service', width=26,
               help='Name of an existing active service booked for maintenance visits. Empty for none.'),
        Column('is_active', 'Active', kind='choice', choices=YES_NO, width=8, help='No hides it from new requests.'),
        Column('display_order', 'Display order', kind='int', width=10),
        Column('color', 'Color', width=10, help='Hex color such as #2563eb.'),
        Column('procedures', 'Checklist steps', editable=False, width=40, help='Edited on the Services page.'),
        Column('required_equipment', 'Tools', editable=False, width=30, help='Edited on the Services page.'),
        Column('inspection_procedures', 'Inspection checks', editable=False, width=40, help='Edited on the Services page.'),
        Column('row_version', 'Row version', editable=False, width=14),
    )

    def queryset(self):
        return ServiceType.objects.select_related('maintenance_service').order_by('id')

    def find_by_natural_key(self, value):
        return ServiceType.objects.filter(name__iexact=str(value).strip()).first()

    def export_values(self, obj):
        values = {key: getattr(obj, key) for key in SERIALIZER_FIELDS}
        values.update(
            id=obj.pk,
            maintenance_service=obj.maintenance_service.name if obj.maintenance_service_id else '',
            procedures=_titles(obj.procedures),
            required_equipment='; '.join(
                f"{item.get('name')} x{item.get('quantity', 1)}" for item in (obj.required_equipment or []) if isinstance(item, dict)
            ),
            inspection_procedures=_titles(obj.inspection_procedures),
        )
        return values

    def comparable(self, key, value):
        if key in ('name', 'maintenance_service') and value:
            return str(value).strip().lower()
        if key in ('estimated_cost', 'deposit_value') and value is not None:
            return f'{float(value):.2f}'
        if key == 'color' and value:
            return str(value).strip().lower()
        return super().comparable(key, value)

    # ----------------------------------------------------------- checks

    def _maintenance_id(self, plan, own_pk=None):
        name = (plan.values.get('maintenance_service') or '').strip()
        if not name:
            return None
        found = ServiceType.objects.filter(name__iexact=name).first()
        if found is None:
            plan.errors.append(
                f'Maintenance visit service: "{name}" does not exist. Add it first (a new service in the same file '
                'can be linked by importing again).'
            )
            return None
        if own_pk and found.pk == own_pk:
            plan.errors.append('Maintenance visit service: a service cannot be its own maintenance visit.')
            return None
        return found.pk

    def _data(self, plan, keys, creating):
        data = {}
        for key in keys:
            value = plan.values.get(key)
            if value is None and key in ('category', 'description'):
                value = ''
            if value is None and creating and key in DEFAULTS_ON_CREATE:
                continue                  # keep the model default
            data[key] = value
        return data

    def _validate(self, plan, data, instance=None):
        serializer = ServiceTypeSerializer(instance, data=data, partial=True)
        if not serializer.is_valid():
            labels = {column.key: column.label for column in self.columns}
            plan.errors.extend(f'{labels.get(key, key)}: {flatten_errors(value)}' for key, value in serializer.errors.items())

    def check_create(self, plan, ctx):
        if not plan.values.get('name'):
            plan.errors.append('Name is required for a new service.')
            return
        data = self._data(plan, SERIALIZER_FIELDS, creating=True)
        if plan.values.get('maintenance_service'):
            data['maintenance_service'] = self._maintenance_id(plan)
        if not plan.errors:
            self._validate(plan, data)

    def check_update(self, plan, ctx):
        changed = {key for key, _, _ in plan.changes}
        labels = {column.key: column.label for column in self.columns}
        for key in NOT_BLANK:
            if key in changed and plan.values.get(key) in (None, ''):
                plan.errors.append(f'{labels[key]} cannot be empty.')
        if plan.errors:
            return
        data = self._data(plan, [key for key in SERIALIZER_FIELDS if key in changed], creating=False)
        if 'maintenance_service' in changed:
            data['maintenance_service'] = self._maintenance_id(plan, own_pk=plan.obj.pk)
        if not plan.errors and data:
            self._validate(plan, data, instance=plan.obj)

    # ----------------------------------------------------------- saving

    def save_create(self, plan, ctx):
        data = self._data(plan, SERIALIZER_FIELDS, creating=True)
        if plan.values.get('maintenance_service'):
            data['maintenance_service'] = self._maintenance_id(plan)
        serializer = ServiceTypeSerializer(data=data, context={'request': ctx['request']})
        serializer.is_valid(raise_exception=True)
        serializer.save()

    def save_update(self, plan, ctx):
        changed = {key for key, _, _ in plan.changes}
        data = self._data(plan, [key for key in SERIALIZER_FIELDS if key in changed], creating=False)
        if 'maintenance_service' in changed:
            data['maintenance_service'] = self._maintenance_id(plan, own_pk=plan.obj.pk)
        serializer = ServiceTypeSerializer(plan.obj, data=data, partial=True, context={'request': ctx['request']})
        serializer.is_valid(raise_exception=True)
        serializer.save()
