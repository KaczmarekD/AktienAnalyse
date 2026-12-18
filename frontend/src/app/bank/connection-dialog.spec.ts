// Dialog „Neue Bankverbindung“ und „Umbenennen“ (D9.4a, BANK-08): Bank, Anmeldename und Name;
// speichert selbst, bleibt bei einem Fehler offen und nennt den Grund.
import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { MATERIAL_ANIMATIONS } from '@angular/material/core';
import { MatDialog, MatDialogRef } from '@angular/material/dialog';

import type { BankConnection } from '../api/types.gen';
import { apiTestingProviders } from '../testing/api';
import { connection, DKB, TESTBANK } from '../testing/bank';
import { ConnectionDialog, ConnectionDialogData } from './connection-dialog';
import { lockedWithReason, tooltipOf } from '../testing/tooltips';

const CONNECTIONS = '/api/v1/bank/connections';

function open(data: ConnectionDialogData): MatDialogRef<ConnectionDialog, BankConnection> {
  TestBed.configureTestingModule({
    providers: [
      ...apiTestingProviders(),
      { provide: MATERIAL_ANIMATIONS, useValue: { animationsDisabled: true } },
    ],
  });
  const ref = TestBed.inject(MatDialog).open<
    ConnectionDialog,
    ConnectionDialogData,
    BankConnection
  >(ConnectionDialog, { data });
  TestBed.tick();
  return ref;
}

async function settle(): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await new Promise((resolve) => setTimeout(resolve));
    TestBed.tick();
  }
}

function field<T extends HTMLElement = HTMLInputElement>(name: string): T {
  return document.querySelector<T>(`mat-dialog-container [data-field="${name}"]`)!;
}

function type(name: string, value: string): void {
  const input = field(name);
  input.value = value;
  input.dispatchEvent(new Event('input'));
  TestBed.tick();
}

function save(): HTMLButtonElement {
  return document.querySelector<HTMLButtonElement>('mat-dialog-container [data-action="save"]')!;
}

function dialogText(): string {
  return document.querySelector('mat-dialog-container')?.textContent?.replace(/\s+/g, ' ') ?? '';
}

describe('ConnectionDialog', () => {
  afterEach(() => TestBed.inject(MatDialog).closeAll());

  it('creates a connection with bank, login name and name', async () => {
    const ref = open({ banks: [DKB, TESTBANK] });
    let closed: BankConnection | undefined;
    ref.afterClosed().subscribe((value) => (closed = value));
    expect(dialogText()).toContain('Neue Bankverbindung');
    expect(lockedWithReason(save())).toBe(true);
    expect(tooltipOf(save())).toContain('Erst einen Namen');

    const source = field<HTMLSelectElement>('source');
    source.value = 'fake-bank';
    source.dispatchEvent(new Event('change'));
    type('login-name', ' anna-tan ');
    type('label', 'Testbank');
    expect(lockedWithReason(save())).toBe(false);
    save().click();
    await settle();

    const request = TestBed.inject(HttpTestingController).expectOne(CONNECTIONS);
    expect(request.request.method).toBe('POST');
    expect(request.request.body).toEqual({
      source: 'fake-bank',
      login_name: 'anna-tan',
      label: 'Testbank',
    });
    const created = connection({ id: 7, source: 'fake-bank', login_name: 'anna-tan' });
    request.flush(created, { status: 201, statusText: 'Created' });
    await settle();
    expect(closed).toEqual(created);
  });

  it('keeps the login name out of the browser memory', () => {
    open({ banks: [DKB] });
    expect(field('login-name').getAttribute('autocomplete')).toBe('off');
    expect(field('login-name').getAttribute('maxlength')).toBe('64');
    expect(field('label').getAttribute('maxlength')).toBe('100');
  });

  it('stays open and names the reason when the access is already connected', async () => {
    const ref = open({ banks: [DKB] });
    type('login-name', 'anna.muster');
    type('label', 'DKB privat');
    save().click();
    await settle();
    TestBed.inject(HttpTestingController)
      .expectOne(CONNECTIONS)
      .flush(
        { detail: 'Dieser Zugang ist schon verbunden' },
        { status: 409, statusText: 'Conflict' },
      );
    await settle();
    expect(dialogText()).toContain('Dieser Zugang ist schon verbunden');
    expect(ref.getState()).toBe(0); // offen
  });

  it('asks whether the server is reachable without a reason', async () => {
    open({ banks: [DKB] });
    type('login-name', 'anna.muster');
    type('label', 'DKB privat');
    save().click();
    await settle();
    TestBed.inject(HttpTestingController)
      .expectOne(CONNECTIONS)
      .flush(null, { status: 503, statusText: 'Fehler' });
    await settle();
    expect(dialogText()).toContain('Ist der Server erreichbar?');
  });

  it('renames a connection without bank and login name', async () => {
    const current = connection({ id: 3 });
    const ref = open({ banks: [DKB], connection: current });
    let closed: BankConnection | undefined;
    ref.afterClosed().subscribe((value) => (closed = value));
    expect(dialogText()).toContain('Bankverbindung umbenennen');
    expect(field('source')).toBeNull();
    expect(field('login-name')).toBeNull();
    expect(field('label').value).toBe('DKB privat');
    type('label', 'DKB Familie');
    save().click();
    await settle();
    const request = TestBed.inject(HttpTestingController).expectOne(`${CONNECTIONS}/3`);
    expect(request.request.method).toBe('PUT');
    expect(request.request.body).toEqual({ label: 'DKB Familie' });
    request.flush({ ...current, label: 'DKB Familie' });
    await settle();
    expect(closed?.label).toBe('DKB Familie');
  });

  it('closes without saving on cancel', async () => {
    const ref = open({ banks: [DKB] });
    let closed: unknown = 'offen';
    ref.afterClosed().subscribe((value) => (closed = value));
    document
      .querySelector<HTMLButtonElement>('mat-dialog-container [data-action="cancel"]')!
      .click();
    await settle();
    expect(closed).toBeUndefined();
    TestBed.inject(HttpTestingController).expectNone(CONNECTIONS);
  });
});
