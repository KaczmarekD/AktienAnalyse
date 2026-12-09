// Bereich „Bank“ im Depot (D9.4b, BANK-06 bis 08): Verbindung, Depotkonto, Kasse und der letzte
// Stand von der Bank; „Bestand von der Bank abrufen“ öffnet den Abruf für dieses Depot. Nicht bei
// einem archivierten Depot, einer beendeten oder fehlenden Verbindung.
import { HttpTestingController } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MATERIAL_ANIMATIONS } from '@angular/material/core';
import { MatDialog } from '@angular/material/dialog';
import { of } from 'rxjs';
import { vi } from 'vitest';

import type { BankConnection, BankSync, Depot, HistoryEntry } from '../api/types.gen';
import { READ_ONLY } from '../bank/controls';
import { SyncDialog } from '../bank/sync-dialog';
import { apiTestingProviders, query, text } from '../testing/api';
import { me, provideAuthTesting } from '../testing/auth';
import { account, bankLink, connection, DKB, historyEntry, sync } from '../testing/bank';
import { depot } from '../testing/depots';
import { abbreviationsWithoutExplanation, controlsWithoutTooltip } from '../testing/tooltips';
import { BankPanel } from './bank-panel';

const CONNECTIONS = '/api/v1/bank/connections';
const SOURCES = '/api/v1/bank/sources';
const ACCOUNTS = '/api/v1/bank/connections/3/accounts';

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

/** Verbindungen (``'error'`` für 503), Quellen und die Konten der Verbindung 3. */
async function load(
  fixture: Fixture,
  connections: BankConnection[] | 'error' = [connection({ id: 3 })],
): Promise<void> {
  fixture.detectChanges();
  TestBed.tick();
  const http = TestBed.inject(HttpTestingController);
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
          depot: { id: 7, name: 'DKB-Depot', version: 4, accountId: 11 },
        },
      }),
    );
    expect(fetched).toBe(1);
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
    await load(fixture);
    expect(controlsWithoutTooltip(fixture)).toEqual([]);
    expect(abbreviationsWithoutExplanation(fixture)).toEqual([]);
  });
});
