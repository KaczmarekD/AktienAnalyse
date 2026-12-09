// Bankverbindungen (D9.4a, BANK-06 bis 08): je Verbindung eine Karte mit Bank, Anmeldename,
// Status und den Konten (nur maskiert); anlegen, umbenennen, beenden (mit Rückfrage) und den
// Bestand abrufen. Überall der Satz, dass das System nur liest.
import { HttpTestingController } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MATERIAL_ANIMATIONS } from '@angular/material/core';
import { MatDialog } from '@angular/material/dialog';

import type { BankConnection } from '../api/types.gen';
import { apiTestingProviders, query, respond, text } from '../testing/api';
import { me, provideAuthTesting } from '../testing/auth';
import { account, connection, DKB, PP_FILE, TESTBANK } from '../testing/bank';
import {
  abbreviationsWithoutExplanation,
  controlsWithoutTooltip,
  headersWithoutScope,
} from '../testing/tooltips';
import { BankPage } from './bank-page';
import { READ_ONLY } from './controls';

const CONNECTIONS = '/api/v1/bank/connections';
const SOURCES = '/api/v1/bank/sources';

type Fixture = ComponentFixture<BankPage>;

const ACTIVE = connection({ id: 3 });
const ENDED = connection({
  id: 4,
  label: 'Testbank alt',
  login_name: 'anna-tan',
  source: 'fake-bank',
  status: 'ended',
  status_at: '2026-12-05T18:00:00+01:00',
});

function render(): Fixture {
  TestBed.configureTestingModule({
    providers: [
      ...apiTestingProviders(),
      provideAuthTesting({ user: me() }),
      { provide: MATERIAL_ANIMATIONS, useValue: { animationsDisabled: true } },
    ],
  });
  return TestBed.createComponent(BankPage);
}

/** Der Client stellt Anfragen erst nach einem Makrotask; danach zeichnet die Ansicht neu. */
async function settle(fixture: Fixture): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await new Promise((resolve) => setTimeout(resolve));
    TestBed.tick();
    fixture.detectChanges();
  }
}

/** Quellen und Verbindungen, danach die Konten je Karte. */
async function load(
  fixture: Fixture,
  connections: BankConnection[] = [ACTIVE, ENDED],
  sources = [DKB, TESTBANK, PP_FILE],
): Promise<void> {
  TestBed.tick();
  TestBed.inject(HttpTestingController).expectOne(SOURCES).flush(sources);
  await respond(fixture, CONNECTIONS, connections);
  await settle(fixture);
  const http = TestBed.inject(HttpTestingController);
  for (const item of connections) {
    http
      .expectOne(`${CONNECTIONS}/${item.id}/accounts`)
      .flush(
        item.id === 3
          ? [account({ id: 11 }), account({ id: 12, kind: 'cash', masked: '…6677' })]
          : [],
      );
  }
  await settle(fixture);
}

/** Beantwortet die eine Anfrage nach einem Klick (über den Client, nicht über eine Resource). */
async function answer(
  fixture: Fixture,
  url: string,
  body: object | null,
  status = 200,
): Promise<void> {
  await settle(fixture);
  const request = TestBed.inject(HttpTestingController).expectOne(url);
  if (status === 200) {
    request.flush(body);
  } else {
    request.flush(body, { status, statusText: 'Fehler' });
  }
  await settle(fixture);
}

function card(fixture: Fixture, id: number): string {
  return (query(fixture, `[data-connection="${id}"]`)[0]?.textContent ?? '').replace(/\s+/g, ' ');
}

function button(fixture: Fixture, id: number, action: string): HTMLButtonElement | undefined {
  return query<HTMLButtonElement>(
    fixture,
    `[data-connection="${id}"] button[data-action="${action}"]`,
  )[0];
}

function dialogText(): string {
  return document.querySelector('mat-dialog-container')?.textContent?.replace(/\s+/g, ' ') ?? '';
}

describe('BankPage', () => {
  afterEach(() => TestBed.inject(MatDialog).closeAll());

  it('shows one card per connection with bank, login name, status and masked accounts', async () => {
    const fixture = render();
    await load(fixture);
    const active = card(fixture, 3);
    expect(active).toContain('DKB privat');
    expect(active).toContain('DKB');
    expect(active).toContain('anna.muster');
    expect(active).toContain('aktiv');
    expect(active).toContain('…7890');
    expect(active).toContain('Depotkonto');
    expect(active).toContain('…6677');
    expect(active).toContain('Verrechnungskonto');
    expect(active).toContain(READ_ONLY);
    const ended = card(fixture, 4);
    expect(ended).toContain('Testbank (ohne echte Bank)');
    expect(ended).toContain('beendet');
    expect(ended).toContain('Keine Konten.');
    expect(ended).not.toContain('Noch keine Konten.');
  });

  it('shows no account number in full', async () => {
    const fixture = render();
    await load(fixture);
    expect(text(fixture)).not.toMatch(/\d{5,}/);
  });

  it('says on the page that the system only reads', async () => {
    const fixture = render();
    await load(fixture, []);
    expect(query(fixture, '[data-read-only="page"]')[0].textContent).toContain(READ_ONLY);
    expect(text(fixture)).toContain('Noch keine Bankverbindung.');
  });

  it('offers only the actions that fit the status', async () => {
    const fixture = render();
    await load(fixture);
    expect(button(fixture, 3, 'sync')).toBeDefined();
    expect(button(fixture, 3, 'rename')).toBeDefined();
    expect(button(fixture, 3, 'end')).toBeDefined();
    expect(query(fixture, '[data-connection="4"] button')).toHaveLength(0);
  });

  it('offers a new connection only with a bank on offer', async () => {
    const fixture = render();
    await load(fixture, [], [PP_FILE]);
    const create = query<HTMLButtonElement>(fixture, 'button[data-action="create"]')[0];
    expect(create.disabled).toBe(true);
    expect(text(fixture)).toContain('Gerade ist keine Bank angeboten.');
  });

  it('creates a connection with a bank, never with a file format', async () => {
    const fixture = render();
    await load(fixture, []);
    query<HTMLButtonElement>(fixture, 'button[data-action="create"]')[0].click();
    await settle(fixture);
    expect(dialogText()).toContain('Neue Bankverbindung');
    const options = Array.from(
      document.querySelectorAll<HTMLOptionElement>(
        'mat-dialog-container [data-field="source"] option',
      ),
    ).map((option) => option.textContent?.trim());
    expect(options).toEqual(['DKB', 'Testbank (ohne echte Bank)']);
  });

  it('reloads after a new connection and says so', async () => {
    const fixture = render();
    await load(fixture, []);
    query<HTMLButtonElement>(fixture, 'button[data-action="create"]')[0].click();
    await settle(fixture);
    const dialog = document.querySelector('mat-dialog-container')!;
    const login = dialog.querySelector<HTMLInputElement>('[data-field="login-name"]')!;
    login.value = 'anna.muster';
    login.dispatchEvent(new Event('input'));
    const label = dialog.querySelector<HTMLInputElement>('[data-field="label"]')!;
    label.value = 'DKB privat';
    label.dispatchEvent(new Event('input'));
    await settle(fixture);
    dialog.querySelector<HTMLButtonElement>('[data-action="save"]')!.click();
    await answer(fixture, CONNECTIONS, ACTIVE);
    await answer(fixture, CONNECTIONS, [ACTIVE]);
    TestBed.inject(HttpTestingController).expectOne(`${CONNECTIONS}/3/accounts`).flush([]);
    await settle(fixture);
    expect(text(fixture)).toContain('Bankverbindung angelegt.');
    expect(card(fixture, 3)).toContain('Noch keine Konten.');
  });

  it('ends a connection only after asking', async () => {
    const fixture = render();
    await load(fixture);
    const dialogs = TestBed.inject(MatDialog);
    button(fixture, 3, 'end')!.click();
    await settle(fixture);
    expect(dialogText()).toContain('Bankverbindung beenden?');
    document
      .querySelector<HTMLButtonElement>('mat-dialog-container [data-action="cancel"]')!
      .click();
    await settle(fixture);
    expect(dialogs.openDialogs).toHaveLength(0);
    TestBed.inject(HttpTestingController).expectNone(`${CONNECTIONS}/3/end`);

    button(fixture, 3, 'end')!.click();
    await settle(fixture);
    document
      .querySelector<HTMLButtonElement>('mat-dialog-container [data-action="confirm"]')!
      .click();
    await answer(fixture, `${CONNECTIONS}/3/end`, { ...ACTIVE, status: 'ended' });
    await answer(fixture, CONNECTIONS, [{ ...ACTIVE, status: 'ended' }]);
    expect(text(fixture)).toContain('Bankverbindung beendet.');
  });

  it('names the reason when ending fails', async () => {
    const fixture = render();
    await load(fixture);
    button(fixture, 3, 'end')!.click();
    await settle(fixture);
    document
      .querySelector<HTMLButtonElement>('mat-dialog-container [data-action="confirm"]')!
      .click();
    await answer(fixture, `${CONNECTIONS}/3/end`, { detail: 'Bankverbindung nicht gefunden' }, 404);
    expect(text(fixture)).toContain('Das hat nicht geklappt. Bankverbindung nicht gefunden.');
  });

  it('opens the dialog to rename with the current name', async () => {
    const fixture = render();
    await load(fixture);
    button(fixture, 3, 'rename')!.click();
    await settle(fixture);
    expect(dialogText()).toContain('Bankverbindung umbenennen');
    expect(
      document.querySelector<HTMLInputElement>('mat-dialog-container [data-field="label"]')!.value,
    ).toBe('DKB privat');
    expect(document.querySelector('mat-dialog-container [data-field="source"]')).toBeNull();
  });

  it('opens the dialog to fetch the holdings with the bank and the read-only sentence', async () => {
    const fixture = render();
    await load(fixture);
    button(fixture, 3, 'sync')!.click();
    await settle(fixture);
    expect(dialogText()).toContain('Bestand abrufen');
    expect(dialogText()).toContain('DKB privat');
    expect(dialogText()).toContain(READ_ONLY);
    expect(document.querySelector('mat-dialog-container input[data-field="pin"]')).not.toBeNull();
  });

  it('reloads the accounts after a finished fetch', async () => {
    const fixture = render();
    await load(fixture);
    const dialogs = TestBed.inject(MatDialog);
    button(fixture, 3, 'sync')!.click();
    await settle(fixture);
    dialogs.openDialogs[0].close({ state: 'done' });
    await settle(fixture);
    TestBed.inject(HttpTestingController)
      .expectOne(`${CONNECTIONS}/3/accounts`)
      .flush([account({ id: 11 }), account({ id: 13, masked: '…3210' })]);
    await settle(fixture);
    expect(card(fixture, 3)).toContain('…3210');
  });

  it('shows an error when depot-gateway is not reachable', async () => {
    const fixture = render();
    TestBed.tick();
    TestBed.inject(HttpTestingController)
      .expectOne(SOURCES)
      .flush(null, { status: 503, statusText: 'Fehler' });
    await respond(fixture, CONNECTIONS, null, 503);
    expect(text(fixture)).toContain('Der Server oder seine Datenbank ist nicht erreichbar.');
  });

  it('explains every control and badge (tests 1 and 2)', async () => {
    const fixture = render();
    await load(fixture);
    expect(controlsWithoutTooltip(fixture)).toEqual([]);
    expect(headersWithoutScope(fixture)).toEqual([]);
    expect(abbreviationsWithoutExplanation(fixture)).toEqual([]);
  });
});
