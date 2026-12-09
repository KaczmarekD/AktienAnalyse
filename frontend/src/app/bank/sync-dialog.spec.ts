// Dialog „Bestand abrufen“ (D9.4a, BANK-04, 06, 07): PIN nur im Feld und nur in einem sicheren
// Kontext, danach der Stand live: verbinden, Freigabe in der App mit Countdown, TAN, Abbrechen,
// am Ende die Konten oder der Grund. Den Stand fragt er im Takt ab; der WebSocket holt ihn sofort.
import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { MATERIAL_ANIMATIONS } from '@angular/material/core';
import { MatDialog, MatDialogRef } from '@angular/material/dialog';
import { Dispatcher } from '@ngrx/signals/events';

import type { BankSync } from '../api/types.gen';
import { serverEvents } from '../shared/realtime/realtime.events';
import { apiTestingProviders } from '../testing/api';
import { account, challenge, connection, sync, SYNC_ID } from '../testing/bank';
import { READ_ONLY } from './controls';
import { SYNC_ENVIRONMENT, SyncDialog, SyncDialogData, SyncEnvironment } from './sync-dialog';

const START = '/api/v1/bank/connections/3/syncs';
const SYNC = `/api/v1/bank/syncs/${SYNC_ID}`;
const PIN = '24680';
const NOW = new Date('2026-12-09T10:00:00+01:00').getTime();

function open(
  environment: Partial<SyncEnvironment> = {},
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
          now: () => NOW,
          secure: () => true,
          ...environment,
        },
      },
    ],
  });
  const ref = TestBed.inject(MatDialog).open<SyncDialog, SyncDialogData, BankSync | undefined>(
    SyncDialog,
    { data: { connection: connection({ id: 3 }), bank: 'DKB' } },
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
    expect(action('start')!.disabled).toBe(true);
  });

  it('takes no PIN outside a secure context', () => {
    open({ secure: () => false });
    expect(el<HTMLInputElement>('input[data-field="pin"]')!.disabled).toBe(true);
    expect(dialogText()).toContain('nur über eine sichere Verbindung (HTTPS)');
    expect(action('start')!.disabled).toBe(true);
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
    expect(action('cancel')!.disabled).toBe(true);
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
    expect(action('start')!.disabled).toBe(true);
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
