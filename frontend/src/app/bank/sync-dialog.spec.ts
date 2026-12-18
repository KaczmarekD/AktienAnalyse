// Dialog „Bestand abrufen“ (D9.4a, BANK-04, 06, 07): PIN nur im Feld und nur in einem sicheren
// Kontext, danach der Stand live: verbinden, Freigabe in der App mit Countdown, TAN, Abbrechen,
// am Ende die Konten oder der Grund. Den Stand fragt er im Takt ab; der WebSocket holt ihn sofort.
// Seit D9.4b ruft er auch für ein verknüpftes Depot ab und zeigt am Ende dessen neuen Depotstand
// mit dem Abgleich zum vorigen, oder warum keiner kam; seit D9.6 aus dem Ergebnis des Abrufs im
// Depot, mit den Zeilen, die das Depot nicht erkannt hat, und ihrem Grund.
import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { MATERIAL_ANIMATIONS } from '@angular/material/core';
import { MatDialog, MatDialogRef } from '@angular/material/dialog';
import { Dispatcher } from '@ngrx/signals/events';

import type { BankSync } from '../api/types.gen';
import { serverEvents } from '../shared/realtime/realtime.events';
import { apiTestingProviders } from '../testing/api';
import {
  account,
  bankImport,
  challenge,
  connection,
  historyEntry,
  rejectedImport,
  sync,
  SYNC_ID,
} from '../testing/bank';
import { READ_ONLY } from './controls';
import { SYNC_ENVIRONMENT, SyncDialog, SyncDialogData, SyncEnvironment } from './sync-dialog';
import { lockedWithReason, tooltipOf } from '../testing/tooltips';

const START = '/api/v1/bank/connections/3/syncs';
const SYNC = `/api/v1/bank/syncs/${SYNC_ID}`;
const PIN = '24680';
const NOW = new Date('2026-12-09T10:00:00+01:00').getTime();

function open(
  environment: Partial<SyncEnvironment> = {},
  extra: Partial<SyncDialogData> = {},
): MatDialogRef<SyncDialog, BankSync | undefined> {
  TestBed.configureTestingModule({
    providers: [
      ...apiTestingProviders(),
      { provide: MATERIAL_ANIMATIONS, useValue: { animationsDisabled: true } },
      {
        provide: SYNC_ENVIRONMENT,
        useValue: {
          pollMs: 3_600_000,
          tickMs: 3_600_000,
          takeoverMs: 3_600_000,
          now: () => NOW,
          secure: () => true,
          ...environment,
        },
      },
    ],
  });
  const ref = TestBed.inject(MatDialog).open<SyncDialog, SyncDialogData, BankSync | undefined>(
    SyncDialog,
    { data: { connection: connection({ id: 3 }), bank: 'DKB', ...extra } },
  );
  TestBed.tick();
  return ref;
}

async function settle(): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await new Promise((resolve) => setTimeout(resolve));
    TestBed.tick();
  }
}

function el<T extends Element = HTMLElement>(selector: string): T | null {
  return document.querySelector<T>(`mat-dialog-container ${selector}`);
}

function action(name: string): HTMLButtonElement | null {
  return el<HTMLButtonElement>(`button[data-action="${name}"]`);
}

function type(selector: string, value: string): void {
  const input = el<HTMLInputElement>(selector)!;
  input.value = value;
  input.dispatchEvent(new Event('input'));
  TestBed.tick();
}

/** Klick neben den Dialog (Escape wirkt gleich). */
async function clickBeside(): Promise<void> {
  document.querySelector<HTMLElement>('.cdk-overlay-backdrop')!.click();
  await settle();
}

/** Wie der Dialog sich geschlossen hat; ``'offen'``, solange er offen ist. */
function result(ref: MatDialogRef<SyncDialog, BankSync | undefined>): () => unknown {
  let closed: unknown = 'offen';
  ref.afterClosed().subscribe((value) => (closed = value));
  return () => closed;
}

/** Wartet, bis die nächste Abfrage im Takt (``pollMs: 5``) gestellt ist. */
function beat(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 30));
}

function dialogText(): string {
  return document.querySelector('mat-dialog-container')?.textContent?.replace(/\s+/g, ' ') ?? '';
}

/** Antwortet auf die eine erwartete Anfrage und gibt ihren Inhalt zurück. */
async function answer(url: string, body: object | null, status = 200): Promise<unknown> {
  await settle();
  const request = TestBed.inject(HttpTestingController).expectOne(url);
  const sent = request.request.body;
  if (status < 300) {
    request.flush(body, { status, statusText: 'OK' });
  } else {
    request.flush(body, { status, statusText: 'Fehler' });
  }
  await settle();
  return sent;
}

/** PIN eingeben, abrufen, der Server antwortet mit ``reply``. */
async function start(reply: BankSync = sync()): Promise<unknown> {
  type('input[data-field="pin"]', PIN);
  action('start')!.click();
  return answer(START, reply, 202);
}

describe('SyncDialog', () => {
  afterEach(() => TestBed.inject(MatDialog).closeAll());

  it('asks for the PIN in a field the browser does not remember', () => {
    open();
    const pin = el<HTMLInputElement>('input[data-field="pin"]')!;
    expect(pin.type).toBe('password');
    expect(pin.getAttribute('autocomplete')).toBe('off');
    expect(pin.getAttribute('maxlength')).toBe('64');
    expect(dialogText()).toContain('Bestand abrufen');
    expect(dialogText()).toContain('DKB privat');
    expect(dialogText()).toContain(READ_ONLY);
    expect(lockedWithReason(action('start')!)).toBe(true);
    expect(tooltipOf(action('start')!)).toBe('Erst die PIN eingeben.');
  });

  it('takes no PIN outside a secure context', () => {
    open({ secure: () => false });
    expect(el<HTMLInputElement>('input[data-field="pin"]')!.disabled).toBe(true);
    expect(dialogText()).toContain('nur über eine sichere Verbindung (HTTPS)');
    expect(lockedWithReason(action('start')!)).toBe(true);
    expect(tooltipOf(action('start')!)).toContain('HTTPS');
  });

  it('starts with the PIN and forgets it at once', async () => {
    open();
    const sent = await start();
    expect(sent).toEqual({ pin: PIN });
    expect(el('input[data-field="pin"]')).toBeNull();
    const values = Array.from(document.querySelectorAll('input')).map((input) => input.value);
    expect(values).not.toContain(PIN);
    expect(dialogText()).not.toContain(PIN);
    expect(dialogText()).toContain('Verbinde mit der Bank');
  });

  it('cannot be closed by accident while the fetch runs', async () => {
    const ref = open();
    const closed = result(ref);
    await start();
    await clickBeside();
    expect(closed()).toBe('offen');
    document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await settle();
    expect(closed()).toBe('offen');
  });

  it('closes beside the dialog before the start, without a result', async () => {
    const ref = open();
    const closed = result(ref);
    await clickBeside();
    expect(closed()).toBeUndefined();
  });

  it('keeps cancel off while the start is under way', async () => {
    const ref = open();
    const closed = result(ref);
    type('input[data-field="pin"]', PIN);
    action('start')!.click();
    await settle();
    expect(lockedWithReason(action('cancel')!)).toBe(true);
    await clickBeside();
    expect(closed()).toBe('offen');
    await answer(START, sync(), 202);
  });

  it('returns the result also when closed beside the dialog at the end', async () => {
    const ref = open();
    const closed = result(ref);
    await start(sync({ state: 'done', accounts: [account({ id: 11 })] }));
    await clickBeside();
    expect((closed() as BankSync).state).toBe('done');
  });

  it('cancels the fetch when the dialog goes away while it runs', async () => {
    const ref = open();
    await start(sync({ state: 'challenge', challenge: challenge() }));
    ref.close();
    await answer(`${SYNC}/cancel`, sync({ state: 'cancelled' }));
  });

  it('cancels a fetch whose start answers only after the dialog went away', async () => {
    const ref = open();
    type('input[data-field="pin"]', PIN);
    action('start')!.click();
    await settle();
    ref.close();
    await answer(START, sync(), 202);
    await answer(`${SYNC}/cancel`, sync({ state: 'cancelled' }));
  });

  it('closes when the session has ended (401)', async () => {
    const ref = open({ pollMs: 5 });
    const closed = result(ref);
    await start();
    await beat();
    await answer(SYNC, { detail: 'Nicht angemeldet' }, 401);
    expect(closed()).not.toBe('offen');
    // Ohne Sitzung bricht er nichts mehr ab
    TestBed.inject(HttpTestingController).expectNone(`${SYNC}/cancel`);
  });

  it('offers to close while the server does not answer', async () => {
    const ref = open({ pollMs: 5 });
    const closed = result(ref);
    await start();
    expect(action('close')).toBeNull();
    await beat();
    await answer(SYNC, { detail: 'nicht erreichbar' }, 503);
    expect(dialogText()).toContain('Der Stand ist gerade nicht abrufbar');
    expect(action('close')!.getAttribute('class')).toContain('mat-mdc-tooltip-trigger');
    action('close')!.click();
    await settle();
    expect(closed()).not.toBe('offen');
    await answer(`${SYNC}/cancel`, null, 503);
  });

  it('shows the approval in the app with its deadline', async () => {
    open();
    await start(sync({ state: 'challenge', challenge: challenge() }));
    expect(dialogText()).toContain('Bitte in der App der Bank freigeben');
    expect(dialogText()).toContain('Bitte den Abruf in der App der Bank freigeben.');
    expect(el('[data-countdown]')!.textContent).toContain('5:00');
    // Mit Nachfragen wartet der Dialog selbst
    expect(action('confirm')).toBeNull();
  });

  it('lets the user confirm the approval when the bank is not asked again', async () => {
    open();
    await start(sync({ state: 'challenge', challenge: challenge({ polling: false }) }));
    action('confirm')!.click();
    const sent = await answer(`${SYNC}/tan`, sync({ state: 'started' }));
    expect(sent).toEqual({});
    expect(dialogText()).toContain('Verbinde mit der Bank');
  });

  it('confirms the same approval only once', async () => {
    open({ pollMs: 5 });
    const waiting = sync({ state: 'challenge', challenge: challenge({ polling: false }) });
    await start(waiting);
    action('confirm')!.click();
    // Der Adapter arbeitet noch: derselbe Stand kommt zurück
    await answer(`${SYNC}/tan`, waiting);
    expect(action('confirm')).toBeNull();
    expect(dialogText()).toContain('Antwort gesendet');
    // Eine neue Freigabe darf wieder bestätigt werden
    await beat();
    await answer(
      SYNC,
      sync({
        state: 'challenge',
        changed_at: '2026-12-09T10:01:00+01:00',
        challenge: challenge({ polling: false, number: 2 }),
      }),
    );
    expect(action('confirm')).not.toBeNull();
    expect(dialogText()).not.toContain('Antwort gesendet');
  });

  it('asks for the TAN with text and image and forgets it after sending', async () => {
    open();
    await start(
      sync({
        state: 'challenge',
        challenge: challenge({
          kind: 'tan',
          text: 'Bitte die TAN eingeben.',
          has_image: true,
          image: 'iVBORw0KGgo=',
        }),
      }),
    );
    expect(dialogText()).toContain('Bitte die TAN eingeben.');
    expect(el<HTMLImageElement>('img[data-challenge-image]')!.getAttribute('src')).toBe(
      'data:image/png;base64,iVBORw0KGgo=',
    );
    const tan = el<HTMLInputElement>('input[data-field="tan"]')!;
    expect(tan.getAttribute('autocomplete')).toBe('off');
    type('input[data-field="tan"]', '654321');
    action('send-tan')!.click();
    const sent = await answer(`${SYNC}/tan`, sync({ state: 'started' }));
    expect(sent).toEqual({ tan: '654321' });
    expect(el('input[data-field="tan"]')).toBeNull();
    expect(dialogText()).not.toContain('654321');
  });

  it('fetches the state at once when the WebSocket reports progress', async () => {
    open();
    await start();
    TestBed.inject(Dispatcher).dispatch(
      serverEvents.event({
        op: 'event',
        topic: 'user:2',
        type: 'bank.sync.progressed',
        seq: null,
        data: { syncId: SYNC_ID, state: 'challenge', changedAt: '2026-12-09T10:00:02+01:00' },
      }),
    );
    await answer(SYNC, sync({ state: 'challenge', challenge: challenge() }));
    expect(dialogText()).toContain('Bitte in der App der Bank freigeben');
  });

  it('ignores progress of other fetches', async () => {
    open();
    await start();
    TestBed.inject(Dispatcher).dispatch(
      serverEvents.event({
        op: 'event',
        topic: 'user:2',
        type: 'bank.sync.progressed',
        seq: null,
        data: { syncId: 'f'.repeat(32), state: 'done', changedAt: '2026-12-09T10:00:02+01:00' },
      }),
    );
    await settle();
    TestBed.inject(HttpTestingController).expectNone(SYNC);
  });

  it('asks the server in a steady beat while the fetch runs', async () => {
    open({ pollMs: 5 });
    await start();
    await new Promise((resolve) => setTimeout(resolve, 30));
    await answer(SYNC, sync({ state: 'done', accounts: [account({ id: 11 })] }));
    expect(dialogText()).toContain('…7890');
    await new Promise((resolve) => setTimeout(resolve, 30));
    await settle();
    TestBed.inject(HttpTestingController).expectNone(SYNC);
  });

  it('shows the accounts at the end and closes with the result', async () => {
    const ref = open();
    let closed: BankSync | undefined;
    ref.afterClosed().subscribe((value) => (closed = value));
    await start(
      sync({
        state: 'done',
        accounts: [account({ id: 11 }), account({ id: 12, kind: 'cash', masked: '…6677' })],
      }),
    );
    expect(dialogText()).toContain('Abgerufen');
    expect(dialogText()).toContain('…7890');
    expect(dialogText()).toContain('Depotkonto');
    expect(dialogText()).toContain('…6677');
    expect(dialogText()).toContain('Verrechnungskonto');
    expect(action('abort')).toBeNull();
    action('close')!.click();
    await settle();
    expect(closed?.state).toBe('done');
  });

  it('names the reason of a failed fetch, from the bank or by its kind', async () => {
    open();
    await start(
      sync({
        state: 'failed',
        reason: 'auth',
        text: 'Die Bank hat die Anmeldung abgelehnt. Bitte Anmeldename und PIN prüfen.',
      }),
    );
    expect(dialogText()).toContain('Abruf gescheitert');
    expect(dialogText()).toContain('Bitte Anmeldename und PIN prüfen.');
  });

  it('explains a timeout without text from the bank', async () => {
    open();
    await start(sync({ state: 'failed', reason: 'sca_timeout', text: null }));
    expect(dialogText()).toContain('Die Freigabe kam nicht rechtzeitig.');
  });

  it('cancels a running fetch', async () => {
    const ref = open();
    const closed = result(ref);
    await start(sync({ state: 'challenge', challenge: challenge() }));
    action('abort')!.click();
    await answer(`${SYNC}/cancel`, sync({ state: 'cancelled' }));
    expect(dialogText()).toContain('Abgebrochen');
    await clickBeside();
    expect((closed() as BankSync).state).toBe('cancelled');
  });

  it('names why the fetch did not start and clears the PIN', async () => {
    open();
    type('input[data-field="pin"]', PIN);
    action('start')!.click();
    await answer(START, { detail: 'Höchstens drei Abrufe je Stunde' }, 429);
    expect(dialogText()).toContain('Höchstens drei Abrufe');
    expect(el<HTMLInputElement>('input[data-field="pin"]')!.value).toBe('');
    expect(lockedWithReason(action('start')!)).toBe(true);
  });

  it('gives up when the fetch is gone', async () => {
    open({ pollMs: 5 });
    await start();
    await new Promise((resolve) => setTimeout(resolve, 30));
    await answer(SYNC, { detail: 'Abruf nicht gefunden' }, 404);
    expect(dialogText()).toContain('Diesen Abruf gibt es nicht mehr');
    await new Promise((resolve) => setTimeout(resolve, 30));
    await settle();
    TestBed.inject(HttpTestingController).expectNone(SYNC);
  });

  it('gives every button a tooltip', async () => {
    open();
    await start(sync({ state: 'challenge', challenge: challenge({ polling: false }) }));
    const buttons = Array.from(document.querySelectorAll('mat-dialog-container button'));
    expect(buttons.length).toBeGreaterThan(1);
    for (const button of buttons) {
      expect(button.classList.contains('mat-mdc-tooltip-trigger'), button.textContent).toBe(true);
    }
  });
});

describe('SyncDialog for a linked depot (D9.4b, D9.6)', () => {
  const HISTORY = '/api/v1/depots/7/history';
  const IMPORTS = `/api/v1/depots/7/bank-imports?sync_id=${SYNC_ID}&limit=1`;
  const LINKED: Partial<SyncDialogData> = {
    depot: { id: 7, name: 'DKB-Depot', accountId: 11 },
  };
  const DONE = sync({
    state: 'done',
    accounts: [account({ id: 11 }), account({ id: 12, kind: 'cash', masked: '…6677' })],
  });
  const BEFORE = [historyEntry({ version: 4, source: 'manual' })];

  afterEach(() => TestBed.inject(MatDialog).closeAll());

  /** Wie ``start``; vor dem Abruf fragt der Dialog nichts weiter. */
  async function startDepot(reply: BankSync): Promise<unknown> {
    type('input[data-field="pin"]', PIN);
    action('start')!.click();
    expect(el<HTMLInputElement>('input[data-field="pin"]')!.value).toBe('');
    return answer(START, reply, 202);
  }

  it('names the depot the holdings go to', () => {
    open({}, LINKED);
    expect(dialogText()).toContain('Für das Depot „DKB-Depot“');
  });

  it('shows the new depot state from the bank and what changed against the one before', async () => {
    const closed = result(open({}, LINKED));
    expect(await startDepot(DONE)).toEqual({ pin: PIN });
    await answer(IMPORTS, [bankImport({ version: 5 })]);
    await answer(HISTORY, [historyEntry({ version: 5 }), ...BEFORE]);
    expect(dialogText()).toContain('Neuer Depotstand 5 in „DKB-Depot“: 1 neu, 1 geändert');
    expect(dialogText()).toContain('1 neu, 1 geändert, 0 entfallen, 1 gleich');
    action('close')!.click();
    await settle();
    expect((closed() as BankSync).state).toBe('done');
  });

  it('names the new depot state without the comparison when the history does not answer', async () => {
    open({}, LINKED);
    await startDepot(DONE);
    await answer(IMPORTS, [bankImport({ version: 5 })]);
    await answer(HISTORY, { detail: 'portfolio nicht erreichbar' }, 503);
    expect(dialogText()).toContain('Neuer Depotstand 5 in „DKB-Depot“.');
    expect(dialogText()).not.toContain('geändert');
    expect(lockedWithReason(action('close')!)).toBe(false);
  });

  it('names the rows the depot did not recognize, with their reason', async () => {
    open({}, LINKED);
    await startDepot(DONE);
    await answer(IMPORTS, [rejectedImport(3)]);
    expect(dialogText()).toContain('Nicht übernommen: 1 Zeile nicht erkannt');
    expect(dialogText()).toContain('Die bisherigen Depotstände bleiben');
    expect(el('[data-rejected] [data-line="3"]')?.textContent).toContain(
      'Position ohne ISIN (Zeile 3)',
    );
    expect(dialogText()).not.toContain('Neuer Depotstand');
    expect(lockedWithReason(action('close')!)).toBe(false);
    await settle();
    TestBed.inject(HttpTestingController).expectNone(HISTORY);
  });

  it('shows all rows in the dialog and says how many the answer leaves out', async () => {
    open({}, LINKED);
    await startDepot(DONE);
    await answer(IMPORTS, [{ ...rejectedImport(1, 2, 3, 4), rejected_total: 9 }]);
    expect(document.querySelectorAll('mat-dialog-container [data-rejected] li')).toHaveLength(4);
    expect(action('toggle-rows')).toBeNull();
    expect(el('[data-more]')?.textContent).toContain('… und 5 weitere.');
  });

  it('names the message of a failed takeover', async () => {
    open({}, LINKED);
    await startDepot(DONE);
    const failed = bankImport({ outcome: 'failed', version: null, message: 'Zu viele Positionen' });
    await answer(IMPORTS, [failed]);
    expect(dialogText()).toContain('Nicht übernommen: Zu viele Positionen.');
  });

  it('says when a newer fetch was already taken over', async () => {
    open({}, LINKED);
    await startDepot(DONE);
    await answer(IMPORTS, [bankImport({ outcome: 'outdated', version: null })]);
    expect(dialogText()).toContain('Ein neuerer Abruf war schon übernommen');
  });

  it('shows the remarks of the comparison', async () => {
    open({}, LINKED);
    await startDepot(DONE);
    const remark = 'Ohne Einstand in der Datei, der bisherige bleibt (1 Position)';
    await answer(IMPORTS, [bankImport({ warnings: [remark] })]);
    await answer(HISTORY, [historyEntry({ version: 5 }), ...BEFORE]);
    expect(el('[data-remarks]')?.textContent).toContain(remark);
  });

  it('stays open while it waits, and closes once the result is there', async () => {
    const closed = result(open({ pollMs: 5 }, LINKED));
    await startDepot(DONE);
    await answer(IMPORTS, []);
    expect(lockedWithReason(action('close')!)).toBe(true);
    expect(tooltipOf(action('close')!)).toContain('Wartet, bis das Depot');
    action('close')!.click();
    await clickBeside();
    expect(closed()).toBe('offen');
    await beat();
    await answer(IMPORTS, [rejectedImport()]);
    expect(lockedWithReason(action('close')!)).toBe(false);
    await clickBeside();
    expect((closed() as BankSync).state).toBe('done');
  });

  it('waits in a steady beat until the depot has a result for this fetch', async () => {
    open({ pollMs: 5 }, LINKED);
    await startDepot(DONE);
    await answer(IMPORTS, []);
    expect(dialogText()).toContain('Das Depot übernimmt den Bestand');
    await beat();
    await answer(IMPORTS, [bankImport({ version: 5 })]);
    await answer(HISTORY, [
      historyEntry({ version: 5, positions: 2, added: 0, changed: 0 }),
      ...BEFORE,
    ]);
    expect(dialogText()).toContain('Neuer Depotstand 5');
    expect(dialogText()).toContain('0 neu, 0 geändert, 0 entfallen, 2 gleich');
    await beat();
    await settle();
    TestBed.inject(HttpTestingController).expectNone(IMPORTS);
  });

  it('says so when no result comes in time', async () => {
    // Frist sofort um, die Sicherung gegen hängende Anfragen (takeoverMs + pollMs) erst später
    open({ pollMs: 200, takeoverMs: 0 }, LINKED);
    await startDepot(DONE);
    await answer(IMPORTS, []);
    expect(dialogText()).toContain('Noch kein Ergebnis in „DKB-Depot“');
    expect(dialogText()).toContain('nach dem Neuladen der Seite');
    expect(lockedWithReason(action('close')!)).toBe(false);
    await beat();
    await settle();
    TestBed.inject(HttpTestingController).expectNone(IMPORTS);
  });

  it('says the depots were unreachable when no request answered', async () => {
    open({ pollMs: 200, takeoverMs: 0 }, LINKED);
    await startDepot(DONE);
    await answer(IMPORTS, { detail: 'portfolio nicht erreichbar' }, 503);
    expect(dialogText()).toContain('Die Depots sind gerade nicht erreichbar');
    expect(dialogText()).not.toContain('Noch kein Ergebnis');
  });

  it('gives up when a request hangs', async () => {
    open({ pollMs: 5, takeoverMs: 0 }, LINKED);
    await startDepot(DONE);
    await settle();
    const hanging = TestBed.inject(HttpTestingController).expectOne(IMPORTS);
    await beat();
    await settle();
    expect(dialogText()).toContain('Die Depots sind gerade nicht erreichbar');
    expect(lockedWithReason(action('close')!)).toBe(false);
    // Kommt die Antwort doch noch, bleibt es dabei
    hanging.flush([bankImport({ version: 5 })]);
    await settle();
    expect(dialogText()).not.toContain('Neuer Depotstand');
  });

  it('says so when the bank did not name the linked depot account', async () => {
    open({}, LINKED);
    await startDepot(sync({ state: 'done', accounts: [account({ id: 12, kind: 'cash' })] }));
    expect(dialogText()).toContain('hat das verknüpfte Depotkonto nicht genannt');
    await settle();
    TestBed.inject(HttpTestingController).expectNone(IMPORTS);
  });

  it('looks for no result after a failed fetch', async () => {
    open({}, LINKED);
    await startDepot(sync({ state: 'failed', reason: 'auth' }));
    await settle();
    TestBed.inject(HttpTestingController).expectNone(IMPORTS);
  });

  it('looks for no result without a linked depot (bank page)', async () => {
    open();
    await start(DONE);
    TestBed.inject(HttpTestingController).expectNone((request) => request.url.includes('/depots/'));
    expect(dialogText()).not.toContain('Depotstand');
  });

  it('stops waiting when the dialog goes away (navigation)', async () => {
    // Ein langsamer Takt: Die nächste Abfrage darf vor dem Schließen noch nicht gestellt sein
    open({ pollMs: 60 }, LINKED);
    await startDepot(DONE);
    await answer(IMPORTS, []);
    TestBed.inject(MatDialog).closeAll();
    await settle();
    await new Promise((resolve) => setTimeout(resolve, 120));
    await settle();
    TestBed.inject(HttpTestingController).expectNone(IMPORTS);
  });

  it('closes when the session ends while it waits (401)', async () => {
    const closed = result(open({}, LINKED));
    await startDepot(DONE);
    await answer(IMPORTS, null, 401);
    expect((closed() as BankSync).state).toBe('done');
  });

  it('gives every button a tooltip with a result', async () => {
    open({}, LINKED);
    await startDepot(DONE);
    await answer(IMPORTS, [rejectedImport(3)]);
    const buttons = Array.from(document.querySelectorAll('mat-dialog-container button'));
    expect(buttons.length).toBeGreaterThan(0);
    for (const button of buttons) {
      expect(button.classList.contains('mat-mdc-tooltip-trigger'), button.textContent).toBe(true);
    }
  });
});
