"""Inventory items in Excel.

Item details are checked and saved by the same ``InventoryItemSerializer`` the
Inventory page uses. Stock is never written directly: a new item gets its
opening balance from that serializer, and a changed "Quantity on hand" becomes
a stock adjustment in the ledger with the reason typed at import.
"""

from inventory.models import InventoryCategory, InventoryItem
from inventory.serializers import InventoryCategorySerializer, InventoryItemSerializer, InventoryTransactionSerializer
from users.rbac import INVENTORY_MANAGE_CAPABILITIES, INVENTORY_VIEW_CAPABILITIES

from .engine import Dataset, flatten_errors
from .workbook import Column

DERIVED_STATUSES = ('available', 'out_of_stock')
STATUS_CHOICES = tuple(InventoryItem.STATUS_CHOICES)
SETTABLE_STATUSES = ('available', 'in_use', 'maintenance', 'retired')

# Item fields saved through the item serializer (quantity and category are handled separately).
DETAIL_FIELDS = (
    'sku', 'name', 'item_type', 'brand', 'model', 'size', 'capacity', 'unit_of_measurement',
    'minimum_stock', 'unit_price', 'status', 'warehouse_location', 'supplier', 'supplier_contact',
    'purchase_date', 'warranty_expiry', 'description', 'notes',
)
TEXT_DEFAULT_BLANK = ('brand', 'model', 'size', 'capacity')


class InventoryDataset(Dataset):
    name = 'inventory'
    label = 'Inventory items'
    natural_key = 'sku'
    activity_category = 'inventory'
    reason_label = 'Reason for the stock changes'
    view_capabilities = INVENTORY_VIEW_CAPABILITIES
    manage_capabilities = INVENTORY_MANAGE_CAPABILITIES

    columns = (
        Column('id', 'ID', kind='int', editable=False, width=8, help='Leave empty for a new item.'),
        Column('sku', 'SKU', required=True, width=16, help='Unique item code.'),
        Column('name', 'Name', required=True, width=30),
        Column('category', 'Category', required=True, width=20, help='Category name. A new name creates the category.'),
        Column('item_type', 'Type', kind='choice', choices=tuple(InventoryItem.ITEM_TYPES), width=14),
        Column('brand', 'Brand', width=14),
        Column('model', 'Model', width=14),
        Column('size', 'Size', width=10),
        Column('capacity', 'Capacity', width=12),
        Column('unit_of_measurement', 'Unit', required=True, width=10, help='For example piece, meter, set, roll.'),
        Column('quantity', 'Quantity on hand', kind='int', width=12,
               help='Physical count. A change is saved as a stock adjustment with your reason.'),
        Column('reserved_quantity', 'Reserved', kind='int', editable=False, width=10),
        Column('available_quantity', 'Available', kind='int', editable=False, width=10),
        Column('minimum_stock', 'Minimum stock', kind='int', width=12),
        Column('unit_price', 'Unit price', kind='decimal', width=12),
        Column('status', 'Status', kind='choice', choices=STATUS_CHOICES, width=16,
               help='Available and Out of Stock follow the stock count. Reserved is set by the system.'),
        Column('warehouse_location', 'Location', width=14),
        Column('supplier', 'Supplier', width=18),
        Column('supplier_contact', 'Supplier contact', width=18),
        Column('purchase_date', 'Purchase date', kind='date', width=13),
        Column('warranty_expiry', 'Warranty expiry', kind='date', width=13),
        Column('description', 'Description', width=30),
        Column('notes', 'Notes', width=30),
        Column('row_version', 'Row version', editable=False, width=14),
    )

    def queryset(self):
        return InventoryItem.objects.select_related('category').order_by('id')

    def find_by_natural_key(self, value):
        return InventoryItem.objects.filter(sku__iexact=str(value).strip()).first()

    def export_values(self, obj):
        values = {key: getattr(obj, key) for key in DETAIL_FIELDS}
        values.update(
            id=obj.pk,
            category=obj.category.name if obj.category_id else '',
            quantity=obj.quantity,
            reserved_quantity=obj.reserved_quantity,
            available_quantity=obj.available_quantity,
        )
        return values

    def comparable(self, key, value):
        if key == 'status' and value in DERIVED_STATUSES:
            return 'available'           # follows the stock count, not a real change
        if key in ('sku',) and value:
            return str(value).strip().upper()
        if key == 'category' and value:
            return str(value).strip().lower()
        if key in ('unit_price',) and value is not None:
            return f'{float(value):.2f}'
        return super().comparable(key, value)

    # ----------------------------------------------------------- checks

    def _category(self, name, ctx, plan):
        name = (name or '').strip()
        found = InventoryCategory.objects.filter(name__iexact=name).first()
        if found:
            return found
        serializer = InventoryCategorySerializer(data={'name': name})
        if not serializer.is_valid():
            plan.errors.append(f'Category: {flatten_errors(serializer.errors)}')
            return None
        new_names = ctx.setdefault('new_categories', set())
        if name.lower() not in new_names:
            new_names.add(name.lower())
            plan.warnings.append(f'A new category "{name}" will be created.')
        return None

    def _item_data(self, plan, keys):
        data = {}
        for key in keys:
            value = plan.values.get(key)
            if value is None and key in TEXT_DEFAULT_BLANK:
                value = ''
            if value is None and key in ('minimum_stock', 'unit_price', 'item_type'):
                continue                  # keep the model default
            data[key] = value
        if data.get('status') in DERIVED_STATUSES:
            data['status'] = 'available'  # the model turns it into Out of Stock when there is none
        return data

    def _validate_item(self, plan, data, instance=None):
        probe = dict(data)
        probe.pop('category', None)
        serializer = InventoryItemSerializer(instance, data=probe, partial=True)
        if not serializer.is_valid():
            plan.errors.extend(self._labelled(serializer.errors))

    def _labelled(self, errors):
        labels = {column.key: column.label for column in self.columns}
        return [f'{labels.get(key, key)}: {flatten_errors(value)}' for key, value in errors.items()]

    def check_create(self, plan, ctx):
        for column in self.columns:
            if column.required and plan.values.get(column.key) in (None, ''):
                plan.errors.append(f'{column.label} is required for a new item.')
        if plan.errors:
            return
        self._category(plan.values.get('category'), ctx, plan)
        status_value = plan.values.get('status')
        if status_value == 'reserved':
            plan.errors.append('Status: Reserved is set by the system.')
        elif status_value and status_value not in DERIVED_STATUSES:
            plan.warnings.append('New items start as Available. Change the status after import if needed.')
        quantity = plan.values.get('quantity') or 0
        if quantity < 0:
            plan.errors.append('Quantity on hand cannot be negative.')
        data = self._item_data(plan, DETAIL_FIELDS)
        data.pop('status', None)
        self._validate_item(plan, data)

    def check_update(self, plan, ctx):
        changed = {key for key, _, _ in plan.changes}
        item = plan.obj
        if 'category' in changed:
            if not plan.values.get('category'):
                plan.errors.append('Category cannot be empty.')
            else:
                self._category(plan.values.get('category'), ctx, plan)
        if 'quantity' in changed:
            new_quantity = plan.values.get('quantity')
            if new_quantity is None:
                plan.errors.append('Quantity on hand cannot be empty for an existing item.')
            elif new_quantity < 0:
                plan.errors.append('Quantity on hand cannot be negative.')
            elif new_quantity < item.reserved_quantity:
                plan.errors.append(
                    f'Quantity on hand cannot go below the {item.reserved_quantity} unit(s) reserved for jobs.'
                )
            else:
                plan.needs_reason = True
        if plan.values.get('status') == 'reserved' and 'status' in changed:
            plan.errors.append('Status: Reserved is set by the system.')
        detail_keys = [key for key in DETAIL_FIELDS if key in changed]
        for key in ('sku', 'name', 'unit_of_measurement', 'item_type', 'minimum_stock', 'unit_price', 'status'):
            if key in changed and plan.values.get(key) in (None, ''):
                plan.errors.append(f'{self._column(key).label} cannot be empty.')
        if detail_keys and not plan.errors:
            self._validate_item(plan, self._item_data(plan, detail_keys), instance=item)

    def _column(self, key):
        return next(column for column in self.columns if column.key == key)

    # ----------------------------------------------------------- saving

    def _category_id(self, name, ctx):
        name = name.strip()
        found = InventoryCategory.objects.filter(name__iexact=name).first()
        if found:
            return found.pk
        serializer = InventoryCategorySerializer(data={'name': name})
        serializer.is_valid(raise_exception=True)
        return serializer.save().pk

    def save_create(self, plan, ctx):
        data = self._item_data(plan, DETAIL_FIELDS)
        data.pop('status', None)
        data['category'] = self._category_id(plan.values['category'], ctx)
        data['quantity'] = plan.values.get('quantity') or 0
        serializer = InventoryItemSerializer(data=data, context={'request': ctx['request']})
        serializer.is_valid(raise_exception=True)
        serializer.save()

    def save_update(self, plan, ctx):
        changed = {key for key, _, _ in plan.changes}
        item = InventoryItem.objects.select_for_update().get(pk=plan.obj.pk)
        data = self._item_data(plan, [key for key in DETAIL_FIELDS if key in changed])
        if 'category' in changed:
            data['category'] = self._category_id(plan.values['category'], ctx)
        if data:
            serializer = InventoryItemSerializer(item, data=data, partial=True, context={'request': ctx['request']})
            serializer.is_valid(raise_exception=True)
            serializer.save()
        if 'quantity' in changed:
            movement = InventoryTransactionSerializer(data={
                'item': item.pk,
                'transaction_type': 'adjustment',
                'quantity': plan.values['quantity'],
                'reference_number': ctx['reference'],
                'notes': f"Excel import: {ctx['reason'].strip()}",
            })
            movement.is_valid(raise_exception=True)
            movement.save(performed_by=ctx['request'].user)
