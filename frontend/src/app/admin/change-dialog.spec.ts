// Bestätigung jeder Änderung in der Nutzerverwaltung (D11.3, MFA-16): Passwort und zweiter Faktor
// des Admins, jedes Mal neu. Der Schlüssel ist nachgebildet, das web-api aus HttpTestingController.
import { HttpTestingController } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { Subject } from 'rxjs';

import type { AdminConfirmation, SecondFactorState } from '../api/types.gen';
import { KEY_ABORTED, KeyError, SECURITY_KEY, SecurityKey } from '../shared/auth/webauthn';
import { apiTestingProviders, query, respond, text } from '../testing/api';
import { secondFactor } from '../testing/auth';
import { controlsWithoutTooltip } from '../testing/tooltips';
import { ChangeDialog, ChangeResult } from './change-dialog';

const STATE = '/api/v1/me/second-factor';
const OPTIONS = '/api/v1/me/second-factor/confirm/options';
const PASSWORD = 'Kiefer-Wolke-Rhein-42';
const CREDENTIAL = {
  id: 'AAAA',
  rawId: 'AAAA',
  type: 'public-key' as const,
  response: { clientDataJSON: 'AAAA', authenticatorData: 'AAAA', signature: 'AAAA' },
};
const CHALLENGE = { challenge_id: 7, public_key: { challenge: 'AAAA', rpId: 'localhost' } };

type Fixture = ComponentFixture<ChangeDialog>;

function answer(status: number, detail?: string): ChangeResult {
  return { response: { status }, error: detail ? { detail } : undefined };
}

async function setup(
  state: SecondFactorState | undefined,
  { results = [answer(204)], key }: { results?: ChangeResult[]; key?: SecurityKey['get'] } = {},
) {
  const sent: AdminConfirmation[] = [];
  const closed: (ChangeResult | undefined)[] = [];
  const closing = new Subject<void>();
  const ref = {
    disableClose: false,
    beforeClosed: () => closing,
    close: (result?: ChangeResult) => {
      closed.push(result);
      closing.next();
    },
  };
  const signals: (AbortSignal | undefined)[] = [];
  const get: SecurityKey['get'] = (options, signal) => {
    signals.push(signal);
    return key ? key(options, signal) : Promise.resolve(CREDENTIAL);
  };
  TestBed.configureTestingModule({
    providers: [
      ...apiTestingProviders(),
      { provide: SECURITY_KEY, useValue: { get } },
      { provide: MatDialogRef, useValue: ref },
      {
        provide: MAT_DIALOG_DATA,
        useValue: {
          title: 'Konto deaktivieren?',
          text: 'anna kann sich danach nicht mehr anmelden.',
          confirm: 'Deaktivieren',
          confirmTip: 'Deaktiviert anna jetzt.',
          cancelTip: 'Schließt die Frage, ohne etwas zu ändern.',
          run: (confirmation: AdminConfirmation) => {
            sent.push(confirmation);
            return Promise.resolve(results[Math.min(sent.length, results.length) - 1]);
          },
        },
      },
    ],
  });
  const fixture = TestBed.createComponent(ChangeDialog);
  await settle(fixture); // der Client prüft die Anfrage erst, dann geht sie raus
  await respond(fixture, STATE, state ?? { detail: 'weg' }, state ? 200 : 503);
  await settle(fixture);
  return { fixture, sent, closed, ref, signals };
}

async function settle(fixture: Fixture): Promise<void> {
  for (let i = 0; i < 4; i++) {
    await new Promise((resolve) => setTimeout(resolve));
    TestBed.tick();
    fixture.detectChanges();
  }
}

async function type(fixture: Fixture, name: string, value: string): Promise<void> {
  const input = query<HTMLInputElement>(fixture, `input[name="${name}"]`)[0];
  input.value = value;
  input.dispatchEvent(new Event('input'));
  await settle(fixture);
}

function button(fixture: Fixture, name: string): HTMLButtonElement {
  return query<HTMLButtonElement>(fixture, `button[data-action="${name}"]`)[0];
}

async function submit(fixture: Fixture): Promise<void> {
  query<HTMLFormElement>(fixture, 'form')[0].dispatchEvent(
    new Event('submit', { cancelable: true }),
  );
  await settle(fixture);
}

function noOptions(): void {
  TestBed.inject(HttpTestingController).expectNone((r) => r.url === OPTIONS);
}

describe('ChangeDialog', () => {
  it('asks only for the password without an own key', async () => {
    const { fixture, sent, closed } = await setup(secondFactor());
    expect(query(fixture, '[data-key-hint]').length).toBe(0);
    expect(button(fixture, 'other-factor')).toBeUndefined();
    expect(button(fixture, 'confirm').getAttribute('aria-disabled')).toBe('true');
    await type(fixture, 'admin-password', PASSWORD);
    await submit(fixture);
    noOptions();
    expect(sent).toEqual([{ password: PASSWORD }]);
    expect(closed.map((r) => r?.response?.status)).toEqual([204]);
  });

  it('sends nothing without a password', async () => {
    const { fixture, sent } = await setup(secondFactor(1));
    await submit(fixture);
    noOptions();
    expect(sent).toEqual([]);
  });

  it('asks the key for every change and sends its answer with the password', async () => {
    const { fixture, sent, closed } = await setup(secondFactor(1, 3));
    expect(text(fixture)).toContain('Sicherheitsschlüssel: einstecken und berühren');
    await type(fixture, 'admin-password', PASSWORD);
    await submit(fixture);
    await respond(fixture, OPTIONS, CHALLENGE);
    await settle(fixture);
    expect(sent).toEqual([{ password: PASSWORD, challenge_id: 7, credential: CREDENTIAL }]);
    expect(closed.length).toBe(1);
  });

  it('takes a recovery code instead of the key', async () => {
    const { fixture, sent } = await setup(secondFactor(1, 3));
    button(fixture, 'other-factor').click();
    await settle(fixture);
    await type(fixture, 'admin-password', PASSWORD);
    expect(button(fixture, 'confirm').getAttribute('aria-disabled')).toBe('true');
    await type(fixture, 'admin-recovery-code', ' ABCD-EFGH-IJKL-MNOP ');
    await submit(fixture);
    noOptions();
    expect(sent).toEqual([{ password: PASSWORD, recovery_code: 'ABCD-EFGH-IJKL-MNOP' }]);
  });

  it('offers no code when none is left', async () => {
    const { fixture } = await setup(secondFactor(1, 0));
    expect(button(fixture, 'other-factor')).toBeUndefined();
  });

  it('stays open with the reason when the confirmation is wrong (428)', async () => {
    const { fixture, sent, closed, ref } = await setup(secondFactor(), {
      results: [answer(428, 'Das Passwort stimmt nicht.'), answer(204)],
    });
    await type(fixture, 'admin-password', 'falsch');
    await submit(fixture);
    expect(query(fixture, '[role="alert"]')[0]?.textContent).toContain(
      'Das Passwort stimmt nicht.',
    );
    expect(closed).toEqual([]);
    expect(ref.disableClose).toBe(false);
    await type(fixture, 'admin-password', PASSWORD);
    await submit(fixture);
    expect(sent.length).toBe(2);
    expect(closed.length).toBe(1);
  });

  it('stays open while locked (429), gives everything else to the page', async () => {
    const { fixture, closed } = await setup(secondFactor(), {
      results: [answer(429, 'Zu viele Fehlversuche.'), answer(409, 'Nicht am eigenen Konto')],
    });
    await type(fixture, 'admin-password', PASSWORD);
    await submit(fixture);
    expect(text(fixture)).toContain('Zu viele Fehlversuche.');
    expect(closed).toEqual([]);
    await submit(fixture);
    expect(closed.map((r) => r?.response?.status)).toEqual([409]);
  });

  it('sends nothing when the key does not answer', async () => {
    const { fixture, sent, closed } = await setup(secondFactor(1), {
      key: () => Promise.reject(new KeyError(KEY_ABORTED)),
    });
    await type(fixture, 'admin-password', PASSWORD);
    await submit(fixture);
    await respond(fixture, OPTIONS, CHALLENGE);
    await settle(fixture);
    expect(text(fixture)).toContain(KEY_ABORTED);
    expect(sent).toEqual([]);
    expect(closed).toEqual([]);
    expect(button(fixture, 'confirm').getAttribute('aria-disabled')).not.toBe('true');
  });

  it('changes nothing after a cancel while the key is asked', async () => {
    // „Abbrechen“ und gleich danach die Berührung: Die Komponente lebt in der Animation noch
    let touch: (credential: typeof CREDENTIAL) => void = () => undefined;
    const { fixture, sent, closed, signals } = await setup(secondFactor(1), {
      key: () => new Promise((resolve) => (touch = resolve)),
    });
    await type(fixture, 'admin-password', PASSWORD);
    await submit(fixture);
    await respond(fixture, OPTIONS, CHALLENGE);
    await settle(fixture);
    button(fixture, 'cancel').click();
    touch(CREDENTIAL);
    await settle(fixture);
    expect(signals[0]?.aborted).toBe(true);
    expect(sent).toEqual([]);
    expect(closed).toEqual([undefined]);
  });

  it('changes nothing when it closes while the key is asked', async () => {
    let touch: (credential: typeof CREDENTIAL) => void = () => undefined;
    const { fixture, sent, signals } = await setup(secondFactor(1), {
      key: () => new Promise((resolve) => (touch = resolve)),
    });
    await type(fixture, 'admin-password', PASSWORD);
    await submit(fixture);
    await respond(fixture, OPTIONS, CHALLENGE);
    await settle(fixture);
    expect(button(fixture, 'confirm').textContent).toContain('Schlüssel berühren');
    fixture.destroy();
    expect(signals[0]?.aborted).toBe(true);
    touch(CREDENTIAL); // die Antwort kommt trotzdem noch
    await new Promise((resolve) => setTimeout(resolve));
    expect(sent).toEqual([]);
  });

  it('says when the server cannot ask the key', async () => {
    const { fixture, sent } = await setup(secondFactor(1));
    await type(fixture, 'admin-password', PASSWORD);
    await submit(fixture);
    await respond(fixture, OPTIONS, { detail: 'spaeter' }, 429);
    await settle(fixture);
    expect(text(fixture)).toContain('Zu viele Versuche. Bitte später erneut versuchen.');
    expect(sent).toEqual([]);
  });

  it('does not change anything when the state is unknown', async () => {
    const { fixture, sent } = await setup(undefined);
    await type(fixture, 'admin-password', PASSWORD);
    await submit(fixture);
    expect(text(fixture)).toContain('nicht erreichbar');
    expect(sent).toEqual([]);
  });

  it('closes without a result on cancel', async () => {
    const { fixture, sent, closed } = await setup(secondFactor());
    button(fixture, 'cancel').click();
    expect(closed).toEqual([undefined]);
    expect(sent).toEqual([]);
  });

  it('explains every control (tests 1 and 2)', async () => {
    const { fixture } = await setup(secondFactor(1, 1));
    expect(controlsWithoutTooltip(fixture)).toEqual([]);
  });
});
