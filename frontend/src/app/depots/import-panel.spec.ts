// Datei mit Formatwahl (D8.5, DEP-05, BANK-02, BANK-09): das eigene Format und die Datei-Adapter
// von depot-gateway aus GET /bank/sources, Text je Format nach seinen Fähigkeiten, `source` bei
// Abgleich und Übernehmen, Stand laut Datei und Anmerkungen der Quelle. Ohne depot-gateway bleibt
// das eigene Format. Den Abgleich im eigenen Format prüft depot-page.spec.ts.
import { HttpTestingController, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MATERIAL_ANIMATIONS } from '@angular/material/core';

import type { BankSource, ImportPreview } from '../api/types.gen';
import { ENTRIES } from '../shared/glossary/glossary';
import { apiTestingProviders, query, respond, text } from '../testing/api';
import { me, provideAuthTesting } from '../testing/auth';
import { HOLDINGS, SAP } from '../testing/depots';
import { controlsWithoutTooltip, headersWithoutScope, lockedWithReason } from '../testing/tooltips';
import { FILE_FORMATS, IMPORT_TEXT, OWN_FORMAT } from './controls';
import { ImportPanel } from './import-panel';

const SOURCES = '/api/v1/bank/sources';
const PREVIEW_URL = '/api/v1/depots/3/import/preview';
const IMPORT_URL = '/api/v1/depots/3/import';

const PP: BankSource = {
  id: 'file-portfolio-performance',
  name: 'Portfolio Performance (CSV)',
  kind: 'file',
  auth: 'none',
  capabilities: ['holdings', 'cost_basis'],
};
/** Ab D9: eine Bank gehört nicht in die Wahl des Dateiformats. */
const BANK: BankSource = {
  id: 'dkb-fints',
  name: 'DKB',
  kind: 'bank',
  auth: 'pin_tan',
  capabilities: ['holdings', 'cost_basis', 'cash'],
};
/** Ein Datei-Adapter ohne Einstand und ohne eigenen Text. */
const OTHER: BankSource = {
  id: 'file-other',
  name: 'Anderes Programm (CSV)',
  kind: 'file',
  auth: 'none',
  capabilities: ['holdings'],
};

const PREVIEW: ImportPreview = {
  base_version: 2,
  entries: [
    {
      isin: SAP,
      status: 'new',
      before: null,
      after: { isin: SAP, quantity: '12', unit: 'pieces', cost_basis_eur: '1957.90', note: null },
      pending: false,
      name: 'SAP SE',
    },
  ],
  rejected: [],
  as_of: '2026-12-03',
  warnings: [
    'Einstand ohne Währung als EUR übernommen (1 Position)',
    'Kasse der Quelle nicht übernommen, sie bleibt wie im Depotstand',
  ],
};

type Fixture = ComponentFixture<ImportPanel>;

function http(): HttpTestingController {
  return TestBed.inject(HttpTestingController);
}

async function settle(fixture: Fixture): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await new Promise((resolve) => setTimeout(resolve));
    TestBed.tick();
    fixture.detectChanges();
  }
}

function create(readonly = false, watchlist = false): Fixture {
  TestBed.configureTestingModule({
    providers: [
      ...apiTestingProviders(),
      provideAuthTesting({ user: me() }),
      { provide: MATERIAL_ANIMATIONS, useValue: { animationsDisabled: true } },
    ],
  });
  const fixture = TestBed.createComponent(ImportPanel);
  fixture.componentRef.setInput('depotId', 3);
  fixture.componentRef.setInput('readonly', readonly);
  fixture.componentRef.setInput('watchlist', watchlist);
  return fixture;
}

async function render(sources: BankSource[] | null = [PP, BANK]): Promise<Fixture> {
  const fixture = create();
  if (sources === null) {
    await respond(fixture, SOURCES, { detail: 'depot-gateway' }, 503);
  } else {
    await respond(fixture, SOURCES, sources);
  }
  await settle(fixture);
  return fixture;
}

function formats(fixture: Fixture): string[] {
  return query<HTMLOptionElement>(fixture, '[data-field="format"] option').map((option) =>
    option.textContent!.trim(),
  );
}

async function pick(fixture: Fixture, id: string): Promise<void> {
  const select = query<HTMLSelectElement>(fixture, '[data-field="format"]')[0];
  select.value = id;
  select.dispatchEvent(new Event('change'));
  await settle(fixture);
}

async function choose(fixture: Fixture, content: string): Promise<void> {
  const input = query<HTMLInputElement>(fixture, '[data-field="file"]')[0];
  const file = new File([content], 'vermoegen.csv', { type: 'text/csv' });
  Object.defineProperty(input, 'files', { value: [file], configurable: true });
  input.dispatchEvent(new Event('change'));
  await settle(fixture);
}

function expectRequest(url: string, method: string): TestRequest {
  return http().expectOne((r) => r.url === url && r.method === method);
}

function hint(fixture: Fixture): string {
  return query(fixture, '[data-format-hint]')[0].textContent!.replace(/\s+/g, ' ');
}

describe('ImportPanel', () => {
  it('offers the own format and the file formats of depot-gateway, no bank', async () => {
    const fixture = await render();
    expect(formats(fixture)).toEqual([OWN_FORMAT, PP.name]);
    expect(query<HTMLSelectElement>(fixture, '[data-field="format"]')[0].value).toBe('');
    expect(hint(fixture)).toContain('isin;menge;einstand;notiz');
    // F25: wie der Download, mit der optionalen Spalte einheit
    expect(hint(fixture)).toContain('optional einheit (stueck oder nennwert)');
  });

  it('describes a format by what it delivers', async () => {
    const fixture = await render([PP, OTHER]);
    await pick(fixture, PP.id);
    expect(hint(fixture)).toContain(FILE_FORMATS[PP.id]);
    expect(hint(fixture)).toContain(IMPORT_TEXT.withCost);
    await pick(fixture, OTHER.id);
    expect(hint(fixture)).toContain(`„${OTHER.name}“`);
    expect(hint(fixture)).toContain(IMPORT_TEXT.withoutCost);
  });

  it('reads a file in a foreign format with source and applies it with If-Match', async () => {
    const fixture = await render();
    await pick(fixture, PP.id);
    await choose(fixture, `Bestand;Name;ISIN\n12;SAP SE;${SAP}\n`);
    const preview = expectRequest(PREVIEW_URL, 'POST');
    expect(preview.request.body).toEqual({
      filename: 'vermoegen.csv',
      content_base64: btoa(`Bestand;Name;ISIN\n12;SAP SE;${SAP}\n`),
      source: PP.id,
    });
    preview.flush(PREVIEW);
    await settle(fixture);
    expect(query(fixture, '[data-summary]')[0].textContent?.replace(/\s+/g, ' ')).toContain(
      '1 neu, 0 geändert, 0 gleich, 0 entfällt, 0 nicht erkannt',
    );
    expect(query(fixture, '[data-as-of]')[0].textContent).toContain('03.12.2026');
    const warnings = query(fixture, '[data-warnings] li').map((li) => li.textContent?.trim());
    expect(warnings).toEqual(PREVIEW.warnings);

    query<HTMLButtonElement>(fixture, 'button[data-action="apply"]')[0].click();
    await settle(fixture);
    const apply = expectRequest(IMPORT_URL, 'POST');
    expect(apply.request.headers.get('if-match')).toBe('"2"');
    expect(apply.request.body).toEqual(preview.request.body);
    apply.flush({ ...HOLDINGS, version: 3, source: 'import' });
    await settle(fixture);
    expect(text(fixture)).toContain('Datei übernommen: Depotstand 3.');
  });

  it('sends no source for the own format and shows neither date nor remarks', async () => {
    const fixture = await render();
    await choose(fixture, `${SAP};12\n`);
    const preview = expectRequest(PREVIEW_URL, 'POST');
    expect(preview.request.body).not.toHaveProperty('source');
    preview.flush({ ...PREVIEW, as_of: null, warnings: [] });
    await settle(fixture);
    expect(query(fixture, '[data-summary]')).toHaveLength(1);
    expect(query(fixture, '[data-as-of]')).toHaveLength(0);
    expect(query(fixture, '[data-warnings]')).toHaveLength(0);
    // F27: der Abgleich nennt den Namen wie bei den Positionen
    const row = query(fixture, `tr[data-entry="${SAP}"]`)[0].textContent?.replace(/\s+/g, ' ');
    expect(row).toContain('SAP SE');
    expect(row).toContain(SAP);
  });

  it('discards the comparison when the format changes', async () => {
    const fixture = await render();
    await pick(fixture, PP.id);
    await choose(fixture, 'x');
    expectRequest(PREVIEW_URL, 'POST').flush(PREVIEW);
    await settle(fixture);
    expect(query(fixture, '[data-summary]')).toHaveLength(1);
    await pick(fixture, '');
    expect(query(fixture, '[data-summary]')).toHaveLength(0);
    expect(hint(fixture)).toContain('isin;menge;einstand;notiz');
  });

  it('keeps the own format when depot-gateway is not reachable', async () => {
    const fixture = await render(null);
    expect(formats(fixture)).toEqual([OWN_FORMAT]);
    expect(query(fixture, '[data-sources-unavailable]')[0].textContent).toContain(
      'Andere Formate sind gerade nicht erreichbar',
    );
    await choose(fixture, `${SAP};12\n`);
    expectRequest(PREVIEW_URL, 'POST');
  });

  it.each([
    [
      422,
      { detail: 'Keine Vermögensaufstellung von Portfolio Performance' },
      'Keine Vermögensaufstellung',
    ],
    [502, { detail: 'ValueError' }, 'ließ sich in diesem Format nicht lesen'],
    [503, { detail: 'depot-gateway nicht erreichbar' }, IMPORT_TEXT.gatewayUnavailable],
    // Ohne portfolio geht auch das eigene Format nicht: kein Hinweis darauf
    [503, { detail: 'portfolio nicht erreichbar' }, 'Ist der Server erreichbar?'],
  ])('names what went wrong with a foreign format (%s)', async (status, body, message) => {
    const fixture = await render();
    await pick(fixture, PP.id);
    await choose(fixture, 'x');
    expectRequest(PREVIEW_URL, 'POST').flush(body, { status, statusText: 'x' });
    await settle(fixture);
    expect(query(fixture, 'app-notice')[0].textContent).toContain(message);
  });

  it('starts again with the own format after archive and restore', async () => {
    const fixture = await render();
    await pick(fixture, PP.id);
    fixture.componentRef.setInput('readonly', true);
    await settle(fixture);
    expect(query(fixture, '[data-field="format"]')).toHaveLength(0);
    fixture.componentRef.setInput('readonly', false);
    await respond(fixture, SOURCES, [PP, BANK]);
    await settle(fixture);
    expect(query<HTMLSelectElement>(fixture, '[data-field="format"]')[0].value).toBe('');
    expect(hint(fixture)).toContain('isin;menge;einstand;notiz');
    await choose(fixture, `${SAP};12\n`);
    expect(expectRequest(PREVIEW_URL, 'POST').request.body).not.toHaveProperty('source');
  });

  it('keeps the error of depot-gateway when discard is not possible while applying', async () => {
    const fixture = await render();
    await pick(fixture, PP.id);
    await choose(fixture, 'x');
    expectRequest(PREVIEW_URL, 'POST').flush(PREVIEW);
    await settle(fixture);
    query<HTMLButtonElement>(fixture, 'button[data-action="apply"]')[0].click();
    await settle(fixture);
    expect(
      lockedWithReason(query<HTMLButtonElement>(fixture, 'button[data-action="cancel-import"]')[0]),
    ).toBe(true);
    expect(query<HTMLSelectElement>(fixture, '[data-field="format"]')[0].disabled).toBe(true);
    expectRequest(IMPORT_URL, 'POST').flush(
      { detail: 'depot-gateway nicht erreichbar' },
      { status: 503, statusText: 'x' },
    );
    await settle(fixture);
    expect(query(fixture, 'app-notice')[0].textContent).toContain(IMPORT_TEXT.gatewayUnavailable);
  });

  it('offers only the own format for a watchlist', async () => {
    const fixture = create(false, true);
    await settle(fixture);
    http().expectNone(SOURCES);
    expect(query(fixture, '[data-field="format"]')).toHaveLength(0);
    // F24: ohne Mengen, Einstand und Kasse
    expect(hint(fixture)).toContain('leerer Menge und leerem Einstand');
    expect(hint(fixture)).not.toContain('Kasse');
    expect(query(fixture, 'button[data-action="choose"]')).toHaveLength(1);
  });

  it('asks nothing of depot-gateway for an archived depot', async () => {
    const fixture = create(true);
    await settle(fixture);
    http().expectNone(SOURCES);
    expect(query(fixture, '[data-field="format"]')).toHaveLength(0);
    expect(query(fixture, 'a[data-action="csv"]')).toHaveLength(1);
  });

  it('has a tooltip on every control and terms from the glossary', async () => {
    const fixture = await render();
    await pick(fixture, PP.id);
    await choose(fixture, 'x');
    expectRequest(PREVIEW_URL, 'POST').flush(PREVIEW);
    await settle(fixture);
    expect(controlsWithoutTooltip(fixture)).toEqual([]);
    expect(headersWithoutScope(fixture)).toEqual([]);
    expect(ENTRIES.file_format.group).toBe('Depots');
    expect(ENTRIES.file_as_of.group).toBe('Depots');
    expect(query(fixture, '[data-as-of] app-term')).toHaveLength(1);
  });
});
