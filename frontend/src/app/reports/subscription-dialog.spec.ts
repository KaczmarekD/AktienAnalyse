// Dialog „Neues Abo“ und „Abo ändern“ (D7.6b, BER-01 bis BER-03): Er speichert selbst, ändert auf
// die Version des Abos (If-Match), schließt sich mit dem Abo und bleibt bei einem Fehler offen.
// Befunde der UI-Sichtung 12/2026: jedes Feld und jede Checkbox mit Tooltip, alle Felder in
// derselben Art (F15); ein gewählter Wochentag darf auf das Wochenende fallen (F04).
import { HttpTestingController } from '@angular/common/http/testing';
import { DebugElement, getDebugNode } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MATERIAL_ANIMATIONS } from '@angular/material/core';
import { MatDialog, MatDialogRef } from '@angular/material/dialog';
import { MatTooltip } from '@angular/material/tooltip';

import type { ReportSubscription } from '../api/types.gen';
import { apiTestingProviders } from '../testing/api';
import { depot } from '../testing/depots';
import { subscription } from '../testing/reports';
import { controlsWithoutTooltip } from '../testing/tooltips';
import { SubscriptionDialog, SubscriptionDialogData } from './subscription-dialog';

const URL = '/api/v1/report-subscriptions';
const DEPOTS = [depot({ id: 1, name: 'DKB' }), depot({ id: 2, name: 'Comdirect' })];

function open(
  data: Partial<SubscriptionDialogData> = {},
): MatDialogRef<SubscriptionDialog, ReportSubscription> {
  TestBed.configureTestingModule({
    providers: [
      ...apiTestingProviders(),
      { provide: MATERIAL_ANIMATIONS, useValue: { animationsDisabled: true } },
    ],
  });
  const ref = TestBed.inject(MatDialog).open<
    SubscriptionDialog,
    SubscriptionDialogData,
    ReportSubscription
  >(SubscriptionDialog, { data: { depots: DEPOTS, ...data } });
  TestBed.tick();
  return ref;
}

function el<T extends Element = HTMLElement>(selector: string): T {
  return document.querySelector<T>(`mat-dialog-container ${selector}`)!;
}

function choose(selector: string, value: string): void {
  const select = el<HTMLSelectElement>(selector);
  select.value = value;
  select.dispatchEvent(new Event('change'));
  TestBed.tick();
}

function type(selector: string, value: string): void {
  const input = el<HTMLInputElement>(selector);
  input.value = value;
  input.dispatchEvent(new Event('input'));
  TestBed.tick();
}

/** Der Tooltip eines Elements im Dialog (MatTooltip am Element), sonst leer. */
function tip(selector: string): string {
  const debug = getDebugNode(el(selector)) as DebugElement | null;
  return debug?.injector.get(MatTooltip, null)?.message ?? '';
}

/** Die Felder des Dialogs: Auswahl und Eingaben ohne die Checkboxen. */
function fields(): HTMLElement[] {
  return Array.from(
    document.querySelectorAll<HTMLElement>(
      'mat-dialog-container select, mat-dialog-container input:not([type="checkbox"])',
    ),
  );
}

async function settle(): Promise<void> {
  for (let i = 0; i < 3; i++) {
    await new Promise((resolve) => setTimeout(resolve));
    TestBed.tick();
  }
}

describe('SubscriptionDialog', () => {
  afterEach(() => TestBed.inject(MatDialog).closeAll());

  it('creates a weekly subscription for one depot and closes with it', async () => {
    const ref = open();
    let closedWith: ReportSubscription | undefined;
    ref.afterClosed().subscribe((saved) => (closedWith = saved));
    expect(el('h2').textContent).toContain('Neues Abo');
    choose('[data-field="weekday"]', '2');
    type('[data-field="at"]', '18:30');
    el('[data-depot="2"] input').click();
    el('[data-module="market"] input').click();
    TestBed.tick();
    el('button[data-action="save"]').click();
    await settle();
    const request = TestBed.inject(HttpTestingController).expectOne(URL);
    expect(request.request.method).toBe('POST');
    expect(request.request.body).toEqual({
      depot_ids: [2],
      modules: ['overview', 'hints', 'news', 'market'],
      alerts: false,
      schedule: { kind: 'weekly', at: '18:30:00', timezone: 'Europe/Berlin', weekday: 2 },
    });
    const created = subscription({ id: 4, depot_ids: [2] });
    request.flush(created, { status: 201, statusText: 'Created' });
    await settle();
    expect(closedWith).toEqual(created);
  });

  it('asks for the day of a monthly report and for the interval of every n days', () => {
    open();
    choose('[data-field="kind"]', 'monthly');
    expect(el('[data-field="weekday"]')).toBeNull();
    expect(el('[data-field="day"]')).not.toBeNull();
    choose('[data-field="kind"]', 'every_n_days');
    expect(el('[data-field="day"]')).toBeNull();
    expect(el('[data-field="every-days"]')).not.toBeNull();
    expect(el('[data-field="anchor"]')).not.toBeNull();
  });

  it('changes a subscription on its version', async () => {
    const current = subscription({
      id: 4,
      version: 3,
      modules: ['overview'],
      schedule: { kind: 'monthly', day: 5, at: '07:00:00', timezone: 'Europe/Berlin' },
    });
    open({ subscription: current });
    expect(el('h2').textContent).toContain('Abo ändern');
    expect(el<HTMLSelectElement>('[data-field="kind"]').value).toBe('monthly');
    choose('[data-field="day"]', 'last');
    el('button[data-action="save"]').click();
    await settle();
    const request = TestBed.inject(HttpTestingController).expectOne(`${URL}/4`);
    expect(request.request.method).toBe('PUT');
    expect(request.request.headers.get('If-Match')).toBe('"3"');
    expect(request.request.body.schedule).toEqual({
      kind: 'monthly',
      at: '07:00:00',
      timezone: 'Europe/Berlin',
      last_trading_day: true,
    });
    expect(request.request.body.modules).toEqual(['overview']);
  });

  it('switches on the alert (D7.7)', async () => {
    open();
    expect(el<HTMLInputElement>('[data-field="alerts"] input').checked).toBe(false);
    el('[data-field="alerts"] input').click();
    TestBed.tick();
    el('button[data-action="save"]').click();
    await settle();
    expect(TestBed.inject(HttpTestingController).expectOne(URL).request.body.alerts).toBe(true);
  });

  it('keeps the alert of a subscription', () => {
    open({ subscription: subscription({ id: 4, alerts: true }) });
    expect(el<HTMLInputElement>('[data-field="alerts"] input').checked).toBe(true);
  });

  it('needs a time and says so at the locked button', async () => {
    open();
    type('[data-field="at"]', '');
    const save = el<HTMLButtonElement>('button[data-action="save"]');
    expect(save.getAttribute('aria-disabled')).toBe('true');
    expect(tip('button[data-action="save"]')).toContain('Uhrzeit');
    save.click();
    await settle();
    TestBed.inject(HttpTestingController).expectNone(URL);
  });

  it('explains every field, checkbox and button (F15)', () => {
    const ref = open();
    const debug = getDebugNode(ref.componentRef!.location.nativeElement) as DebugElement;
    const view = { debugElement: debug } as ComponentFixture<unknown>;
    for (const kind of ['weekly', 'monthly', 'every_n_days', 'daily']) {
      choose('[data-field="kind"]', kind);
      expect(controlsWithoutTooltip(view), kind).toEqual([]);
      for (const field of fields()) {
        const name = field.getAttribute('data-field');
        expect(tip(`[data-field="${name}"]`), `${kind}: ${name}`).not.toBe('');
      }
    }
  });

  it('shows every field in the same kind of box (F15)', () => {
    open();
    for (const kind of ['weekly', 'monthly', 'every_n_days']) {
      choose('[data-field="kind"]', kind);
      for (const field of fields()) {
        expect(
          field.closest('mat-form-field'),
          field.getAttribute('data-field') ?? '',
        ).not.toBeNull();
      }
    }
  });

  it('says that a chosen weekday may fall on a weekend (F04)', () => {
    open();
    expect(el<HTMLSelectElement>('[data-field="weekday"]').textContent).toContain('Samstag');
    expect(tip('[data-field="weekday"]')).toContain('Wochenende');
    choose('[data-field="kind"]', 'daily');
    expect(tip('[data-field="kind"]')).toContain('Montag bis Freitag');
  });

  it('starts every n days from today in local time', () => {
    open();
    choose('[data-field="kind"]', 'every_n_days');
    const now = new Date();
    const local = [now.getFullYear(), now.getMonth() + 1, now.getDate()]
      .map((n) => String(n).padStart(2, '0'))
      .join('-');
    expect(el<HTMLInputElement>('[data-field="anchor"]').value).toBe(local);
  });

  it('needs at least one module', () => {
    open({ subscription: subscription({ id: 4, modules: ['news'] }) });
    const save = () => el<HTMLButtonElement>('button[data-action="save"]');
    expect(save().getAttribute('aria-disabled')).not.toBe('true');
    el('[data-module="news"] input').click();
    TestBed.tick();
    expect(save().getAttribute('aria-disabled')).toBe('true');
    expect(tip('button[data-action="save"]')).toContain('Baustein');
  });

  it('stays open and names the reason when the server refuses', async () => {
    const ref = open();
    let closed = false;
    ref.afterClosed().subscribe(() => (closed = true));
    el('button[data-action="save"]').click();
    await settle();
    TestBed.inject(HttpTestingController)
      .expectOne(URL)
      .flush(
        { detail: 'Ohne bestätigte Mail-Adresse ist kein Abo aktiv' },
        { status: 409, statusText: 'Conflict' },
      );
    await settle();
    expect(closed).toBe(false);
    expect(document.body.textContent).toContain('Ohne bestätigte Mail-Adresse ist kein Abo aktiv');
  });
});
