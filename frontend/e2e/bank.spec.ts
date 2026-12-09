import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

import { settled } from './settled';

// Bankverbindungen im echten Browser (D9.4a, BANK-04, 06 bis 08): Der Admin legt eine Verbindung
// zur Testbank an, ruft mit PIN ab, wartet die Freigabe in der „App“ ab und sieht die Konten nur
// maskiert. Die Kette läuft echt: web-api, depot-gateway mit der Testbank (nur im Wegwerf-Stack,
// docker-compose.e2e.yml), Fortschritt über den WebSocket. Die PIN steht in keiner Antwort, in
// keiner Nachricht des WebSockets und in keiner Meldung der Konsole.

/** Die PIN der Testbank (services/depot-gateway/.../adapters/fake.py, FAKE_PIN). */
const PIN = '12345';
/** Die PIN als eigene Zahl; Zeitstempel mit Mikrosekunden enthalten sie sonst zufällig. */
const PIN_PATTERN = new RegExp(`(?<![0-9])${PIN}(?![0-9])`);
const READ_ONLY = 'Nur lesender Zugriff. Dieses System kann keine Aufträge erteilen.';

/** Befunde von axe der Stufen „serious“ und „critical“. */
async function seriousViolations(page: Page): Promise<string[]> {
  await settled(page);
  const result = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze();
  return result.violations
    .filter((violation) => violation.impact === 'serious' || violation.impact === 'critical')
    .map(
      (violation) =>
        `${violation.id}: ${violation.nodes.map((n) => n.target.join(' ')).join(', ')}`,
    );
}

/** Wartet, bis der Dialog fertig eingeblendet ist (sonst meldet axe halb durchsichtigen Text). */
async function dialogOpened(page: Page): Promise<void> {
  await expect(
    page.locator('mat-dialog-container.mdc-dialog--open:not(.mdc-dialog--opening)'),
  ).toHaveCount(1);
}

/** Alles, was der Server schickt: Antworten der API und Nachrichten des WebSockets. */
function collectTraffic(page: Page): { bodies: Promise<string>[]; frames: string[] } {
  const traffic = { bodies: [] as Promise<string>[], frames: [] as string[] };
  page.on('response', (response) => {
    if (response.url().includes('/api/')) {
      traffic.bodies.push(response.text().catch(() => ''));
    }
  });
  page.on('websocket', (socket) => {
    socket.on('framereceived', (frame) => traffic.frames.push(String(frame.payload)));
    socket.on('framesent', (frame) => traffic.frames.push(String(frame.payload)));
  });
  return traffic;
}

test('eine Bankverbindung: anlegen, mit PIN abrufen, Freigabe abwarten, Konten', async ({
  page,
}) => {
  test.skip(!process.env['E2E_USERNAME'], 'braucht die Anmeldung des E2E-Stacks');
  // Die Testbank fragt in der „App“ zweimal im Abstand von einer Sekunde nach
  test.setTimeout(120_000);
  const stamp = Date.now();
  const label = `Testbank ${stamp}`;
  const messages: string[] = [];
  const errors: string[] = [];
  page.on('console', (message) => {
    messages.push(message.text());
    if (message.type() === 'error') {
      errors.push(message.text());
    }
  });
  page.on('pageerror', (error) => errors.push(error.message));
  const traffic = collectTraffic(page);

  await page.goto('/bank');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/Bankverbindungen/);
  await expect(page.locator('[data-read-only="page"]')).toContainText(READ_ONLY);

  // Anlegen: nur Banken, keine Datei-Formate
  await page.locator('button[data-action="create"]').click();
  const dialog = page.locator('mat-dialog-container');
  await dialogOpened(page);
  await dialog.locator('[data-field="source"]').selectOption('fake-bank');
  await dialog.locator('[data-field="login-name"]').fill(`e2e-${stamp}`);
  await dialog.locator('[data-field="label"]').fill(label);
  expect(await seriousViolations(page), 'axe im Dialog „Neue Bankverbindung“').toEqual([]);
  await dialog.locator('button[data-action="save"]').click();
  await expect(dialog).toHaveCount(0);
  const card = page.locator('[data-connection]', { hasText: label });
  await expect(card).toHaveCount(1);
  await expect(card).toContainText('aktiv');
  await expect(card).toContainText('Noch keine Konten.');
  await expect(card).toContainText(READ_ONLY);
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
    expect(await seriousViolations(page), `axe auf den Bankverbindungen (${scheme})`).toEqual([]);
  }
  await page.emulateMedia({ colorScheme: 'light' });

  // Abrufen: PIN, dann die Freigabe in der „App“ der Testbank
  await card.locator('button[data-action="sync"]').click();
  await dialogOpened(page);
  await expect(dialog).toContainText(READ_ONLY);
  const pin = dialog.locator('input[data-field="pin"]');
  await expect(pin).toHaveAttribute('type', 'password');
  await expect(pin).toHaveAttribute('autocomplete', 'off');
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
    expect(await seriousViolations(page), `axe im Dialog „Bestand abrufen“ (${scheme})`).toEqual(
      [],
    );
  }
  await page.emulateMedia({ colorScheme: 'light' });
  await pin.fill(PIN);
  await dialog.locator('button[data-action="start"]').click();
  await expect(dialog).toContainText('Bitte in der App der Bank freigeben', { timeout: 30_000 });
  await expect(dialog.locator('[data-countdown]')).toContainText(/\d:\d\d/);
  await expect(dialog).toContainText('Abgerufen', { timeout: 60_000 });
  // Die Konten des Abrufs, nur maskiert: zwei Depots und das Girokonto
  for (const masked of ['…7890', '…3210', '…6677']) {
    await expect(dialog).toContainText(masked);
  }
  await expect(dialog).not.toContainText('1234567890');
  await dialog.locator('button[data-action="close"]').click();
  await expect(dialog).toHaveCount(0);
  await expect(card).toContainText('…7890');
  await expect(card).toContainText('Verrechnungskonto');

  // BANK-04: die PIN nirgends, was der Server schickt oder die Konsole zeigt
  const bodies = await Promise.all(traffic.bodies);
  expect(
    bodies.filter((body) => PIN_PATTERN.test(body)),
    'PIN in einer Antwort',
  ).toEqual([]);
  expect(
    traffic.frames.filter((frame) => PIN_PATTERN.test(frame)),
    'PIN im WebSocket',
  ).toEqual([]);
  expect(
    messages.filter((text) => PIN_PATTERN.test(text)),
    'PIN in der Konsole',
  ).toEqual([]);
  expect(errors, 'Fehler in der Konsole').toEqual([]);
});
