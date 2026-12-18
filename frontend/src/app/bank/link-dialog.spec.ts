// Dialog „Mit Depot verknüpfen“ (D9.4b, BANK-08): ein Depotkonto der Bank mit einem eigenen
// aktiven Depot verknüpfen; die Kasse vom Verrechnungskonto ist ein Schalter, standardmäßig aus.
// Bei einer bestehenden Verknüpfung ändert er nur die Kasse. Das System liest nur.
import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { MATERIAL_ANIMATIONS } from '@angular/material/core';
import { MatDialog, MatDialogRef } from '@angular/material/dialog';

import type { Depot } from '../api/types.gen';
import { apiTestingProviders } from '../testing/api';
import { account, bankLink, connection } from '../testing/bank';
import { depot } from '../testing/depots';
import { READ_ONLY } from './controls';
import { LinkDialog, LinkDialogData } from './link-dialog';
import { lockedWithReason, tooltipOf } from '../testing/tooltips';

const ACCOUNT = account({ id: 11 });
const GIRO = account({ id: 12, kind: 'cash', masked: '…6677' });
const SECOND_GIRO = account({ id: 13, kind: 'cash', masked: '…1122' });
const FREE = depot({ id: 7, name: 'DKB-Depot' });
const LINK = '/api/v1/depots/7/bank-link';

type Ref = MatDialogRef<LinkDialog, Depot | undefined>;

function open(data: Partial<LinkDialogData> = {}): Ref {
  TestBed.configureTestingModule({
    providers: [
      ...apiTestingProviders(),
      { provide: MATERIAL_ANIMATIONS, useValue: { animationsDisabled: true } },
    ],
  });
  const ref = TestBed.inject(MatDialog).open<LinkDialog, LinkDialogData, Depot | undefined>(
    LinkDialog,
    {
      data: {
        connection: connection({ id: 3 }),
        account: ACCOUNT,
        cashAccounts: [GIRO],
        depots: [FREE],
        ...data,
      },
    },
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

function dialogText(): string {
  return document.querySelector('mat-dialog-container')?.textContent?.replace(/\s+/g, ' ') ?? '';
}

function options(selector: string): string[] {
  return Array.from(el<HTMLSelectElement>(selector)!.options).map(
    (option) => option.textContent?.trim() ?? '',
  );
}

function choose(selector: string, value: string): void {
  const select = el<HTMLSelectElement>(selector)!;
  select.value = value;
  select.dispatchEvent(new Event('change'));
  TestBed.tick();
}

/** Der Schalter der Kasse: sein Knopf trägt den Zustand. */
function cashSwitch(): HTMLButtonElement {
  return el<HTMLButtonElement>('mat-slide-toggle[data-field="cash"] button')!;
}

async function toggleCash(): Promise<void> {
  cashSwitch().click();
  await settle();
}

/** Wie der Dialog sich geschlossen hat; ``'offen'``, solange er offen ist. */
function result(ref: Ref): () => unknown {
  let closed: unknown = 'offen';
  ref.afterClosed().subscribe((value) => (closed = value));
  return () => closed;
}

/** Speichern; der Server antwortet mit ``body``. Gibt Methode und Inhalt der Anfrage zurück. */
async function save(
  url: string,
  body: object | null,
  status = 200,
): Promise<{ method: string; body: unknown }> {
  action('save')!.click();
  await settle();
  const request = TestBed.inject(HttpTestingController).expectOne(url);
  const sent = { method: request.request.method, body: request.request.body };
  if (status === 200) {
    request.flush(body);
  } else {
    request.flush(body, { status, statusText: 'Fehler' });
  }
  await settle();
  return sent;
}

describe('LinkDialog', () => {
  afterEach(() => TestBed.inject(MatDialog).closeAll());

  it('offers only active depots that are not linked yet', () => {
    open({
      depots: [
        FREE,
        depot({ id: 8, name: 'Anderes', bank_link: bankLink({ account_id: 99 }) }),
        depot({ id: 9, name: 'Merkliste', kind: 'watchlist' }),
        depot({ id: 10, name: 'Alt', status: 'archived' }),
      ],
    });
    expect(dialogText()).toContain('Mit Depot verknüpfen');
    expect(dialogText()).toContain('…7890');
    expect(dialogText()).toContain('DKB privat');
    expect(dialogText()).toContain(READ_ONLY);
    expect(options('select[data-field="depot"]')).toEqual(['DKB-Depot']);
  });

  it('links with the cash switched off by default', async () => {
    const closed = result(open());
    expect(cashSwitch().getAttribute('aria-checked')).toBe('false');
    const sent = await save(LINK, depot({ id: 7, name: 'DKB-Depot', bank_link: bankLink() }));
    expect(sent).toEqual({
      method: 'PUT',
      body: { connection_id: 3, account_id: 11, cash_account_id: null },
    });
    expect((closed() as Depot).id).toBe(7);
  });

  it('takes the cash from the one cash account when switched on', async () => {
    open();
    expect(el('mat-slide-toggle[data-field="cash"]')!.textContent).toContain('…6677');
    await toggleCash();
    expect(cashSwitch().getAttribute('aria-checked')).toBe('true');
    expect(el('select[data-field="cash-account"]')).toBeNull();
    const sent = await save(LINK, depot({ id: 7, name: 'DKB-Depot' }));
    expect(sent.body).toEqual({ connection_id: 3, account_id: 11, cash_account_id: 12 });
  });

  it('lets the user pick among several cash accounts', async () => {
    open({ cashAccounts: [GIRO, SECOND_GIRO] });
    expect(el('select[data-field="cash-account"]')).toBeNull();
    await toggleCash();
    expect(options('select[data-field="cash-account"]')).toEqual(['…6677', '…1122']);
    choose('select[data-field="cash-account"]', '13');
    const sent = await save(LINK, depot({ id: 7, name: 'DKB-Depot' }));
    expect(sent.body).toEqual({ connection_id: 3, account_id: 11, cash_account_id: 13 });
  });

  it('offers no cash account that another depot already uses', () => {
    open({
      depots: [
        FREE,
        depot({
          id: 8,
          name: 'Anderes',
          bank_link: bankLink({ account_id: 99, cash_account_id: 12 }),
        }),
      ],
    });
    expect(lockedWithReason(cashSwitch())).toBe(true);
    expect(tooltipOf(el('mat-slide-toggle[data-field="cash"]')!)).toContain('schon die Kasse');
    expect(dialogText()).toContain('schon die Kasse eines anderen Depots');
  });

  it('says when the connection knows no cash account yet', () => {
    open({ cashAccounts: [] });
    expect(lockedWithReason(cashSwitch())).toBe(true);
    expect(tooltipOf(el('mat-slide-toggle[data-field="cash"]')!)).toContain('kennt noch kein');
    expect(dialogText()).toContain('kennt noch kein Verrechnungskonto');
  });

  it('changes only the cash of an existing link', async () => {
    const linked = depot({
      id: 7,
      name: 'DKB-Depot',
      bank_link: bankLink({ cash_account_id: 12 }),
    });
    open({ depots: [linked, depot({ id: 8, name: 'Zweites' })] });
    expect(dialogText()).toContain('Verknüpfung ändern');
    expect(dialogText()).toContain('Verknüpft mit DKB-Depot');
    expect(el('select[data-field="depot"]')).toBeNull();
    expect(cashSwitch().getAttribute('aria-checked')).toBe('true');
    await toggleCash();
    const sent = await save(LINK, linked);
    expect(sent.body).toEqual({ connection_id: 3, account_id: 11, cash_account_id: null });
  });

  it('points to “Meine Depots” without a free depot', () => {
    open({ depots: [depot({ id: 9, name: 'Merkliste', kind: 'watchlist' })] });
    expect(el('[data-no-depot]')).not.toBeNull();
    expect(el('[data-no-depot] a')!.getAttribute('href')).toBe('/depots');
    expect(lockedWithReason(action('save')!)).toBe(true);
  });

  it('names why linking failed and stays open', async () => {
    const closed = result(open());
    await save(LINK, { detail: 'Das Depotkonto ist schon mit einem anderen Depot verknüpft' }, 409);
    expect(dialogText()).toContain(
      'Speichern hat nicht geklappt. Das Depotkonto ist schon mit einem anderen Depot verknüpft.',
    );
    expect(closed()).toBe('offen');
    await save(LINK, { detail: 'portfolio nicht erreichbar' }, 503);
    expect(dialogText()).toContain('gerade nicht erreichbar');
    await save(LINK, { detail: 'Fehler in depot-gateway' }, 502);
    expect(dialogText()).toContain('konnte das Konto nicht prüfen');
  });

  it('closes without a result on cancel', async () => {
    const closed = result(open());
    action('cancel')!.click();
    await settle();
    expect(closed()).toBeUndefined();
  });

  it('gives every button and the switch a tooltip', () => {
    open();
    const controls = Array.from(
      document.querySelectorAll(
        'mat-dialog-container button, mat-dialog-container mat-slide-toggle',
      ),
    ).filter((element) => !element.closest('mat-slide-toggle') || element.tagName !== 'BUTTON');
    expect(controls.length).toBeGreaterThan(2);
    for (const control of controls) {
      expect(control.classList.contains('mat-mdc-tooltip-trigger'), control.textContent).toBe(true);
    }
  });
});
