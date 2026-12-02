// @ts-check
import { test, expect } from '@playwright/test';
import { loadAuthStateFromBackend, seedAuthState } from './helpers';

// A request with two services: the Dispatch Board equipment plan is filled from both services'
// standard equipment, an item both services need becomes one row with the quantities added,
// and each row says which service it is for ("Added by hand" for an extra item).

const list = (payload) => (Array.isArray(payload) ? payload : payload?.results || []);
const localKey = (date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
const ticketCode = (id) => `TKT-${String(id).padStart(4, '0')}`;

const apiAs = (request, auth) => {
  const headers = { Authorization: `Token ${auth.token}` };
  const call = async (method, path, data) => {
    const response = await request[method](path, data === undefined ? { headers } : { headers, data });
    const body = await response.json().catch(() => ({}));
    expect(response.ok(), `${method.toUpperCase()} ${path}: ${response.status()} ${JSON.stringify(body)}`).toBeTruthy();
    return body;
  };
  return { get: (path) => call('get', path), post: (path, data) => call('post', path, data ?? {}) };
};

test.describe('Dispatch Board equipment for several services', () => {
  test.describe.configure({ timeout: 300000 });

  test('77 - plan is filled from every service and each row names its service', async ({ page, request }) => {
    const admin = apiAs(request, loadAuthStateFromBackend('superadmin_test'));
    const stamp = Date.now();

    const makeService = (name) => admin.post('/api/admin/services/', {
      name, description: 'Multi-service equipment check.', estimated_duration: 60, estimated_cost: 1000,
      max_daily_assignments: 9, is_active: true, requires_site_inspection: false,
      procedures: [{ step: 1, title: 'Work', description: 'Work.', requires_photo: false }],
      inspection_procedures: [], deposit_policy: 'none', deposit_value: 0,
    });
    const aircon = await makeService(`E2E Aircon ${stamp}`);
    const wiring = await makeService(`E2E Wiring ${stamp}`);

    const category = list(await admin.get('/api/inventory/items/'))[0]?.category;
    const makeItem = (name) => admin.post('/api/inventory/items/', {
      name, sku: `E2E-MS-${name.replace(/\W+/g, '-').toUpperCase()}-${stamp}`, category,
      item_type: 'part', quantity: 50, minimum_stock: 0, unit: 'pcs',
    });
    const bracket = await makeItem(`Bracket ${stamp}`);
    const breaker = await makeItem(`Breaker ${stamp}`);
    const wire = await makeItem(`Wire ${stamp}`);
    const require = (service, item, quantity) => admin.post('/api/inventory/service-type-requirements/', {
      service_type: service.id, item: item.id, quantity, auto_reserve: true,
    });
    await require(aircon, bracket, 1);
    await require(aircon, wire, 2);
    await require(wiring, breaker, 1);
    await require(wiring, wire, 3);

    let created;
    for (let offset = 61; offset < 90 && !created; offset += 1) {
      const response = await request.post('/api/services/service-requests/', {
        headers: { Authorization: `Token ${loadAuthStateFromBackend('client_test').token}` },
        data: {
          service_type: aircon.id, service_types: [aircon.id, wiring.id],
          description: `E2E multi-service ${stamp}`, priority: 'Normal',
          location_address: 'Multi Street, Brgy. Pulo', location_city: 'Cabuyao', location_province: 'Laguna',
          preferred_date: localKey(new Date(Date.now() + offset * 86400000)), latitude: '14.2786', longitude: '121.125',
        },
      });
      if (response.ok()) created = await response.json();
    }
    expect(created, 'a request with two services was created').toBeTruthy();
    await admin.post(`/api/services/service-requests/${created.id}/approve/`);
    const ticket = list(await admin.get(`/api/services/service-tickets/?request=${created.id}`))
      .find((entry) => Number(entry.request) === Number(created.id) || Number(entry.request_id) === Number(created.id));

    await page.addInitScript(() => {
      window.localStorage.setItem('afn:analytics-assistant-position', JSON.stringify({ x: 12, y: 12 }));
    });
    await seedAuthState(page, loadAuthStateFromBackend('superadmin_test'));
    await page.goto('/admin/dispatch-board');
    const ready = page.getByRole('button', { name: new RegExp(`^${ticketCode(ticket.id)}\\b`) });
    await expect(ready).toBeVisible({ timeout: 30000 });
    await ready.click();

    await expect(page.getByText(/Pre-filled from the standard equipment of 2 services/)).toBeVisible();
    const items = page.getByLabel('Inventory item');
    await expect(items).toHaveCount(3);
    const rows = page.locator('li').filter({ has: page.getByLabel('Inventory item') });
    const rowFor = async (item) => {
      const count = await rows.count();
      for (let index = 0; index < count; index += 1) {
        const row = rows.nth(index);
        if (Number(await row.getByLabel('Inventory item').inputValue()) === Number(item.id)) return row;
      }
      throw new Error(`No row for ${item.name}`);
    };
    const wireRow = await rowFor(wire);
    await expect(wireRow.getByLabel('Quantity')).toHaveValue('5');
    await expect(wireRow).toContainText(`For ${aircon.name} + ${wiring.name}`);
    await expect(await rowFor(bracket)).toContainText(`For ${aircon.name}`);
    await expect(await rowFor(breaker)).toContainText(`For ${wiring.name}`);

    await page.getByRole('button', { name: 'Add item' }).click();
    await expect(items).toHaveCount(4);
    await expect(rows.nth(3)).toContainText('Added by hand');
  });
});
