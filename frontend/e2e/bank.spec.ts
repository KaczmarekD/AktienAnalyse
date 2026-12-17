import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

import { settled } from './settled';

// Bankverbindungen im echten Browser (D9.4a, D9.4b, D9.6, BANK-04, 06 bis 08): Der Admin legt eine Verbindung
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

// D9.4b: Ein Depot bekommt den Bestand von der Bank. Die Verbindung und ihr erster Abruf (er
// bringt die Konten) laufen über die API, das Verknüpfen mit der Kasse vom Verrechnungskonto
// und der Abruf im Depot im Browser. Am Ende hat das Depot einen Depotstand „von der Bank“ mit
// SAP und Allianz aus dem Depot …7890 der Testbank und dem Saldo des Girokontos als Kasse.
test('ein Depot: verknüpfen mit Kasse, im Depot abrufen, Depotstand von der Bank', async ({
  page,
}) => {
  test.skip(!process.env['E2E_USERNAME'], 'braucht die Anmeldung des E2E-Stacks');
  test.setTimeout(180_000);
  const stamp = Date.now();
  const label = `Testbank Depot ${stamp}`;
  const depotName = `Bankdepot ${stamp}`;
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

  // Verbindung, erster Abruf (die Konten) und ein leeres Depot über die API
  const created = await page.request.post('/api/v1/bank/connections', {
    data: { source: 'fake-bank', login_name: `e2e-depot-${stamp}`, label },
  });
  expect(created.ok(), 'Verbindung anlegen').toBe(true);
  const connectionId = ((await created.json()) as { id: number }).id;
  const started = await page.request.post(`/api/v1/bank/connections/${connectionId}/syncs`, {
    data: { pin: PIN },
  });
  expect(started.status(), 'erster Abruf').toBe(202);
  const syncId = ((await started.json()) as { sync_id: string }).sync_id;
  await expect
    .poll(
      async () => {
        const response = await page.request.get(`/api/v1/bank/syncs/${syncId}`);
        return ((await response.json()) as { state: string }).state;
      },
      { timeout: 60_000, intervals: [1_000] },
    )
    .toBe('done');
  const depot = await page.request.post('/api/v1/depots', {
    data: { name: depotName, kind: 'depot' },
  });
  expect(depot.ok(), 'Depot anlegen').toBe(true);
  const depotId = ((await depot.json()) as { id: number }).id;

  // Verknüpfen auf der Seite der Bankverbindungen, Kasse vom Verrechnungskonto an
  await page.goto('/bank');
  const card = page.locator('[data-connection]', { hasText: label });
  const row = card.locator('[data-account]', { hasText: '…7890' });
  await expect(row).toContainText('nicht verknüpft');
  await row.locator('button[data-action="link"]').click();
  const dialog = page.locator('mat-dialog-container');
  await dialogOpened(page);
  await expect(dialog).toContainText('Mit Depot verknüpfen');
  await expect(dialog).toContainText(READ_ONLY);
  await dialog.locator('select[data-field="depot"]').selectOption({ label: depotName });
  const cash = dialog.locator('mat-slide-toggle[data-field="cash"] button');
  await expect(cash).toHaveAttribute('aria-checked', 'false');
  await cash.click();
  await expect(cash).toHaveAttribute('aria-checked', 'true');
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
    expect(
      await seriousViolations(page),
      `axe im Dialog „Mit Depot verknüpfen“ (${scheme})`,
    ).toEqual([]);
  }
  await page.emulateMedia({ colorScheme: 'light' });
  await dialog.locator('button[data-action="save"]').click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByText('Depot verknüpft.')).toBeVisible();
  await expect(row).toContainText(`verknüpft mit ${depotName}`);
  await expect(row).toContainText('Kasse vom Konto …6677');
  // Die Zeile des Verrechnungskontos über ihre Art: "…6677" steht jetzt auch am Depotkonto
  const cashRow = card
    .locator('[data-account]', { hasText: '…6677' })
    .filter({ has: page.locator('[data-kind="cash"]') });
  await expect(cashRow).toContainText(`Kasse von ${depotName}`);

  // Im Depot: der Bereich „Bank“ und der Abruf
  await row.getByRole('link', { name: depotName }).click();
  await expect(page).toHaveURL(new RegExp(`/depots/${depotId}$`));
  const panel = page.locator('[data-bank-panel]');
  await expect(panel).toContainText(label);
  await expect(panel.locator('[data-depot-account]')).toHaveText('…7890');
  await expect(panel.locator('[data-cash]')).toContainText('Saldo vom Konto …6677');
  await expect(panel.locator('[data-last-bank]')).toContainText('noch keiner');
  await expect(panel).toContainText(READ_ONLY);
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
    expect(await seriousViolations(page), `axe im Depot mit Bank (${scheme})`).toEqual([]);
  }
  await page.emulateMedia({ colorScheme: 'light' });
  await panel.locator('button[data-action="bank-sync"]').click();
  await dialogOpened(page);
  await expect(dialog).toContainText(`Für das Depot „${depotName}“`);
  await dialog.locator('input[data-field="pin"]').fill(PIN);
  await dialog.locator('button[data-action="start"]').click();
  await expect(dialog).toContainText('Abgerufen', { timeout: 60_000 });
  await expect(dialog).toContainText(`Neuer Depotstand 1 in „${depotName}“`, { timeout: 30_000 });
  await expect(dialog).toContainText('2 neu, 0 geändert, 0 entfallen, 0 gleich');
  await dialog.locator('button[data-action="close"]').click();
  await expect(dialog).toHaveCount(0);

  // Der Depotstand von der Bank: SAP und Allianz, die Kasse vom Girokonto
  await expect(page.locator('[data-position="DE0007164600"]')).toHaveCount(1);
  await expect(page.locator('[data-position="DE0008404005"]')).toHaveCount(1);
  await expect(page.locator('[data-stat-cash]')).toContainText('2.345,67');
  await expect(page.locator('[data-history] [data-version="1"]')).toContainText('von der Bank');
  await expect(panel.locator('[data-last-bank]')).toContainText('Depotstand 1');

  // BANK-04: die PIN nirgends, was der Server dem Browser schickt oder die Konsole zeigt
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

// D9.6: Eine Zeile, die das Depot nicht erkennt, und warum. Mit „-rejected“ im Anmeldenamen
// liefert die Testbank im Depot …7890 eine Zeile ohne ISIN; portfolio übernimmt den Bestand
// dann nicht. Verbindung, erster Abruf und Verknüpfung über die API, der Abruf im Depot im
// Browser: Der Dialog und der Bereich „Bank“ nennen Zeile und Grund, einen Depotstand von der
// Bank gibt es nicht.
test('ein Depot: Abruf mit einer Zeile, die das Depot nicht erkennt, mit Grund', async ({
  page,
}) => {
  test.skip(!process.env['E2E_USERNAME'], 'braucht die Anmeldung des E2E-Stacks');
  test.setTimeout(180_000);
  const stamp = Date.now();
  const label = `Testbank abgelehnt ${stamp}`;
  const depotName = `Bankdepot abgelehnt ${stamp}`;
  const errors: string[] = [];
  page.on('console', (message) => {
    if (message.type() === 'error') {
      errors.push(message.text());
    }
  });
  page.on('pageerror', (error) => errors.push(error.message));

  const created = await page.request.post('/api/v1/bank/connections', {
    data: { source: 'fake-bank', login_name: `e2e-depot-${stamp}-rejected`, label },
  });
  expect(created.ok(), 'Verbindung anlegen').toBe(true);
  const connectionId = ((await created.json()) as { id: number }).id;
  const started = await page.request.post(`/api/v1/bank/connections/${connectionId}/syncs`, {
    data: { pin: PIN },
  });
  expect(started.status(), 'erster Abruf').toBe(202);
  const syncId = ((await started.json()) as { sync_id: string }).sync_id;
  await expect
    .poll(
      async () => {
        const response = await page.request.get(`/api/v1/bank/syncs/${syncId}`);
        return ((await response.json()) as { state: string }).state;
      },
      { timeout: 60_000, intervals: [1_000] },
    )
    .toBe('done');
  const accounts = (await (
    await page.request.get(`/api/v1/bank/connections/${connectionId}/accounts`)
  ).json()) as { id: number; kind: string; masked: string }[];
  const account = accounts.find((item) => item.kind === 'depot' && item.masked === '…7890');
  expect(account, 'Depotkonto …7890').toBeDefined();
  const depot = await page.request.post('/api/v1/depots', {
    data: { name: depotName, kind: 'depot' },
  });
  expect(depot.ok(), 'Depot anlegen').toBe(true);
  const depotId = ((await depot.json()) as { id: number }).id;
  const linked = await page.request.put(`/api/v1/depots/${depotId}/bank-link`, {
    data: { connection_id: connectionId, account_id: account!.id },
  });
  expect(linked.ok(), 'verknüpfen').toBe(true);

  // Der Abruf im Depot: nicht übernommen, Zeile 3 ohne ISIN
  await page.goto(`/depots/${depotId}`);
  const panel = page.locator('[data-bank-panel]');
  await expect(panel.locator('[data-last-bank]')).toContainText('noch keiner');
  await panel.locator('button[data-action="bank-sync"]').click();
  const dialog = page.locator('mat-dialog-container');
  await dialogOpened(page);
  await dialog.locator('input[data-field="pin"]').fill(PIN);
  await dialog.locator('button[data-action="start"]').click();
  await expect(dialog).toContainText('Abgerufen', { timeout: 60_000 });
  const result = dialog.locator('[data-bank-import][data-outcome="rejected"]');
  await expect(result).toContainText('Nicht übernommen: 1 Zeile nicht erkannt', {
    timeout: 30_000,
  });
  await expect(result.locator('[data-line="3"]')).toContainText(
    'Zeile 3: Position ohne ISIN (Testbank)',
  );
  await expect(dialog).not.toContainText('Neuer Depotstand');
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
    expect(
      await seriousViolations(page),
      `axe im Dialog mit abgelehnter Zeile (${scheme})`,
    ).toEqual([]);
  }
  await page.emulateMedia({ colorScheme: 'light' });
  await dialog.locator('button[data-action="close"]').click();
  await expect(dialog).toHaveCount(0);

  // Im Bereich „Bank“: der letzte Abruf mit Zeile und Grund, kein Depotstand von der Bank
  await expect(panel.locator('[data-last-import]')).toContainText('Nicht übernommen');
  await expect(panel.locator('[data-bank-import] [data-line="3"]')).toContainText(
    'Position ohne ISIN (Testbank)',
  );
  await expect(panel.locator('[data-last-bank]')).toContainText('noch keiner');
  await expect(page.locator('[data-history] [data-version="1"]')).toHaveCount(0);
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
    expect(await seriousViolations(page), `axe im Depot mit abgelehnter Zeile (${scheme})`).toEqual(
      [],
    );
  }
  expect(errors, 'Fehler in der Konsole').toEqual([]);
});
