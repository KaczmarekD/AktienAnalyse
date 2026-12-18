import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatTooltipModule } from '@angular/material/tooltip';

import { createConnection, renameConnection } from '../api/sdk.gen';
import type { BankConnection, BankSource } from '../api/types.gen';
import { detailOf } from '../depots/controls';
import { CONTROLS } from '../shared/glossary/controls';
import { FORM_FIELD_DEFAULTS } from '../shared/ui/form-field';
import { Notice, NoticeBox } from '../shared/ui/notice';
import { BANK_CONTROLS, READ_ONLY } from './controls';

/** Ohne Verbindung legt der Dialog eine an, mit Verbindung benennt er sie um. */
export interface ConnectionDialogData {
  /** Die angebotenen Banken (``kind`` ``bank``). */
  banks: readonly BankSource[];
  connection?: BankConnection;
}

/** Grenzen wie im Contract (``CreateBankConnection``). */
const MAX_LABEL = 100;
const MAX_LOGIN = 64;

/**
 * Dialog „Neue Bankverbindung“ und „Bankverbindung umbenennen“ (D9.4a, BANK-08): Bank,
 * Anmeldename und Name; beim Umbenennen nur der Name. Natives ``select`` im ``mat-form-field``
 * (Styleguide, „Auswahl aus wenigen Werten“). Die
 * PIN fragt erst der Abruf. Er speichert selbst und schließt sich mit der Verbindung; scheitert
 * es, bleibt er offen und nennt den Grund.
 */
@Component({
  selector: 'app-connection-dialog',
  imports: [
    MatButtonModule,
    MatDialogModule,
    MatFormFieldModule,
    MatInputModule,
    MatTooltipModule,
    NoticeBox,
  ],
  providers: [FORM_FIELD_DEFAULTS],
  template: `
    <h2 mat-dialog-title>
      {{ connection ? 'Bankverbindung umbenennen' : 'Neue Bankverbindung' }}
    </h2>
    <mat-dialog-content>
      @if (!connection) {
        <mat-form-field>
          <mat-label>Bank</mat-label>
          <!-- natives select wie im Import: mat-select zöge Overlay und A11y nach -->
          <select matNativeControl data-field="source" (change)="source.set(selected($event))">
            @for (bank of banks; track bank.id) {
              <option [value]="bank.id" [selected]="bank.id === source()">{{ bank.name }}</option>
            }
          </select>
        </mat-form-field>
        <mat-form-field>
          <mat-label>Anmeldename</mat-label>
          <input
            matInput
            data-field="login-name"
            autocomplete="off"
            spellcheck="false"
            required
            [attr.maxlength]="maxLogin"
            [value]="loginName()"
            (input)="loginName.set(value($event))"
          />
          <mat-hint>Wie im Online-Banking der Bank.</mat-hint>
        </mat-form-field>
      }
      <mat-form-field>
        <mat-label>Name der Verbindung</mat-label>
        <input
          matInput
          data-field="label"
          autocomplete="off"
          required
          [attr.maxlength]="maxLabel"
          [value]="label()"
          (input)="label.set(value($event))"
        />
      </mat-form-field>
      <p class="hint">{{ readOnly }}</p>
      <app-notice [notice]="notice()" />
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button
        matButton
        type="button"
        [mat-dialog-close]="undefined"
        data-action="cancel"
        [matTooltip]="controls.cancel"
      >
        Abbrechen
      </button>
      <button
        matButton="filled"
        type="button"
        data-action="save"
        disabledInteractive
        [disabled]="busy() || !complete()"
        [matTooltip]="saveTip()"
        (click)="save()"
      >
        {{ busy() ? 'Speichert …' : 'Speichern' }}
      </button>
    </mat-dialog-actions>
  `,
  styles: `
    mat-dialog-content {
      display: flex;
      flex-direction: column;
      gap: var(--va-space-sm);
    }

    .hint {
      margin: 0;
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ConnectionDialog {
  private readonly ref = inject<MatDialogRef<ConnectionDialog, BankConnection>>(MatDialogRef);
  private readonly data = inject<ConnectionDialogData>(MAT_DIALOG_DATA);
  protected readonly connection = this.data.connection;
  protected readonly banks = this.data.banks;
  protected readonly controls = BANK_CONTROLS;
  protected readonly readOnly = READ_ONLY;
  protected readonly maxLabel = MAX_LABEL;
  protected readonly maxLogin = MAX_LOGIN;

  protected readonly source = signal(this.data.banks[0]?.id ?? '');
  protected readonly loginName = signal('');
  protected readonly label = signal(this.connection?.label ?? '');
  protected readonly busy = signal(false);
  protected readonly notice = signal<Notice | undefined>(undefined);

  protected readonly complete = computed(
    () =>
      this.label().trim() !== '' &&
      (this.connection !== undefined || (this.source() !== '' && this.loginName().trim() !== '')),
  );
  /** Gesperrt mit disabledInteractive: der Tooltip nennt den Grund. */
  protected readonly saveTip = computed(() => {
    if (this.busy()) {
      return CONTROLS.busy;
    }
    return this.complete() ? BANK_CONTROLS.save : BANK_CONTROLS.saveBlocked;
  });

  protected value(event: Event): string {
    return (event.target as HTMLInputElement).value;
  }

  protected selected(event: Event): string {
    return (event.target as HTMLSelectElement).value;
  }

  protected async save(): Promise<void> {
    if (this.busy() || !this.complete()) {
      return;
    }
    this.busy.set(true);
    this.notice.set(undefined);
    const label = this.label().trim();
    const result = this.connection
      ? await renameConnection({
          path: { connection_id: this.connection.id },
          body: { label },
        })
      : await createConnection({
          body: { source: this.source(), login_name: this.loginName().trim(), label },
        });
    this.busy.set(false);
    if (result.data) {
      this.ref.close(result.data);
      return;
    }
    const status = result.response?.status;
    this.notice.set({
      text:
        status === 404 || status === 409 || status === 422
          ? (detailOf(result.error) ?? 'Die Eingabe passt nicht.')
          : 'Speichern hat nicht geklappt. Ist der Server erreichbar?',
      error: true,
    });
  }
}
