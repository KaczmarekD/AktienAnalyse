import AxeBuilder from '@axe-core/playwright';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';

import { settled } from './settled';

// Depotberichte im echten Browser (D7.6b, Abnahme von D7.6): Ein Nutzer mit Mail-Adresse legt ein
// Abo an, sieht die Vorschau abgeschottet im iframe, fordert „Jetzt senden“ an, die Mail kommt in
// Mailpit an, und das Archiv zeigt den Bericht. Den Nutzer legt der Admin mit Adresse an; die
// Kette läuft echt: web-api (Slot, Outbox in identity), portfolio (Bausteine), notification
// (Mail an Mailpit, Archiv). Nur im Wegwerf-Stack mit Mailpit (docker/e2e.sh).

interface MailpitMessage {
  ID: string;
  Subject: string;
  To: { Address: string }[];
}

/** Befunde von axe der Stufen „serious“ und „critical“; die Mail im iframe ist nicht Teil des UI. */
async function seriousViolations(page: Page): Promise<string[]> {
  await settled(page);
  const result = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .exclude('iframe')
    .analyze();
  return result.violations
    .filter((violation) => violation.impact === 'serious' || violation.impact === 'critical')
    .map(
      (violation) =>
        `${violation.id}: ${violation.nodes.map((n) => n.target.join(' ')).join(', ')}`,
    );
}

/**
 * Wartet, bis der Dialog fertig eingeblendet ist. Mitten in der Animation ist der Text noch halb
 * durchsichtig, und axe meldet zu wenig Kontrast (Klassen von MatDialogContainer).
 */
async function dialogOpened(page: Page): Promise<void> {
  await expect(
    page.locator('mat-dialog-container.mdc-dialog--open:not(.mdc-dialog--opening)'),
  ).toHaveCount(1);
}

function collectErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on('console', (message) => {
    if (message.type() === 'error') {
      errors.push(message.text());
    }
  });
  page.on('pageerror', (error) => errors.push(error.message));
  return errors;
}

/** Ein Konto mit Mail-Adresse und eigenem Passwort; angemeldet über die API des Kontexts. */
async function userWithMail(admin: APIRequestContext, api: APIRequestContext, email: string) {
  const username = email.split('@')[0];
  const oneTime = 'Einmal-Kiefer-Wolke-Rhein-42';
  const password = 'Berichte-Nutzer-Birke-Main-77';
  const created = await admin.post('/api/v1/admin/users', {
    data: {
      username,
      one_time_password: oneTime,
      role: 'user',
      email,
      // MFA-16: Der Admin des E2E-Stacks hat keinen Schlüssel, sein Passwort genügt
      confirmation: { password: process.env['E2E_PASSWORD'] },
    },
  });
  expect(created.status(), 'Konto anlegen').toBe(201);
  expect(
    (await api.post('/api/v1/auth/login', { data: { username, password: oneTime } })).status(),
  ).toBe(204);
  const changed = await api.put('/api/v1/me/password', {
    data: { current_password: oneTime, new_password: password },
  });
  expect(changed.status(), 'eigenes Passwort').toBe(204);
}

/** Betreffe der Mails an diese Adresse in Mailpit. */
async function subjectsTo(api: APIRequestContext, email: string): Promise<string[]> {
  const response = await api.get(`${process.env['E2E_MAILPIT_URL']}/api/v1/messages?limit=50`);
  expect(response.ok(), 'Mailpit').toBe(true);
  const { messages } = (await response.json()) as { messages: MailpitMessage[] };
  return messages
    .filter((message) => message.To.some((to) => to.Address === email))
    .map((message) => message.Subject);
}

test('ein Abo: Vorschau, Jetzt senden, Mail in Mailpit, Archiv', async ({
  page,
  browser,
  baseURL,
}) => {
  test.skip(!process.env['E2E_USERNAME'], 'braucht die Anmeldung des E2E-Stacks');
  test.skip(!process.env['E2E_MAILPIT_URL'], 'braucht Mailpit (docker/e2e.sh)');
  // Die Mail läuft über drei Dienste; Puffer für eine langsame CI
  test.setTimeout(180_000);
  const stamp = Date.now();
  const email = `berichte-${stamp}@example.org`;
  const depotName = `Bericht-Depot ${stamp}`;

  const context = await browser.newContext({
    baseURL,
    locale: 'de-DE',
    timezoneId: 'Europe/Berlin',
  });
  const api = context.request;
  await userWithMail(page.request, api, email);
  const created = await api.post('/api/v1/depots', { data: { name: depotName } });
  expect(created.status(), 'Depot anlegen').toBe(201);

  const user = await context.newPage();
  const errors = collectErrors(user);
  await user.goto('/reports');
  await expect(user.getByRole('heading', { level: 1 })).toHaveText(/Berichte/);
  await expect(user.locator('app-state').first()).toContainText('Noch kein Abo.');
  await expect(user.locator('[data-archive]')).toContainText('Noch kein Bericht verschickt.');

  // Abo anlegen: täglich, Bausteine wie vorgeschlagen, alle eigenen Depots
  await user.locator('button[data-action="create"]').click();
  const dialog = user.locator('mat-dialog-container');
  await dialog.locator('[data-field="kind"]').selectOption('daily');
  await dialogOpened(user);
  expect(await seriousViolations(user), 'axe im Dialog „Neues Abo“').toEqual([]);
  await dialog.locator('button[data-action="save"]').click();
  await expect(dialog).toHaveCount(0);
  const card = user.locator('[data-subscription]');
  await expect(card).toHaveCount(1);
  await expect(card).toContainText('täglich Mo bis Fr um 07:00');
  await expect(card).toContainText('aktiv');
  await expect(card).toContainText('alle eigenen');
  await expect(card).toContainText(email);
  for (const scheme of ['light', 'dark'] as const) {
    await user.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
    expect(await seriousViolations(user), `axe auf den Berichten (${scheme})`).toEqual([]);
  }
  await user.emulateMedia({ colorScheme: 'light' });

  // Vorschau: abgeschottet, mit dem eigenen Depot, ohne Versand
  await card.locator('button[data-action="preview"]').click();
  const preview = user.locator('iframe[title="Vorschau des Berichts"]');
  await expect(preview).toHaveAttribute('sandbox', '');
  const previewDoc = user.frameLocator('iframe[title="Vorschau des Berichts"]');
  await expect(previewDoc.locator('h1')).toHaveText('Depotbericht');
  await expect(previewDoc.locator('h2').first()).toContainText(depotName);
  await dialogOpened(user);
  expect(await seriousViolations(user), 'axe in der Vorschau').toEqual([]);
  await user.locator('mat-dialog-container button[data-action="close"]').click();
  await expect(user.locator('mat-dialog-container')).toHaveCount(0);
  expect(await subjectsTo(api, email), 'die Vorschau verschickt nichts').toEqual([]);

  // Jetzt senden: die Mail kommt in Mailpit an
  await card.locator('button[data-action="send-now"]').click();
  // Die Rückmeldung steht an ihrem festen Platz (F30 der UI-Sichtung 12/2026)
  await expect(user.locator('app-reports-page [data-notice-slot] app-notice')).toContainText(
    'Der Bericht ist angefordert',
  );
  await expect
    .poll(() => subjectsTo(api, email), { timeout: 120_000, intervals: [2_000] })
    .toEqual([expect.stringContaining('Depotbericht')]);

  // Das Archiv zeigt ihn, zugestellt, und als Mail im iframe
  await expect(async () => {
    await user.locator('button[data-action="refresh-archive"]').click();
    await expect(user.locator('[data-archive] tbody tr')).toHaveCount(1, { timeout: 2_000 });
  }).toPass({ timeout: 60_000 });
  const row = user.locator('[data-archive] tbody tr');
  await expect(row.locator('[data-delivered]')).toHaveText('ja');
  await row.locator('button[data-action="open-digest"]').click();
  const archived = user.frameLocator('iframe[title="Bericht aus dem Archiv"]');
  await expect(archived.locator('h1')).toHaveText('Depotbericht');
  await expect(archived.locator('h2').first()).toContainText(depotName);
  await user.locator('mat-dialog-container button[data-action="close"]').click();

  expect(errors, 'Fehler in der Konsole').toEqual([]);
  await context.close();
});
