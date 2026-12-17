// Bereich „Bank“ im Depot (D9.4b, BANK-06 bis 08): Verbindung, Depotkonto, Kasse und der letzte
// Stand von der Bank; „Bestand von der Bank abrufen“ öffnet den Abruf für dieses Depot. Nicht bei
// einem archivierten Depot, einer beendeten oder fehlenden Verbindung. Seit D9.6 der letzte
// Abruf: nicht übernommen mit Datum und den Zeilen samt Grund (ab drei eingeklappt).
import { HttpTestingController } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MATERIAL_ANIMATIONS } from '@angular/material/core';
import { MatDialog } from '@angular/material/dialog';
import { of } from 'rxjs';
import { vi } from 'vitest';

import type { BankConnection, BankImport, BankSync, Depot, HistoryEntry } from '../api/types.gen';
import { READ_ONLY } from '../bank/controls';
import { SyncDialog } from '../bank/sync-dialog';
import { apiTestingProviders, query, text } from '../testing/api';
import { me, provideAuthTesting } from '../testing/auth';
import {
  account,
  bankImport,
  bankLink,
  connection,
  DKB,
  historyEntry,
  rejectedImport,
  sync,
} from '../testing/bank';
import { depot } from '../testing/depots';
import { abbreviationsWithoutExplanation, controlsWithoutTooltip } from '../testing/tooltips';
import { BankPanel } from './bank-panel';

const CONNECTIONS = '/api/v1/bank/connections';
const SOURCES = '/api/v1/bank/sources';
const ACCOUNTS = '/api/v1/bank/connections/3/accounts';
const IMPORTS = '/api/v1/depots/7/bank-imports?limit=1';

const LINKED = depot({
  id: 7,
  name: 'DKB-Depot',
  version: 4,
  bank_link: bankLink({ cash_account_id: 12 }),
});
const HISTORY: HistoryEntry[] = [
  historyEntry({ version: 4, created_at: '2026-12-08T18:30:00+01:00' }),
  historyEntry({ version: 3, source: 'manual' }),
];

type Fixture = ComponentFixture<BankPanel>;

function render(
  values: { depot?: Depot; history?: HistoryEntry[]; readonly?: boolean } = {},
): Fixture {
  TestBed.configureTestingModule({
    providers: [
      ...apiTestingProviders(),
      provideAuthTesting({ user: me() }),
      { provide: MATERIAL_ANIMATIONS, useValue: { animationsDisabled: true } },
    ],
  });
  const fixture = TestBed.createComponent(BankPanel);
  fixture.componentRef.setInput('depot', values.depot ?? LINKED);
  fixture.componentRef.setInput('history', values.history ?? HISTORY);
  fixture.componentRef.setInput('readonly', values.readonly ?? false);
  return fixture;
}

async function settle(fixture: Fixture): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await new Promise((resolve) => setTimeout(resolve));
    TestBed.tick();
    fixture.detectChanges();
  }
}

/**
 * Verbindungen (``'error'`` für 503), Quellen, die Konten der Verbindung 3 und der letzte
 * Abruf (D9.6, ``'error'`` für 503).
 */
async function load(
  fixture: Fixture,
  connections: BankConnection[] | 'error' = [connection({ id: 3 })],
  imports: BankImport[] | 'error' = [bankImport()],
): Promise<void> {
  fixture.detectChanges();
  TestBed.tick();
  const http = TestBed.inject(HttpTestingController);
  const last = http.expectOne(IMPORTS);
  if (imports === 'error') {
    last.flush({ detail: 'portfolio nicht erreichbar' }, { status: 503, statusText: 'x' });
  } else {
    last.flush(imports);
  }
  const list = http.expectOne(CONNECTIONS);
  if (connections === 'error') {
    list.flush({ detail: 'depot-gateway nicht erreichbar' }, { status: 503, statusText: 'x' });
  } else {
    list.flush(connections);
  }
  http.expectOne(SOURCES).flush([DKB]);
  http
    .expectOne(ACCOUNTS)
    .flush([account({ id: 11 }), account({ id: 12, kind: 'cash', masked: '…6677' })]);
  await settle(fixture);
}

function field(fixture: Fixture, name: string): string {
  return (query(fixture, `[data-${name}]`)[0]?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

function fetchButton(fixture: Fixture): HTMLButtonElement | undefined {
  return query<HTMLButtonElement>(fixture, 'button[data-action="bank-sync"]')[0];
}

/** Ersetzt den Dialog; er schließt sich sofort mit ``closed``. */
function fakeDialog(closed: BankSync | undefined) {
  return vi
    .spyOn(TestBed.inject(MatDialog), 'open')
    .mockReturnValue({ afterClosed: () => of(closed) } as never);
}

describe('BankPanel', () => {
  it('names connection, bank, depot account, cash and the last state from the bank', async () => {
    const fixture = render();
    await load(fixture);
    expect(text(fixture)).toContain('Bank');
    expect(field(fixture, 'connection')).toContain('DKB privat');
    expect(field(fixture, 'bank-name')).toBe('DKB');
    expect(field(fixture, 'depot-account')).toBe('…7890');
    expect(field(fixture, 'cash')).toContain('Saldo vom Konto …6677');
    expect(field(fixture, 'last-bank')).toContain('Depotstand 4');
    expect(text(fixture)).toContain(READ_ONLY);
    expect(query(fixture, 'a[href="/bank"]')).toHaveLength(1);
  });

  it('asks nothing again when the page reloads the depot with the same link', async () => {
    const fixture = render();
    await load(fixture);
    // Nach einem Abruf lädt die Seite das Depot neu: neues Objekt, dieselbe Verbindung
    fixture.componentRef.setInput('depot', {
      ...LINKED,
      version: 5,
      bank_link: bankLink({ cash_account_id: 12 }),
    });
    await settle(fixture);
    const http = TestBed.inject(HttpTestingController);
    http.expectNone(CONNECTIONS);
    http.expectNone(SOURCES);
    http.expectNone(ACCOUNTS);
    http.expectNone(IMPORTS);
    expect(field(fixture, 'connection')).toContain('DKB privat');
    expect(fetchButton(fixture)).toBeDefined();
  });

  it('says when the cash stays and no state came from the bank yet', async () => {
    const fixture = render({
      depot: { ...LINKED, bank_link: bankLink() },
      history: [historyEntry({ version: 4, source: 'manual' })],
    });
    await load(fixture);
    expect(field(fixture, 'cash')).toContain('aus');
    expect(field(fixture, 'last-bank')).toContain('noch keiner');
  });

  it('opens the fetch for this depot and reports a finished one', async () => {
    const fixture = render();
    await load(fixture);
    const open = fakeDialog(sync({ state: 'done' }));
    let fetched = 0;
    fixture.componentInstance.fetched.subscribe(() => fetched++);
    fetchButton(fixture)!.click();
    await settle(fixture);
    expect(open).toHaveBeenCalledWith(
      SyncDialog,
      expect.objectContaining({
        data: {
          connection: expect.objectContaining({ id: 3 }),
          bank: 'DKB',
          depot: { id: 7, name: 'DKB-Depot', accountId: 11 },
        },
      }),
    );
    expect(fetched).toBe(1);
    // D9.6: der letzte Abruf neu
    TestBed.inject(HttpTestingController).expectOne(IMPORTS).flush([rejectedImport()]);
    await settle(fixture);
    expect(field(fixture, 'last-import')).toContain('Nicht übernommen');
  });

  it('reports nothing after a cancelled fetch', async () => {
    const fixture = render();
    await load(fixture);
    fakeDialog(sync({ state: 'cancelled' }));
    let fetched = 0;
    fixture.componentInstance.fetched.subscribe(() => fetched++);
    fetchButton(fixture)!.click();
    await settle(fixture);
    expect(fetched).toBe(0);
    TestBed.inject(HttpTestingController).expectNone(IMPORTS);
  });

  it('names the last fetch; taken over, it says no more', async () => {
    const fixture = render();
    await load(fixture);
    // Die Uhrzeit hängt von der Zeitzone des Rechners ab (CI: UTC)
    expect(field(fixture, 'last-import')).toMatch(/^Übernommen, Abruf vom 09\.12\.2026 \d\d:\d\d$/);
    expect(query(fixture, '[data-bank-import]')).toHaveLength(0);
  });

  it('names the rows the depot did not recognize, with their reason', async () => {
    const fixture = render();
    await load(fixture, undefined, [rejectedImport(3, 7)]);
    expect(field(fixture, 'last-import')).toMatch(/^Nicht übernommen, Abruf vom 09\.12\.2026 /);
    const notice = field(fixture, 'bank-import');
    expect(notice).toContain('2 Zeilen nicht erkannt');
    expect(notice).toContain('Die bisherigen Depotstände bleiben');
    expect(query(fixture, '[data-rejected] li').map((li) => li.textContent?.trim())).toEqual([
      'Zeile 3: Position ohne ISIN (Zeile 3)',
      'Zeile 7: Position ohne ISIN (Zeile 7)',
    ]);
  });

  it('folds the rows from three on', async () => {
    const fixture = render();
    await load(fixture, undefined, [rejectedImport(1, 2, 3)]);
    expect(query(fixture, '[data-rejected]')).toHaveLength(0);
    const toggle = query<HTMLButtonElement>(fixture, 'button[data-action="toggle-rows"]')[0];
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(toggle.textContent).toContain('Zeilen (3)');
    toggle.click();
    await settle(fixture);
    expect(query(fixture, '[data-rejected] li')).toHaveLength(3);
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
  });

  it('says how many rows the answer leaves out', async () => {
    const fixture = render();
    const item = { ...rejectedImport(1, 2), rejected_total: 60 };
    await load(fixture, undefined, [item]);
    query<HTMLButtonElement>(fixture, 'button[data-action="toggle-rows"]')[0]?.click();
    await settle(fixture);
    expect(field(fixture, 'bank-import')).toContain('60 Zeilen nicht erkannt');
    expect(field(fixture, 'more')).toBe('… und 58 weitere.');
  });

  it('names the message of a failed takeover and a newer fetch', async () => {
    const fixture = render();
    const failed = bankImport({
      outcome: 'failed',
      version: null,
      message: 'Höchstens 1000 Positionen je Depotstand',
    });
    await load(fixture, undefined, [failed]);
    expect(field(fixture, 'bank-import')).toBe(
      'Nicht übernommen: Höchstens 1000 Positionen je Depotstand. Die bisherigen Depotstände bleiben.',
    );

    TestBed.resetTestingModule();
    const outdated = render();
    await load(outdated, undefined, [bankImport({ outcome: 'outdated', version: null })]);
    expect(field(outdated, 'bank-import')).toContain('Ein neuerer Abruf war schon übernommen');
  });

  it('shows the remarks of the comparison', async () => {
    const fixture = render();
    const item = bankImport({
      warnings: ['Einstand ohne Währung als EUR übernommen (1 Position)'],
    });
    await load(fixture, undefined, [item]);
    expect(field(fixture, 'remarks')).toContain('Einstand ohne Währung als EUR übernommen');
  });

  it('shows nothing below the list for a fetch taken over without remarks', async () => {
    const fixture = render();
    await load(fixture);
    expect(query(fixture, 'app-bank-import')).toHaveLength(0);
  });

  it('names no fetch from before the current link (another account)', async () => {
    const fixture = render({
      depot: { ...LINKED, bank_link: bankLink({ linked_at: '2026-12-10T09:00:00+01:00' }) },
    });
    await load(fixture, undefined, [rejectedImport(3)]);
    expect(query(fixture, '[data-last-import]')).toHaveLength(0);
    expect(query(fixture, '[data-bank-import]')).toHaveLength(0);
  });

  it('folds the rows again for a new result', async () => {
    const fixture = render();
    await load(fixture, undefined, [rejectedImport(1, 2, 3)]);
    query<HTMLButtonElement>(fixture, 'button[data-action="toggle-rows"]')[0].click();
    await settle(fixture);
    expect(query(fixture, '[data-rejected] li')).toHaveLength(3);
    // Ein neuer Abruf aus dem Bereich: das neue Ergebnis wieder eingeklappt
    fakeDialog(sync({ state: 'done' }));
    fetchButton(fixture)!.click();
    await settle(fixture);
    TestBed.inject(HttpTestingController)
      .expectOne(IMPORTS)
      .flush([{ ...rejectedImport(4, 5, 6, 7), sync_id: 'f'.repeat(32) }]);
    await settle(fixture);
    expect(query(fixture, '[data-rejected]')).toHaveLength(0);
    expect(
      query(fixture, 'button[data-action="toggle-rows"]')[0].getAttribute('aria-expanded'),
    ).toBe('false');
  });

  it('works without the last fetch when the depots do not answer', async () => {
    const fixture = render();
    await load(fixture, undefined, 'error');
    expect(query(fixture, '[data-last-import]')).toHaveLength(0);
    expect(fetchButton(fixture)).toBeDefined();
  });

  it('offers no fetch for an archived depot', async () => {
    const fixture = render({ readonly: true });
    await load(fixture);
    expect(fetchButton(fixture)).toBeUndefined();
    expect(field(fixture, 'connection')).toContain('DKB privat');
  });

  it('offers no fetch on an ended connection', async () => {
    const fixture = render();
    await load(fixture, [connection({ id: 3, status: 'ended' })]);
    expect(fetchButton(fixture)).toBeUndefined();
    expect(text(fixture)).toContain('Die Bankverbindung ist beendet');
  });

  it('says when the bank connection is not available or gone', async () => {
    const fixture = render();
    await load(fixture, 'error');
    expect(fetchButton(fixture)).toBeUndefined();
    expect(text(fixture)).toContain('gerade nicht erreichbar');

    TestBed.resetTestingModule();
    const gone = render();
    await load(gone, [connection({ id: 4 })]);
    expect(fetchButton(gone)).toBeUndefined();
    expect(text(gone)).toContain('Die Bankverbindung gibt es nicht mehr');
  });

  it('explains every control and label (tests 1 and 2)', async () => {
    const fixture = render();
    await load(fixture, undefined, [rejectedImport(1, 2, 3)]);
    expect(controlsWithoutTooltip(fixture)).toEqual([]);
    expect(abbreviationsWithoutExplanation(fixture)).toEqual([]);
  });
});
