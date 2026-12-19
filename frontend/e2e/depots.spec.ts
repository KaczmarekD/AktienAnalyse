import AxeBuilder from '@axe-core/playwright';
import { expect, test, type APIRequestContext, type Page } from '@playwright/test';

import { settled } from './settled';

// Meine Depots im echten Browser (D3.6, Abnahme von D3): Ein Nutzer legt ein Depot an, trägt
// Kasse ein und übernimmt eine Datei; der Wert stimmt. Ein zweiter Nutzer sieht es nicht.
// Die Replay-Fixture hat keine Tageskurse: Die Position aus der Datei zeigt „Kurs fehlt“, der
// Wert ist die Kasse. Den zweiten Nutzer legt der Test über die Nutzerverwaltung an.
// Seit D5.4 auch die Hinweise: zur Kenntnis nehmen, Zielallokation, Schwellen, axe.
// Seit D6.5 der Bereich „News“: Im Wegwerf-Stack holt niemand News, er zeigt den leeren Zustand.

const SAP = 'DE0007164600';
const MUNICH = 'DE0008430026';

/** Befunde von axe der Stufen „serious“ und „critical“, wie in design.spec.ts. */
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

/** Ein zweites Konto mit eigenem Passwort, angemeldet in einem eigenen Kontext. */
async function secondUser(
  admin: APIRequestContext,
  newContext: () => Promise<APIRequestContext>,
): Promise<APIRequestContext> {
  const username = `zweiter-${Date.now()}`;
  const oneTime = 'Einmal-Kiefer-Wolke-Rhein-42';
  const password = 'Zweiter-Nutzer-Birke-Main-77';
  const created = await admin.post('/api/v1/admin/users', {
    data: {
      username,
      one_time_password: oneTime,
      role: 'user',
      // MFA-16: Der Admin des E2E-Stacks hat keinen Schlüssel, sein Passwort genügt
      confirmation: { password: process.env['E2E_PASSWORD'] },
    },
  });
  expect(created.status(), 'Konto anlegen').toBe(201);
  const other = await newContext();
  expect(
    (await other.post('/api/v1/auth/login', { data: { username, password: oneTime } })).status(),
  ).toBe(204);
  const changed = await other.put('/api/v1/me/password', {
    data: { current_password: oneTime, new_password: password },
  });
  expect(changed.status(), 'eigenes Passwort').toBe(204);
  return other;
}

test('ein Nutzer legt ein Depot an, der Wert stimmt, ein zweiter sieht es nicht', async ({
  page,
  playwright,
  baseURL,
}) => {
  test.skip(!process.env['E2E_USERNAME'], 'braucht die Anmeldung des E2E-Stacks');
  const errors = collectErrors(page);
  const name = `E2E-Depot ${Date.now()}`;

  // Die Startseite nach der Anmeldung ist „Meine Depots“
  await page.goto('/');
  await expect(page).toHaveURL(/\/depots$/);
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(/Meine Depots/);

  await page.locator('button[data-action="create"]').click();
  await page.locator('mat-dialog-container [data-field="name"]').fill(name);
  await page.locator('mat-dialog-container button[data-action="save"]').click();
  await expect(page).toHaveURL(/\/depots\/\d+$/);
  const id = Number(page.url().split('/').pop());
  await expect(page.getByRole('heading', { level: 1 })).toHaveText(new RegExp(name));

  // Kasse eintragen
  await page.locator('button[data-action="edit"]').click();
  await page.locator('[data-field="cash"]').fill('1.000,50');
  await page.locator('button[data-action="save"]').click();
  // Die Rückmeldung der Seite, nicht die der Datei (beide sind app-notice)
  await expect(page.locator('app-depot-page > app-notice')).toContainText(
    'Gespeichert: Depotstand 1.',
  );
  await expect(page.locator('[data-stat-value]')).toContainText('1.000,50 €');

  // Eine Datei übernehmen: neue Position ohne Kurs, die Kasse bleibt
  await page.locator('[data-field="file"]').setInputFiles({
    name: 'depot.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(`isin;menge;einstand;notiz\n${SAP};10;2000;E2E\n`, 'utf-8'),
  });
  await expect(page.locator('[data-summary]')).toContainText('1 neu');
  await page.locator('button[data-action="apply"]').click();
  await expect(page.locator('app-import-panel app-notice')).toContainText(
    'Datei übernommen: Depotstand 2.',
  );
  const row = page.locator(`tr[data-position="${SAP}"]`);
  await expect(row).toContainText(SAP);
  await expect(row.locator('[data-missing]')).toContainText('Kurs fehlt');
  await expect(page.locator('[data-stat-value]')).toContainText('1.000,50 €');
  await expect(page.locator('[data-history] [data-version]')).toHaveCount(2);
  // Einen gespeicherten Stand bearbeiten: Die Zeitpunkte kommen von Postgres mit Offset (+01:00)
  await page.locator('button[data-action="edit"]').click();
  await expect(page.locator('[data-editor]')).toBeVisible();
  await page.locator('button[data-action="discard"]').click();
  await expect(page.locator('[data-editor]')).toHaveCount(0);

  // D4.5: Die Analyse rechnet mit; ohne Kurs zählt SAP noch nicht mit
  await expect(page.locator('[data-analysis] [data-valued]')).toContainText('0 von 1 Positionen');

  // D5.4: Hinweise. Ohne Kurs ist der Wert die Kasse: 100 % Kasse ergibt HIN-A02.
  const hints = page.locator('[data-hints]');
  await expect(hints.locator('[data-disclaimer]')).toContainText('keine Anlageempfehlung');
  const cash = hints.locator('[data-open] [data-hint="HIN-A02:depot"]');
  await expect(cash).toContainText('100 %');
  await cash.locator('button[data-action="ack"]').click();
  await expect(cash).toHaveCount(0);
  await expect(hints.locator('button[data-action="toggle-acknowledged"]')).toContainText('(1)');

  // Zielallokation: halb Aktien, halb Kasse; die Kasse weicht um 50 Punkte ab
  await hints.locator('button[data-action="target"]').click();
  const target = page.locator('mat-dialog-container');
  await target.locator('[data-field="equity"]').fill('50');
  await target.locator('[data-field="cash"]').fill('50');
  await target.locator('button[data-action="save"]').click();
  await expect(target).toHaveCount(0);
  await expect(hints.locator('[data-hint="HIN-A01:cash"]')).toContainText('50 Prozentpunkte');

  // Schwellen: HIN-A01 abschalten; vorher axe mit offenem Dialog und auf der Seite
  await hints.locator('button[data-action="thresholds"]').click();
  const thresholds = page.locator('mat-dialog-container');
  await expect(thresholds.locator('[data-rule="HIN-A01"]')).toBeVisible();
  expect(await seriousViolations(page), 'axe im Dialog „Schwellen“').toEqual([]);
  await thresholds.locator('[data-toggle="HIN-A01"] input').uncheck();
  await thresholds.locator('button[data-action="save"]').click();
  await expect(thresholds).toHaveCount(0);
  // Abgeschaltet: nicht mehr offen, sondern unter „Erledigt“
  await expect(hints.locator('[data-open] [data-hint^="HIN-A01:"]')).toHaveCount(0);
  await expect(hints.locator('[data-resolved] [data-hint="HIN-A01:cash"]')).toBeVisible();
  // D6.5: News; die Seite setzt dabei die Marke „gelesen bis“
  const news = page.locator('[data-news]');
  await expect(news.locator('app-state')).toContainText('Keine News zu den Positionen');
  await expect(news.locator('[data-filter="security"] option')).toHaveCount(2);
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
    expect(await seriousViolations(page), `axe auf dem Depot (${scheme})`).toEqual([]);
  }
  await page.emulateMedia({ colorScheme: 'light' });

  // In der Liste mit Wert
  await page.goto('/depots');
  await expect(page.locator(`[data-depot="${id}"] [data-value]`)).toHaveText('1.000,50 €');

  // Ein zweiter Nutzer sieht das Depot nicht
  const other = await secondUser(page.request, () => playwright.request.newContext({ baseURL }));
  const list = await other.get('/api/v1/depots');
  expect(list.ok()).toBe(true);
  expect(((await list.json()) as { id: number }[]).map((depot) => depot.id)).not.toContain(id);
  expect((await other.get(`/api/v1/depots/${id}`)).status()).toBe(404);
  expect((await other.get(`/api/v1/depots/${id}/holdings/csv`)).status()).toBe(404);
  expect((await other.get(`/api/v1/depots/${id}/news`)).status()).toBe(404);
  expect((await other.get(`/api/v1/securities/${SAP}/news`)).status()).toBe(404);
  await other.dispose();

  expect(errors, 'Fehler in der Konsole').toEqual([]);
});

/**
 * Vermögensaufstellung aus Portfolio Performance (D8.5, Abnahme von D8): synthetisch wie die
 * Proben in services/depot-gateway/tests (PP 0.90, deutsch, CRLF, ohne Spalte Währung).
 * Summen- und Kontozeilen sind keine Position.
 */
const PORTFOLIO_PERFORMANCE = [
  'Bestand;Name;ISIN;WKN;Symbol;Kurs;Kursdatum;Marktwert;Anteil in %;Einstandspreis;Notiz',
  '"";Summe;;;;;4.643,00;100,00;3.957,90;',
  `12;SAP SE;${SAP};716460;SAP.DE;180,25;2026-12-03;2.163,00;46,59;1.957,90;`,
  `10;Münchener Rückversicherungs-Gesellschaft AG;${MUNICH};843002;MUV2.DE;198,00;2026-12-02;1.980,00;42,64;2.000,00;Sparplan`,
  '"";Verrechnungskonto;;;;;500,00;10,77;;',
  '"";Summe;;;;;4.643,00;100,00;3.957,90;',
].join('\r\n');

test('eine Vermögensaufstellung aus Portfolio Performance kommt über depot-gateway ins Depot', async ({
  page,
}) => {
  test.skip(!process.env['E2E_USERNAME'], 'braucht die Anmeldung des E2E-Stacks');
  const errors = collectErrors(page);
  const name = `E2E-PP ${Date.now()}`;

  await page.goto('/depots');
  await page.locator('button[data-action="create"]').click();
  await page.locator('mat-dialog-container [data-field="name"]').fill(name);
  await page.locator('mat-dialog-container button[data-action="save"]').click();
  await expect(page).toHaveURL(/\/depots\/\d+$/);
  const id = Number(page.url().split('/').pop());

  // Das Format kommt von depot-gateway (GET /bank/sources), daneben das eigene
  const format = page.locator('[data-field="format"]');
  await expect(format.locator('option[value="file-portfolio-performance"]')).toHaveText(
    'Portfolio Performance (CSV)',
  );
  await format.selectOption('file-portfolio-performance');
  await expect(page.locator('[data-format-hint]')).toContainText(
    'Vermögensaufstellung aus Portfolio Performance',
  );

  await page.locator('[data-field="file"]').setInputFiles({
    name: 'Vermögensaufstellung.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(`${PORTFOLIO_PERFORMANCE}\r\n`, 'utf-8'),
  });
  await expect(page.locator('[data-summary]')).toContainText('2 neu');
  await expect(page.locator('[data-summary]')).toContainText('0 nicht erkannt');
  await expect(page.locator(`tr[data-entry="${SAP}"]`)).toContainText('12');
  await expect(page.locator(`tr[data-entry="${MUNICH}"]`)).toContainText('10');
  // Stichtag ist das jüngste Kursdatum; ohne Spalte Währung gilt der Einstand als EUR
  await expect(page.locator('[data-as-of]')).toContainText('03.12.2026');
  await expect(page.locator('[data-warnings]')).toContainText(
    'Einstand ohne Währung als EUR übernommen (2 Positionen)',
  );
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
    expect(await seriousViolations(page), `axe beim Abgleich (${scheme})`).toEqual([]);
  }
  await page.emulateMedia({ colorScheme: 'light' });

  await page.locator('button[data-action="apply"]').click();
  await expect(page.locator('app-import-panel app-notice')).toContainText(
    'Datei übernommen: Depotstand 1.',
  );
  await expect(page.locator(`tr[data-position="${SAP}"]`)).toContainText(SAP);
  await expect(page.locator(`tr[data-position="${MUNICH}"]`)).toContainText(MUNICH);
  await expect(page.locator('[data-history] [data-version="1"]')).toContainText('aus einer Datei');

  // Gespeichert: Herkunft import, Menge und Einstand aus der Datei, die Notiz aus PP nicht
  const response = await page.request.get(`/api/v1/depots/${id}/holdings`);
  expect(response.ok()).toBe(true);
  const holdings = (await response.json()) as { version: number; source: string; lines: Line[] };
  expect([holdings.version, holdings.source]).toEqual([1, 'import']);
  const saved = holdings.lines
    .map(({ isin, quantity, cost_basis_eur, note }) => ({
      isin,
      quantity: Number(quantity),
      cost: Number(cost_basis_eur),
      note,
    }))
    .sort((a, b) => a.isin.localeCompare(b.isin));
  expect(saved).toEqual([
    { isin: SAP, quantity: 12, cost: 1957.9, note: null },
    { isin: MUNICH, quantity: 10, cost: 2000, note: null },
  ]);

  expect(errors, 'Fehler in der Konsole').toEqual([]);
});

/** Eine Zeile des Depotstands (`HoldingLineOutput`). */
interface Line {
  isin: string;
  quantity: string;
  cost_basis_eur: string | null;
  note: string | null;
}
