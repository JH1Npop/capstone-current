// @ts-check
import { test, expect } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { loadAuthStateFromBackend, runShell, seedAuthState } from './helpers';

// Excel round trip on Services (/admin/services) and Clients (/admin/user-management); server rules
// in backend/api/test_data_exchange.py. Client import is superadmin-only, like creating a client.

// edits: [keyColumn, keyValue, column, value]; rows: objects by column label.
const editWorkbook = (source, target, { edits = [], rows = [] }) => {
  const python = process.platform === 'win32' ? path.join(process.cwd(), 'venv', 'Scripts', 'python.exe') : 'python';
  const script = [
    'import json, sys',
    'from openpyxl import load_workbook',
    'source, target, spec = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])',
    'book = load_workbook(source)',
    'sheet = book["Data"]',
    'col = {cell.value: cell.column for cell in sheet[1]}',
    'for key_col, key, label, value in spec["edits"]:',
    '    row = next(r for r in range(2, sheet.max_row + 1) if sheet.cell(r, col[key_col]).value == key)',
    '    sheet.cell(row, col[label]).value = value',
    'last = max([r for r in range(2, sheet.max_row + 1) if sheet.cell(r, 1).value is not None] or [1])',
    'for offset, values in enumerate(spec["rows"], start=1):',
    '    for label, value in values.items():',
    '        sheet.cell(last + offset, col[label]).value = value',
    'book.save(target)',
  ].join('\n');
  execFileSync(python, ['-c', script, source, target, JSON.stringify({ edits, rows })], { encoding: 'utf8' });
};

const exportAndEdit = async (page, testInfo, name, changes) => {
  const downloadPromise = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export to Excel' }).click({ timeout: 30000 });
  const exported = testInfo.outputPath(`${name}-exported.xlsx`);
  const edited = testInfo.outputPath(`${name}-edited.xlsx`);
  await (await downloadPromise).saveAs(exported);
  editWorkbook(exported, edited, changes);
  return edited;
};

const importFile = async (page, label, file, expectedCounts) => {
  await page.getByRole('button', { name: 'Import from Excel' }).click();
  const dialog = page.getByRole('dialog', { name: `Import ${label} from Excel` });
  await dialog.locator('input[type="file"]').setInputFiles(file);
  await dialog.getByRole('button', { name: 'Check file' }).click();
  await expect(dialog.getByTestId('excel-import-counts')).toContainText(expectedCounts, { timeout: 30000 });
  await dialog.getByRole('button', { name: /^Import \d+ row\(s\)$/ }).click();
  await expect(dialog.getByRole('status')).toContainText('Imported:', { timeout: 30000 });
  await dialog.getByRole('button', { name: 'Close' }).last().click();
};

test.describe('Services and clients Excel import and export', () => {
  test.describe.configure({ timeout: 300000 });

  test('74 - services price change; superadmin adds a client; admins cannot import clients', async ({ browser }, testInfo) => {
    const stamp = Date.now();

    const adminContext = await browser.newContext({ acceptDownloads: true });
    try {
      const page = await adminContext.newPage();
      await seedAuthState(page, loadAuthStateFromBackend('admin_test'));
      await page.goto('/admin/services', { waitUntil: 'domcontentloaded' });
      const edited = await exportAndEdit(page, testInfo, 'services', {
        edits: [['Name', 'E2E Electrical Safety Check', 'Estimated cost', 2750]],
      });
      await importFile(page, 'Services', edited, '0 new · 1 changed');
      const cost = runShell('from services.models import ServiceType\nprint("COST", ServiceType.objects.get(name="E2E Electrical Safety Check").estimated_cost)');
      expect(cost).toMatch(/COST 2750\.00/);

      // A plain admin can export the client list but not import it.
      await page.goto('/admin/user-management?role=client', { waitUntil: 'domcontentloaded' });
      await expect(page.getByRole('button', { name: 'Export to Excel' })).toBeVisible({ timeout: 30000 });
      await expect(page.getByRole('button', { name: 'Import from Excel' })).toHaveCount(0);
    } finally {
      await adminContext.close();
    }

    const ownerContext = await browser.newContext({ acceptDownloads: true });
    try {
      const page = await ownerContext.newPage();
      await seedAuthState(page, loadAuthStateFromBackend('superadmin_test'));
      await page.goto('/admin/user-management?role=client', { waitUntil: 'domcontentloaded' });
      const email = `e2e.import.${stamp}@example.com`;
      const edited = await exportAndEdit(page, testInfo, 'clients', {
        rows: [{ Email: email, 'First name': 'Imported', 'Last name': 'Client', 'Mobile number': '09181234567', Address: 'Calamba, Laguna' }],
      });
      await importFile(page, 'Clients', edited, '1 new · 0 changed');
      const check = runShell([
        'from users.models import User',
        `u = User.objects.get(email="${email}")`,
        'print("CLIENT", u.role, u.status, u.email_verified, u.has_usable_password(), u.phone)',
      ].join('\n'));
      expect(check).toMatch(/CLIENT client active True False 09181234567/);
    } finally {
      await ownerContext.close();
    }
  });
});
