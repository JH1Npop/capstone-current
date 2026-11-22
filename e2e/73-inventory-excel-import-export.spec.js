// @ts-check
import { test, expect } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { loadAuthStateFromBackend, runShell, seedAuthState } from './helpers';

// Excel round trip on Inventory (server rules: backend/api/test_data_exchange.py): export the
// list, change a stock count and add an item in the file, check the preview, import with a
// reason. The count is saved as a ledger adjustment, never written directly. A view-only
// administrator can export but cannot import.

const editWorkbook = (source, target, stamp) => {
  const python = process.platform === 'win32' ? path.join(process.cwd(), 'venv', 'Scripts', 'python.exe') : 'python';
  const script = [
    'import sys',
    'from openpyxl import load_workbook',
    'source, target, stamp = sys.argv[1:4]',
    'book = load_workbook(source)',
    'sheet = book["Data"]',
    'col = {cell.value: cell.column for cell in sheet[1]}',
    'row = next(r for r in range(2, sheet.max_row + 1) if sheet.cell(r, col["SKU"]).value == "E2E-RETURN-01")',
    'sheet.cell(row, col["Quantity on hand"]).value = 9',
    'new = sheet.max_row + 1',
    'for label, value in {"SKU": f"E2E-XLSX-{stamp}", "Name": "E2E Excel Breaker", "Category": "E2E Field Equipment", "Unit": "piece", "Quantity on hand": 4}.items():',
    '    sheet.cell(new, col[label]).value = value',
    'book.save(target)',
  ].join('\n');
  execFileSync(python, ['-c', script, source, target, String(stamp)], { encoding: 'utf8' });
};

test.describe('Inventory Excel import and export', () => {
  test.describe.configure({ timeout: 300000 });

  test('73 - export, edit, preview and import; view-only admins cannot import', async ({ browser }, testInfo) => {
    const stamp = Date.now();
    const adminAuth = loadAuthStateFromBackend('admin_test');
    const context = await browser.newContext({ acceptDownloads: true });
    try {
      const page = await context.newPage();
      await seedAuthState(page, adminAuth);
      await page.goto('/admin/inventory', { waitUntil: 'domcontentloaded' });

      const downloadPromise = page.waitForEvent('download');
      await page.getByRole('button', { name: 'Export to Excel' }).click({ timeout: 30000 });
      const download = await downloadPromise;
      expect(download.suggestedFilename()).toMatch(/^afn-inventory-\d{4}-\d{2}-\d{2}\.xlsx$/);
      const exported = testInfo.outputPath('exported.xlsx');
      const edited = testInfo.outputPath('edited.xlsx');
      await download.saveAs(exported);
      editWorkbook(exported, edited, stamp);

      await page.getByRole('button', { name: 'Import from Excel' }).click();
      const dialog = page.getByRole('dialog', { name: /Import Inventory items from Excel/ });
      await dialog.locator('input[type="file"]').setInputFiles(edited);
      await dialog.getByRole('button', { name: 'Check file' }).click();
      await expect(dialog.getByTestId('excel-import-counts')).toContainText('1 new · 1 changed', { timeout: 30000 });
      await expect(dialog).toContainText('E2E-RETURN-01');
      await expect(dialog).toContainText(`E2E-XLSX-${stamp}`);

      // A stock count change needs a reason before the import button works.
      const importButton = dialog.getByRole('button', { name: 'Import 2 row(s)' });
      await expect(importButton).toBeDisabled();
      await dialog.getByLabel('Reason for the stock changes').fill('E2E cycle count');
      await importButton.click();
      await expect(dialog.getByRole('status')).toContainText('Imported: 1 new, 1 changed', { timeout: 30000 });

      const check = runShell([
        'from inventory.models import InventoryItem, InventoryTransaction',
        'kit = InventoryItem.objects.get(sku="E2E-RETURN-01")',
        'move = InventoryTransaction.objects.filter(item=kit, notes="Excel import: E2E cycle count").get()',
        `new = InventoryItem.objects.get(sku="E2E-XLSX-${stamp}")`,
        'print("RESULT", kit.quantity, move.transaction_type, move.quantity, new.quantity, new.category.name.replace(" ", "_"))',
      ].join('\n'));
      expect(check).toMatch(/RESULT 9 adjustment 9 4 E2E_Field_Equipment/);

      await dialog.getByRole('button', { name: 'Close' }).last().click();
      await expect(page.getByText(`E2E Excel Breaker`).first()).toBeVisible({ timeout: 30000 });
    } finally {
      await context.close();
    }

    const viewerContext = await browser.newContext();
    try {
      const page = await viewerContext.newPage();
      await seedAuthState(page, loadAuthStateFromBackend('inventory_viewer_test'));
      await page.goto('/admin/inventory', { waitUntil: 'domcontentloaded' });
      await expect(page.getByRole('button', { name: 'Export to Excel' })).toBeVisible({ timeout: 30000 });
      await expect(page.getByRole('button', { name: 'Import from Excel' })).toHaveCount(0);
    } finally {
      await viewerContext.close();
    }
  });
});
