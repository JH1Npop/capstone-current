"""Excel import/export of inventory: every safety rule of api/data_exchange."""

import io
from decimal import Decimal
import zipfile

from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import load_workbook
from rest_framework import status
from rest_framework.test import APITestCase

from inventory.models import InventoryCategory, InventoryItem, InventoryTransaction
from users.models import ActivityLog, User, UserCapabilityGrant
from users.rbac import INVENTORY_MANAGE, INVENTORY_VIEW

EXPORT = '/api/data-exchange/inventory/export/'
PREVIEW = '/api/data-exchange/inventory/preview/'
APPLY = '/api/data-exchange/inventory/apply/'


def edit_workbook(raw, edits=(), new_rows=(), formulas=(), clear=False):
    """edits/formulas: (sku, column_label, value). new_rows: dicts by label. clear: drop exported rows."""
    workbook = load_workbook(io.BytesIO(raw))
    sheet = workbook['Data']
    headers = {cell.value: cell.column for cell in sheet[1]}
    if clear:
        sheet.delete_rows(2, sheet.max_row)

    def row_of(sku):
        for row in range(2, sheet.max_row + 1):
            if sheet.cell(row=row, column=headers['SKU']).value == sku:
                return row
        raise AssertionError(f'{sku} not in the export')

    for sku, label, value in edits:
        sheet.cell(row=row_of(sku), column=headers[label]).value = value
    for sku, label, formula in formulas:
        sheet.cell(row=row_of(sku), column=headers[label]).value = formula
    for values in new_rows:
        row = sheet.max_row + 1
        for label, value in values.items():
            sheet.cell(row=row, column=headers[label], value=value)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def upload(raw, name='inventory.xlsx'):
    return SimpleUploadedFile(name, raw, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


class InventoryExcelTests(APITestCase):
    def setUp(self):
        self.category = InventoryCategory.objects.create(name='Solar Equipment')
        self.panel = InventoryItem.objects.create(
            name='550 W Panel', sku='PV-550', category=self.category, quantity=10, minimum_stock=2,
            unit_price=Decimal('8500.00'), description='=1+1 is not a formula', supplier='0917 supplier',
        )
        self.manager = self._user('inv-manager', INVENTORY_MANAGE)
        self.client.force_authenticate(self.manager)

    def _user(self, username, capability=None, role='admin'):
        user = User.objects.create_user(username=username, password='pass', role=role)
        if capability:
            UserCapabilityGrant.objects.create(user=user, capability_code=capability)
        return user

    def _export(self):
        response = self.client.get(EXPORT)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content[:200])
        return response.content

    def _preview(self, raw, **extra):
        return self.client.post(PREVIEW, {'file': upload(raw), **extra}, format='multipart')

    def _apply(self, raw, file_hash=None, **extra):
        if file_hash is None:
            file_hash = self._preview(raw, **extra).data['file_hash']
        return self.client.post(APPLY, {'file': upload(raw), 'file_hash': file_hash, **extra}, format='multipart')

    def test_unchanged_export_imports_as_no_changes(self):
        response = self._preview(self._export())
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['counts']['unchanged'], InventoryItem.objects.count())
        self.assertEqual(response.data['counts']['error'], 0)
        self.assertEqual(response.data['counts']['update'], 0)
        self.assertFalse(response.data['can_apply'])

    def test_text_that_looks_like_a_formula_is_exported_as_text(self):
        raw = self._export()
        sheet_xml = zipfile.ZipFile(io.BytesIO(raw)).read('xl/worksheets/sheet1.xml').decode()
        self.assertNotIn('<f>', sheet_xml)

    def test_detail_change_updates_the_item(self):
        raw = edit_workbook(self._export(), edits=[('PV-550', 'Name', '550 W Mono Panel'), ('PV-550', 'Minimum stock', 4)])
        preview = self._preview(raw).data
        self.assertEqual(preview['counts']['update'], 1)
        self.assertFalse(preview['needs_reason'])
        response = self._apply(raw)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.panel.refresh_from_db()
        self.assertEqual((self.panel.name, self.panel.minimum_stock), ('550 W Mono Panel', 4))

    def test_quantity_change_needs_a_reason_and_goes_through_the_ledger(self):
        raw = edit_workbook(self._export(), edits=[('PV-550', 'Quantity on hand', 7)])
        preview = self._preview(raw).data
        self.assertTrue(preview['needs_reason'])

        refused = self._apply(raw)
        self.assertEqual(refused.status_code, status.HTTP_409_CONFLICT)
        self.panel.refresh_from_db()
        self.assertEqual(self.panel.quantity, 10)

        response = self._apply(raw, reason='Year-end stock count')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.panel.refresh_from_db()
        self.assertEqual(self.panel.quantity, 7)
        movement = InventoryTransaction.objects.filter(item=self.panel, notes__startswith='Excel import').get()
        self.assertEqual((movement.transaction_type, movement.quantity), ('adjustment', 7))
        self.assertEqual(movement.notes, 'Excel import: Year-end stock count')
        self.assertTrue(movement.reference_number.startswith('XLSX-'))
        self.assertEqual(movement.performed_by, self.manager)

    def test_new_row_creates_item_category_and_opening_balance(self):
        raw = edit_workbook(self._export(), new_rows=[{
            'SKU': 'bat-100', 'Name': 'Lithium Battery', 'Category': 'Batteries', 'Unit': 'piece',
            'Quantity on hand': 3, 'Type': 'Equipment', 'Unit price': '45,000.00',
        }])
        preview = self._preview(raw).data
        self.assertEqual(preview['counts']['create'], 1)
        self.assertIn('A new category "Batteries" will be created.', preview['rows'][0]['warnings'])
        response = self._apply(raw)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        item = InventoryItem.objects.get(sku='BAT-100')
        self.assertEqual((item.category.name, item.quantity, str(item.unit_price)), ('Batteries', 3, '45000.00'))
        self.assertTrue(item.transactions.filter(notes='Opening inventory balance', quantity=3).exists())

    def test_new_row_with_an_existing_sku_is_refused(self):
        raw = edit_workbook(self._export(), clear=True, new_rows=[{'SKU': 'pv-550', 'Name': 'Copy', 'Category': 'Solar Equipment', 'Unit': 'piece'}])
        preview = self._preview(raw).data
        self.assertEqual(preview['counts']['error'], 1)
        self.assertIn('already exists', preview['rows'][0]['errors'][0])

    def test_unknown_id_is_an_error_not_a_new_item(self):
        raw = edit_workbook(self._export(), edits=[('PV-550', 'ID', 99999)])
        preview = self._preview(raw).data
        self.assertEqual(preview['counts']['error'], 1)
        self.assertIn('does not exist', preview['rows'][0]['errors'][0])

    def test_blanking_a_required_number_is_an_error_not_a_silent_change(self):
        raw = edit_workbook(self._export(), edits=[('PV-550', 'Minimum stock', None), ('PV-550', 'Unit price', None)])
        preview = self._preview(raw).data
        self.assertEqual(preview['counts']['error'], 1)
        self.assertIn('Minimum stock cannot be empty.', preview['rows'][0]['errors'])

    def test_empty_rows_below_the_export_keep_text_as_text(self):
        sheet = load_workbook(io.BytesIO(self._export()))['Data']
        headers = {cell.value: cell.column for cell in sheet[1]}
        first_empty = InventoryItem.objects.count() + 2
        self.assertIsNone(sheet.cell(row=first_empty, column=headers['SKU']).value)
        self.assertEqual(sheet.cell(row=first_empty, column=headers['SKU']).number_format, '@')
        self.assertEqual(sheet.cell(row=first_empty, column=headers['Supplier contact']).number_format, '@')

    def test_record_changed_after_export_is_a_conflict(self):
        raw = edit_workbook(self._export(), edits=[('PV-550', 'Name', 'Edited in Excel')])
        InventoryItem.objects.filter(pk=self.panel.pk).update(name='Edited in the app')
        preview = self._preview(raw).data
        self.assertEqual(preview['counts']['conflict'], 1)
        self.assertFalse(preview['can_apply'])

    def test_quantity_below_reserved_is_refused(self):
        InventoryItem.objects.filter(pk=self.panel.pk).update(reserved_quantity=6)
        raw = edit_workbook(self._export(), edits=[('PV-550', 'Quantity on hand', 5)])
        preview = self._preview(raw).data
        self.assertEqual(preview['counts']['error'], 1)
        self.assertIn('reserved', preview['rows'][0]['errors'][0])

    def test_formula_cell_is_refused(self):
        raw = edit_workbook(self._export(), formulas=[('PV-550', 'Minimum stock', '=2+2')])
        preview = self._preview(raw).data
        self.assertEqual(preview['counts']['error'], 1)
        self.assertIn('formulas are not allowed', preview['rows'][0]['errors'][0])

    def test_one_bad_row_means_nothing_is_saved(self):
        raw = edit_workbook(self._export(), edits=[('PV-550', 'Name', 'Should not be saved')], new_rows=[
            {'SKU': 'X-1', 'Name': 'Bad number', 'Category': 'Solar Equipment', 'Unit': 'piece', 'Minimum stock': 'lots'},
        ])
        preview = self._preview(raw).data
        self.assertFalse(preview['can_apply'])
        response = self._apply(raw, file_hash=preview['file_hash'])
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.panel.refresh_from_db()
        self.assertEqual(self.panel.name, '550 W Panel')
        self.assertFalse(InventoryItem.objects.filter(sku='X-1').exists())

    def test_apply_refuses_a_file_that_was_not_previewed(self):
        raw = edit_workbook(self._export(), edits=[('PV-550', 'Name', 'Changed')])
        response = self._apply(raw, file_hash='0' * 64)
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.panel.refresh_from_db()
        self.assertEqual(self.panel.name, '550 W Panel')

    def test_rows_left_out_of_the_file_are_not_deleted(self):
        before = InventoryItem.objects.count()
        raw = edit_workbook(self._export(), clear=True, new_rows=[
            {'SKU': 'NEW-1', 'Name': 'New thing', 'Category': 'Solar Equipment', 'Unit': 'piece'},
        ])
        response = self._apply(raw)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(InventoryItem.objects.count(), before + 1)
        self.assertTrue(InventoryItem.objects.filter(pk=self.panel.pk).exists())

    def test_apply_writes_one_activity_log_entry(self):
        raw = edit_workbook(self._export(), edits=[('PV-550', 'Name', 'Logged change')])
        self._apply(raw)
        entry = ActivityLog.objects.filter(category='inventory', message__startswith='Excel import').get()
        self.assertEqual(entry.metadata['changed'], 1)

    def test_non_xlsx_and_macro_files_are_refused(self):
        csv = self.client.post(PREVIEW, {'file': SimpleUploadedFile('items.csv', b'a,b\n1,2')}, format='multipart')
        self.assertEqual(csv.status_code, status.HTTP_400_BAD_REQUEST)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('[Content_Types].xml', '<Types/>')
            archive.writestr('xl/vbaProject.bin', b'macro')
        macro = self.client.post(PREVIEW, {'file': upload(buffer.getvalue())}, format='multipart')
        self.assertEqual(macro.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('macros', macro.data['detail'])

    def test_permissions(self):
        raw = self._export()
        viewer = self._user('inv-viewer', INVENTORY_VIEW)
        self.client.force_authenticate(viewer)
        self.assertEqual(self.client.get(EXPORT).status_code, status.HTTP_200_OK)
        self.assertEqual(self._preview(raw).status_code, status.HTTP_403_FORBIDDEN)

        technician = self._user('inv-tech', INVENTORY_VIEW, role='technician')
        self.client.force_authenticate(technician)
        self.assertEqual(self.client.get(EXPORT).status_code, status.HTTP_403_FORBIDDEN)

        client = self._user('inv-client', role='client')
        self.client.force_authenticate(client)
        self.assertEqual(self.client.get(EXPORT).status_code, status.HTTP_403_FORBIDDEN)

        self.client.force_authenticate(None)
        self.assertIn(self.client.get(EXPORT).status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    def test_unknown_dataset_is_not_found(self):
        self.assertEqual(self.client.get('/api/data-exchange/nothing/export/').status_code, status.HTTP_404_NOT_FOUND)
