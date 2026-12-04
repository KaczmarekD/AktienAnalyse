// Berichte (D7.6b, BER-01 bis BER-08): je Abo eine Karte mit Termin, Status, Depots, Bausteinen,
// Adresse und nächstem Termin; Vorschau und Archiv abgeschottet im iframe; „Jetzt senden“ mit
// Rückmeldung (auch 429); Pausieren, Fortsetzen und Beenden (mit Rückfrage).
import { HttpTestingController } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MATERIAL_ANIMATIONS } from '@angular/material/core';
import { MatDialog } from '@angular/material/dialog';

import { apiTestingProviders, query, respond, text } from '../testing/api';
import { me, provideAuthTesting } from '../testing/auth';
import { depot } from '../testing/depots';
import { digestDocument, digestSummary, subscription } from '../testing/reports';
import {
  abbreviationsWithoutExplanation,
  controlsWithoutTooltip,
  headersWithoutScope,
} from '../testing/tooltips';
import { ReportsPage } from './reports-page';

const SUBS = '/api/v1/report-subscriptions';
const DEPOTS = '/api/v1/depots';
const DIGESTS = '/api/v1/digests';

type Fixture = ComponentFixture<ReportsPage>;

const ACTIVE = subscription({ id: 4, depot_ids: [1, 2], alerts: true });
const PAUSED = subscription({
  id: 5,
  status: 'paused',
  next_due: null,
  recipient: null,
  modules: ['market'],
  schedule: { kind: 'daily', at: '06:30:00', timezone: 'Europe/Berlin' },
});
const ENDED = subscription({ id: 6, status: 'ended', next_due: null });

function render(): Fixture {
  TestBed.configureTestingModule({
    providers: [
      ...apiTestingProviders(),
      provideAuthTesting({ user: me() }),
      { provide: MATERIAL_ANIMATIONS, useValue: { animationsDisabled: true } },
    ],
  });
  return TestBed.createComponent(ReportsPage);
}

/** Abos, Depots und Archiv; die drei Anfragen stellt die Seite zugleich. */
async function load(
  fixture: Fixture,
  subscriptions = [ACTIVE, PAUSED, ENDED],
  digests = [digestSummary({ id: 9 })],
): Promise<void> {
  TestBed.tick();
  const http = TestBed.inject(HttpTestingController);
  http
    .expectOne(DEPOTS)
    .flush([depot({ id: 1, name: 'DKB' }), depot({ id: 2, name: 'Comdirect' })]);
  http.expectOne(DIGESTS).flush(digests);
  await respond(fixture, SUBS, subscriptions);
}

/** Der Client stellt Anfragen erst nach einem Makrotask; danach zeichnet die Ansicht neu. */
async function settle(fixture: Fixture): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await new Promise((resolve) => setTimeout(resolve));
    TestBed.tick();
    fixture.detectChanges();
  }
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
  return (query(fixture, `[data-subscription="${id}"]`)[0]?.textContent ?? '').replace(/\s+/g, ' ');
}

function button(fixture: Fixture, id: number, action: string): HTMLButtonElement | undefined {
  return query<HTMLButtonElement>(
    fixture,
    `[data-subscription="${id}"] button[data-action="${action}"]`,
  )[0];
}

function dialogText(): string {
  return document.querySelector('mat-dialog-container')?.textContent?.replace(/\s+/g, ' ') ?? '';
}

describe('ReportsPage', () => {
  afterEach(() => TestBed.inject(MatDialog).closeAll());

  it('shows one card per subscription with schedule, status, depots and modules', async () => {
    const fixture = render();
    await load(fixture);
    const active = card(fixture, 4);
    expect(active).toContain('wöchentlich am Montag um 07:00');
    expect(active).toContain('aktiv');
    expect(active).toContain('DKB, Comdirect');
    expect(active).toContain('Überblick, Hinweise, News');
    expect(active).toContain('anna@example.org');
    expect(active).toContain('07.12.2026');
    expect(query(fixture, '[data-subscription="4"] [data-alerts]')[0].textContent).toContain('an');
    const paused = card(fixture, 5);
    expect(paused).toContain('täglich Mo bis Fr um 06:30');
    expect(paused).toContain('pausiert');
    expect(paused).toContain('alle eigenen');
    expect(paused).toContain('keine Adresse');
    expect(query(fixture, '[data-subscription="5"] [data-alerts]')[0].textContent).toContain('aus');
    expect(query(fixture, '[data-subscription="5"] [data-next-due]')).toHaveLength(0);
  });

  it('offers only the actions that fit the status', async () => {
    const fixture = render();
    await load(fixture);
    expect(button(fixture, 4, 'send-now')).toBeDefined();
    expect(button(fixture, 4, 'pause')).toBeDefined();
    expect(button(fixture, 4, 'resume')).toBeUndefined();
    expect(button(fixture, 5, 'send-now')).toBeUndefined();
    expect(button(fixture, 5, 'resume')).toBeDefined();
    expect(query(fixture, '[data-subscription="6"] button')).toHaveLength(0);
    expect(card(fixture, 6)).toContain('beendet');
  });

  it('invites to create the first subscription', async () => {
    const fixture = render();
    await load(fixture, [], []);
    expect(text(fixture)).toContain('Noch kein Abo.');
    expect(text(fixture)).toContain('Noch kein Bericht verschickt.');
  });

  it('shows the preview as a mail in a sandboxed frame without sending', async () => {
    const fixture = render();
    await load(fixture);
    button(fixture, 4, 'preview')!.click();
    await answer(fixture, `${SUBS}/4/preview`, {
      subject: 'Depotbericht 04.12.2026',
      html: '<h1>Vorschau</h1><script>alert(1)</script>',
      period_from: '2026-11-30T07:00:00+01:00',
      period_to: '2026-12-04T10:30:00+01:00',
    });
    const frame = document.querySelector<HTMLIFrameElement>('mat-dialog-container iframe')!;
    expect(frame.getAttribute('sandbox')).toBe('');
    expect(frame.getAttribute('srcdoc')).toContain('<h1>Vorschau</h1>');
    expect(dialogText()).toContain('Vorschau des Berichts');
    expect(dialogText()).toContain('Depotbericht 04.12.2026');
    expect(dialogText()).toContain('30.11.2026');
  });

  it('names the reason when there is nothing to preview', async () => {
    const fixture = render();
    await load(fixture);
    button(fixture, 4, 'preview')!.click();
    await answer(fixture, `${SUBS}/4/preview`, { detail: 'Keine eigenen aktiven Depots' }, 409);
    expect(text(fixture)).toContain(
      'Die Vorschau hat nicht geklappt. Keine eigenen aktiven Depots.',
    );
  });

  it('names the reason when a neighbour is missing', async () => {
    const fixture = render();
    await load(fixture);
    button(fixture, 4, 'preview')!.click();
    await answer(fixture, `${SUBS}/4/preview`, { detail: 'Berichte sind nicht eingerichtet' }, 503);
    expect(text(fixture)).toContain(
      'Die Vorschau hat nicht geklappt. Berichte sind nicht eingerichtet.',
    );
  });

  it('sends now and says where the mail goes', async () => {
    const fixture = render();
    await load(fixture);
    button(fixture, 4, 'send-now')!.click();
    await answer(fixture, `${SUBS}/4/send-now`, {
      slot_id: 21,
      due_at: '2026-12-04T10:30:00+01:00',
      period_from: '2026-11-30T07:00:00+01:00',
      period_to: '2026-12-04T10:30:00+01:00',
    });
    expect(text(fixture)).toContain('Der Bericht ist angefordert');
    expect(text(fixture)).toContain('anna@example.org');
  });

  it('asks to wait after a second request in the same minute', async () => {
    const fixture = render();
    await load(fixture);
    button(fixture, 4, 'send-now')!.click();
    await answer(fixture, `${SUBS}/4/send-now`, { detail: 'Höchstens einmal je Minute' }, 429);
    expect(text(fixture)).toContain('In dieser Minute ist schon ein Bericht angefordert.');
  });

  it('pauses and resumes, then reloads the subscriptions', async () => {
    const fixture = render();
    await load(fixture);
    button(fixture, 4, 'pause')!.click();
    await answer(fixture, `${SUBS}/4/pause`, { ...ACTIVE, status: 'paused' });
    await answer(fixture, SUBS, [{ ...ACTIVE, status: 'paused', next_due: null }, PAUSED]);
    expect(text(fixture)).toContain('Abo pausiert.');
    expect(card(fixture, 4)).toContain('pausiert');
    button(fixture, 5, 'resume')!.click();
    await answer(fixture, `${SUBS}/5/resume`, { ...PAUSED, status: 'active' });
    await answer(fixture, SUBS, [PAUSED]);
    expect(text(fixture)).toContain('Abo fortgesetzt.');
  });

  it('ends a subscription only after asking', async () => {
    const fixture = render();
    await load(fixture);
    const dialogs = TestBed.inject(MatDialog);
    button(fixture, 4, 'end')!.click();
    await settle(fixture);
    expect(dialogText()).toContain('Abo beenden?');
    document
      .querySelector<HTMLButtonElement>('mat-dialog-container [data-action="cancel"]')!
      .click();
    await settle(fixture);
    expect(dialogs.openDialogs).toHaveLength(0);
    TestBed.inject(HttpTestingController).expectNone(`${SUBS}/4/end`);

    button(fixture, 4, 'end')!.click();
    await settle(fixture);
    document
      .querySelector<HTMLButtonElement>('mat-dialog-container [data-action="confirm"]')!
      .click();
    await answer(fixture, `${SUBS}/4/end`, { ...ACTIVE, status: 'ended' });
    await answer(fixture, SUBS, [{ ...ACTIVE, status: 'ended', next_due: null }]);
    expect(text(fixture)).toContain('Abo beendet.');
  });

  it('opens the dialog to edit a subscription with the own depots', async () => {
    const fixture = render();
    await load(fixture);
    button(fixture, 4, 'edit')!.click();
    TestBed.tick();
    expect(dialogText()).toContain('Abo ändern');
    expect(dialogText()).toContain('Comdirect');
  });

  it('lists the archive and shows a digest as a mail', async () => {
    const fixture = render();
    await load(
      fixture,
      [ACTIVE],
      [digestSummary({ id: 9 }), digestSummary({ id: 8, delivered: false })],
    );
    const rows = query(fixture, '[data-archive] tbody tr');
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain('Depotbericht 30.11.2026');
    expect(query(fixture, '[data-digest="8"] [data-delivered]')[0].textContent?.trim()).toBe(
      'nein',
    );
    query<HTMLButtonElement>(
      fixture,
      '[data-digest="9"] button[data-action="open-digest"]',
    )[0].click();
    await answer(fixture, `${DIGESTS}/9`, digestDocument({ id: 9 }));
    const frame = document.querySelector<HTMLIFrameElement>('mat-dialog-container iframe')!;
    expect(frame.getAttribute('sandbox')).toBe('');
    expect(frame.getAttribute('srcdoc')).toContain('<h1>Depotbericht</h1>');
    expect(dialogText()).toContain('Bericht aus dem Archiv');
  });

  it('reloads the archive on request', async () => {
    const fixture = render();
    await load(fixture, [ACTIVE], []);
    query<HTMLButtonElement>(fixture, 'button[data-action="refresh-archive"]')[0].click();
    await answer(fixture, DIGESTS, [digestSummary({ id: 10 })]);
    expect(query(fixture, '[data-digest="10"]')).toHaveLength(1);
  });

  it('shows an error when the server does not answer', async () => {
    const fixture = render();
    TestBed.tick();
    const http = TestBed.inject(HttpTestingController);
    http.expectOne(DEPOTS).flush([]);
    http.expectOne(DIGESTS).flush(null, { status: 503, statusText: 'Fehler' });
    await respond(fixture, SUBS, null, 503);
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
