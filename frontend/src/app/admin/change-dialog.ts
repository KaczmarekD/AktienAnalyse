import {
  ChangeDetectionStrategy,
  Component,
  computed,
  DestroyRef,
  inject,
  signal,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatTooltipModule } from '@angular/material/tooltip';

import { confirmOptions, secondFactorState } from '../api/sdk.gen';
import type { AdminConfirmation, SecondFactorState } from '../api/types.gen';
import { ACCOUNT_CONTROLS } from '../shared/auth/controls';
import { KeyError, SECURITY_KEY } from '../shared/auth/webauthn';
import { CONTROLS } from '../shared/glossary/controls';
import { ConfirmData } from '../shared/ui/confirm-dialog';
import { FORM_FIELD_DEFAULTS, inputValue } from '../shared/ui/form-field';
import { AppIcon } from '../shared/ui/icon';
import { Notice, NoticeBox } from '../shared/ui/notice';

/** Was der Client des web-api zurückgibt, soweit die Seite es braucht. */
export interface ChangeResult {
  response?: { status: number };
  data?: unknown;
  error?: unknown;
}

/** Eine Änderung an einem Konto: was der Dialog fragt und der Aufruf, den er danach abschickt. */
export interface ChangeData extends ConfirmData {
  run: (confirmation: AdminConfirmation) => Promise<ChangeResult>;
}

/** Der Grund des Servers, sonst eine allgemeine Meldung. */
export function detail(error: unknown, fallback: string): string {
  const text = (error as { detail?: unknown } | undefined)?.detail;
  return typeof text === 'string' ? text : fallback;
}

type Step = 'loading' | 'idle' | 'key' | 'sending';

/**
 * Rückfrage vor jeder Änderung in der Nutzerverwaltung (D11.3, MFA-16): Passwort und zweiter
 * Faktor des angemeldeten Admins, jedes Mal neu. Hat der Admin einen Schlüssel, fragt der Browser
 * ihn nach dem Klick ab; statt des Schlüssels geht ein Wiederherstellungscode, solange welche
 * übrig sind. Ohne eigenen Schlüssel genügt das Passwort.
 *
 * Der Dialog schickt die Änderung selbst ab (``run``): Stimmt die Bestätigung nicht (428) oder
 * ist sie gesperrt (429), bleibt er offen und nennt den Grund. Mit jeder anderen Antwort schließt
 * er sich und gibt sie der Seite, bei „Abbrechen“ gibt er nichts zurück.
 */
@Component({
  selector: 'app-change-dialog',
  imports: [
    AppIcon,
    MatButtonModule,
    MatDialogModule,
    MatFormFieldModule,
    MatInputModule,
    MatTooltipModule,
    NoticeBox,
  ],
  providers: [FORM_FIELD_DEFAULTS],
  template: `
    <h2 mat-dialog-title>{{ data.title }}</h2>
    <mat-dialog-content>
      <p>{{ data.text }}</p>
      <form id="change-confirm" (submit)="$event.preventDefault(); confirm()">
        <mat-form-field>
          <mat-label>Dein Passwort</mat-label>
          <input
            matInput
            cdkFocusInitial
            name="admin-password"
            type="password"
            autocomplete="current-password"
            maxlength="1024"
            [value]="password()"
            (input)="password.set(value($event))"
          />
        </mat-form-field>
        @if (withCode()) {
          <mat-form-field>
            <mat-label>Wiederherstellungscode</mat-label>
            <input
              matInput
              name="admin-recovery-code"
              autocomplete="off"
              autocapitalize="characters"
              spellcheck="false"
              maxlength="64"
              [value]="code()"
              (input)="code.set(value($event))"
            />
            <mat-hint>XXXX-XXXX-XXXX-XXXX, jeder Code gilt einmal</mat-hint>
          </mat-form-field>
        } @else if (hasKey()) {
          <p class="notice" data-key-hint>
            <app-icon name="info" />
            Danach fragt der Browser nach deinem Sicherheitsschlüssel: einstecken und berühren.
          </p>
        }
      </form>
      @if (hasKey() && codesLeft() > 0) {
        <button
          matButton
          class="other"
          type="button"
          data-action="other-factor"
          disabledInteractive
          [disabled]="busy()"
          [matTooltip]="
            busy() ? busyTip : withCode() ? controls['change.useKey'] : controls['change.useCode']
          "
          (click)="useCode.set(!useCode())"
        >
          {{ withCode() ? 'Sicherheitsschlüssel verwenden' : 'Wiederherstellungscode verwenden' }}
        </button>
      }
      <app-notice [notice]="notice()" />
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button
        matButton
        type="button"
        data-action="cancel"
        disabledInteractive
        [disabled]="step() === 'sending'"
        [matTooltip]="step() === 'sending' ? busyTip : data.cancelTip"
        (click)="cancel()"
      >
        Abbrechen
      </button>
      <button
        matButton="filled"
        type="submit"
        form="change-confirm"
        data-action="confirm"
        disabledInteractive
        [disabled]="!ready()"
        [matTooltip]="confirmTip()"
      >
        {{ label() }}
      </button>
    </mat-dialog-actions>
  `,
  styles: `
    mat-dialog-content,
    form {
      display: flex;
      flex-direction: column;
      gap: var(--va-space-sm);
    }

    p {
      margin: 0;
    }

    .other {
      align-self: flex-start;
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ChangeDialog {
  private readonly ref = inject<MatDialogRef<ChangeDialog, ChangeResult>>(MatDialogRef);
  private readonly key = inject(SECURITY_KEY);
  private readonly aborted = new AbortController();
  protected readonly data = inject<ChangeData>(MAT_DIALOG_DATA);
  protected readonly controls = ACCOUNT_CONTROLS;
  protected readonly busyTip = CONTROLS.busy;
  protected readonly value = inputValue;

  protected readonly step = signal<Step>('loading');
  private readonly state = signal<SecondFactorState | undefined>(undefined);
  protected readonly password = signal('');
  protected readonly code = signal('');
  protected readonly useCode = signal(false);
  protected readonly notice = signal<Notice | undefined>(undefined);

  protected readonly busy = computed(() => this.step() !== 'idle');
  protected readonly hasKey = computed(() => (this.state()?.keys.length ?? 0) > 0);
  protected readonly codesLeft = computed(() => this.state()?.recovery_codes_left ?? 0);
  protected readonly withCode = computed(() => this.hasKey() && this.useCode());
  protected readonly filled = computed(
    () => this.password() !== '' && (!this.withCode() || this.code().trim() !== ''),
  );
  protected readonly ready = computed(
    () => !this.busy() && this.state() !== undefined && this.filled(),
  );
  protected readonly label = computed(() => {
    switch (this.step()) {
      case 'key':
        return 'Schlüssel berühren …';
      case 'sending':
        return 'Speichert …';
      default:
        return this.data.confirm;
    }
  });
  protected readonly confirmTip = computed(() => {
    if (this.busy()) {
      return this.busyTip;
    }
    if (!this.state()) {
      return this.controls['change.unknown'];
    }
    if (!this.filled()) {
      return this.withCode() ? this.controls['change.emptyCode'] : this.controls['change.empty'];
    }
    return this.data.confirmTip;
  });

  constructor() {
    // Geht der Dialog zu, während der Browser nach dem Schlüssel fragt, endet die Frage mit ihm;
    // schon beim Schließen, sonst zählte eine Berührung während der Animation noch
    this.ref.beforeClosed().subscribe(() => this.aborted.abort());
    inject(DestroyRef).onDestroy(() => this.aborted.abort());
    void this.load();
  }

  private async load(): Promise<void> {
    const result = await secondFactorState();
    this.state.set(result.data);
    if (!result.data) {
      this.notice.set({
        text: 'Der Stand deines zweiten Faktors ist nicht erreichbar. Bitte später erneut versuchen.',
        error: true,
      });
    }
    this.step.set('idle');
  }

  protected cancel(): void {
    if (this.step() !== 'sending') {
      this.ref.close();
    }
  }

  protected async confirm(): Promise<void> {
    if (!this.ready()) {
      return;
    }
    this.notice.set(undefined);
    const confirmation: AdminConfirmation = { password: this.password() };
    if (this.withCode()) {
      confirmation.recovery_code = this.code().trim();
    } else if (this.hasKey() && !(await this.sign(confirmation))) {
      return;
    }
    // Ab hier ändert der Server etwas: Erst seine Antwort schließt den Dialog
    this.step.set('sending');
    this.ref.disableClose = true;
    const result = await this.data.run(confirmation);
    const status = result.response?.status;
    if (status !== 428 && status !== 429) {
      this.ref.close(result);
      return;
    }
    this.ref.disableClose = false;
    this.fail(detail(result.error, 'Die Bestätigung stimmt nicht.'));
  }

  /** Holt die Frage vom Server und die Antwort des Schlüssels; false, wenn es daran scheitert. */
  private async sign(confirmation: AdminConfirmation): Promise<boolean> {
    this.step.set('key');
    const challenge = await confirmOptions();
    if (!challenge.data) {
      this.fail(
        challenge.response?.status === 429
          ? 'Zu viele Versuche. Bitte später erneut versuchen.'
          : detail(challenge.error, 'Der Server hat nicht geantwortet.'),
      );
      return false;
    }
    try {
      confirmation.credential = await this.key.get(challenge.data.public_key, this.aborted.signal);
    } catch (error) {
      this.fail(error instanceof KeyError ? error.message : String(error));
      return false;
    }
    confirmation.challenge_id = challenge.data.challenge_id;
    return !this.aborted.signal.aborted;
  }

  private fail(text: string): void {
    this.notice.set({ text, error: true });
    this.step.set('idle');
  }
}
