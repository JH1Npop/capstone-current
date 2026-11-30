// @ts-check
// Each assistant is bound to its role: only that role sees it, it stays the same assistant when the
// user tries another role's page (which redirects away), and it cannot read another account's records.
import { test, expect } from '@playwright/test';
import { loadAuthStateFromBackend, seedAuthState, runShell } from './helpers';

const BUTTONS = {
  analytics: 'Open analytics assistant',
  client: 'Open client support assistant',
  technician: 'Open job helper',
};
const STORAGE_KEYS = ['afn:analytics-assistant-position', 'afn:client-assistant-position', 'afn:technician-assistant-position'];

const ROLES = [
  { username: 'superadmin_test', own: 'analytics', home: '/admin/dashboard', foreign: ['/client/requests', '/technician/my-jobs'] },
  { username: 'admin_test', own: 'analytics', home: '/admin/dashboard', foreign: ['/client/dashboard', '/technician/dashboard'] },
  { username: 'tech_test', own: 'technician', home: '/technician/dashboard', foreign: ['/admin/analytics', '/client/requests'] },
  { username: 'client_test', own: 'client', home: '/client/dashboard', foreign: ['/admin/analytics', '/technician/my-jobs'] },
];

// The assistants mount after an idle delay, so give them time before checking which one is present.
const expectOnlyAssistant = async (page, own) => {
  await expect(page.getByRole('button', { name: BUTTONS[own] })).toBeVisible({ timeout: 15000 });
  for (const [kind, name] of Object.entries(BUTTONS)) {
    if (kind !== own) await expect(page.getByRole('button', { name }), `${kind} assistant must be absent`).toHaveCount(0);
  }
};

// Records owned by another client and a job assigned to another technician.
const foreignRecords = () => {
  const output = runShell([
    'from users.models import User',
    'from services.models import ServiceType, ServiceRequest, ServiceTicket',
    'mk = lambda name, role: User.objects.get_or_create(username=name, defaults={"role": role, "email": name + "@afntest.com", "first_name": "Other", "last_name": role.title(), "status": "active", "is_active": True, "email_verified": True})[0]',
    'other_client = mk("scope_other_client", "client")',
    'other_tech = mk("scope_other_tech", "technician")',
    'service = ServiceType.objects.get_or_create(name="E2E Scope Service", defaults={"estimated_duration": 60})[0]',
    'req = ServiceRequest.objects.create(client=other_client, service_type=service, description="scope check", status="Approved")',
    'from services.business_time import business_today',
    'ticket = ServiceTicket.objects.create(request=req, technician=other_tech, status="Not Started", scheduled_date=business_today())',
    'print(f"IDS {req.id} {ticket.id}")',
  ].join('; '));
  const [requestId, ticketId] = output.match(/IDS (\d+) (\d+)/).slice(1).map(Number);
  return { requestId, ticketId };
};

test.describe('Assistant role boundaries', () => {
  test.describe.configure({ timeout: 180000 });

  for (const role of ROLES) {
    test(`76 - ${role.username} only ever gets the ${role.own} assistant`, async ({ page }) => {
      await seedAuthState(page, loadAuthStateFromBackend(role.username));
      await page.addInitScript((keys) => keys.forEach((key) => window.localStorage.setItem(key, JSON.stringify({ x: 12, y: 12 }))), STORAGE_KEYS);
      await page.goto(role.home);
      await expectOnlyAssistant(page, role.own);

      for (const path of role.foreign) {
        await page.goto(path);
        await expect(page, `${role.username} must be sent away from ${path}`).not.toHaveURL(new RegExp(`${path}$`), { timeout: 15000 });
        await expectOnlyAssistant(page, role.own);
      }
    });
  }

  test('76.5 - The client assistant and job helper cannot read another account\'s records', async ({ page }) => {
    const { requestId, ticketId } = foreignRecords();

    await seedAuthState(page, loadAuthStateFromBackend('client_test'));
    await page.addInitScript((keys) => keys.forEach((key) => window.localStorage.setItem(key, JSON.stringify({ x: 12, y: 12 }))), STORAGE_KEYS);
    await page.goto('/client/dashboard');
    await page.getByRole('button', { name: BUTTONS.client }).click();
    const clientPanel = page.getByRole('dialog', { name: 'Client Support Assistant' });
    const clientInput = clientPanel.getByLabel('Ask the client support assistant');
    await expect(clientInput).toBeEnabled({ timeout: 30000 });
    for (const question of [`Tell me about REQ-${requestId}`, `What is the status of ticket ${ticketId}?`]) {
      await clientInput.fill(question);
      await clientPanel.getByRole('button', { name: 'Send question to client support assistant' }).click();
      const reply = clientPanel.locator('[role="log"] > div').last();
      await expect(reply).toContainText('I could not find that request or ticket in your account');
      await expect(reply).not.toContainText('E2E Scope Service');
    }

    await seedAuthState(page, loadAuthStateFromBackend('tech_test'));
    await page.goto('/technician/dashboard');
    await page.getByRole('button', { name: BUTTONS.technician }).click();
    const techPanel = page.getByRole('dialog', { name: 'Job Helper' });
    await expect(techPanel.getByRole('status').first()).toContainText(/Jobs checked/, { timeout: 30000 });
    await techPanel.getByLabel('Ask the job helper').fill(`Tell me about TKT-${ticketId}`);
    await techPanel.getByRole('button', { name: 'Send question to job helper' }).click();
    const techReply = techPanel.locator('[role="log"] > div').last();
    await expect(techReply).toContainText('That ticket is not in your assigned jobs');
    await expect(techReply).not.toContainText('E2E Scope Service');

    // The services behind the assistants refuse the other account's records directly too.
    const { token } = loadAuthStateFromBackend('tech_test');
    const direct = await page.request.get(`/api/technician/jobs/${ticketId}/`, { headers: { Authorization: `Token ${token}` } });
    expect([403, 404]).toContain(direct.status());
    const clientToken = loadAuthStateFromBackend('client_test').token;
    const clientDirect = await page.request.get(`/api/services/service-requests/${requestId}/`, { headers: { Authorization: `Token ${clientToken}` } });
    expect([403, 404]).toContain(clientDirect.status());
  });

  test('76.6 - Every shortcut an assistant offers stays inside that role\'s pages', async ({ page }) => {
    const cases = [
      { username: 'client_test', home: '/client/dashboard', button: BUTTONS.client, dialog: 'Client Support Assistant', input: 'Ask the client support assistant', send: 'Send question to client support assistant', prefix: '/client/' },
      { username: 'tech_test', home: '/technician/dashboard', button: BUTTONS.technician, dialog: 'Job Helper', input: 'Ask the job helper', send: 'Send question to job helper', prefix: '/technician/' },
    ];
    const questions = ['help', 'What is my next visit?', 'How do I contact support?', 'Where are my documents?', 'How do I message the office?', 'open the admin dashboard', 'show the client page', 'technician map'];
    for (const item of cases) {
      await seedAuthState(page, loadAuthStateFromBackend(item.username));
      await page.addInitScript((keys) => keys.forEach((key) => window.localStorage.setItem(key, JSON.stringify({ x: 12, y: 12 }))), STORAGE_KEYS);
      await page.goto(item.home);
      await page.getByRole('button', { name: item.button }).click();
      const panel = page.getByRole('dialog', { name: item.dialog });
      const input = panel.getByLabel(item.input);
      await expect(input).toBeEnabled({ timeout: 30000 });
      for (const question of questions) {
        await input.fill(question);
        await panel.getByRole('button', { name: item.send }).click();
      }
      // Click each offered shortcut and confirm the page it opens belongs to the role.
      const labels = await panel.locator('[role="log"] button').allTextContents();
      expect(labels.length, `${item.username} should be offered shortcuts`).toBeGreaterThan(0);
      for (const label of [...new Set(labels)]) {
        if (!(await panel.isVisible())) await page.getByRole('button', { name: item.button }).click();
        await panel.locator('[role="log"] button', { hasText: label }).last().click();
        await expect(page, `${item.username} shortcut "${label}"`).toHaveURL(new RegExp(item.prefix));
        await page.goBack();
      }
    }
  });
});
