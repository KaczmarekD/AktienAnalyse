import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { RouterLink } from '@angular/router';

import { setBankLink } from '../api/sdk.gen';
import type { BankAccount, BankConnection, Depot } from '../api/types.gen';
import { detailOf } from '../depots/controls';
import { CONTROLS } from '../shared/glossary/controls';
import { FORM_FIELD_DEFAULTS } from '../shared/ui/form-field';
import { AppIcon } from '../shared/ui/icon';
import { Notice, NoticeBox } from '../shared/ui/notice';
import { BANK_CONTROLS, linkError, READ_ONLY } from './controls';

/** Ein Depotkonto einer Verbindung, ihre Verrechnungskonten und alle Depots des Nutzers. */
export interface LinkDialogData {
  connection: BankConnection;
  /** Das Depotkonto (``kind`` ``depot``). */
  account: BankAccount;
  /** Die Verrechnungskonten derselben Verbindung (``kind`` ``cash``). */
  cashAccounts: readonly BankAccount[];
  /** Alle Depots des Nutzers, auch archivierte: Sie halten ihre Konten weiter. */
  depots: readonly Depot[];
}

/** Ist das Depot mit diesem Depotkonto verknüpft? */
export function linkedTo(depot: Depot, connectionId: number, accountId: number): boolean {
  return (
    depot.bank_link?.connection_id === connectionId && depot.bank_link.account_id === accountId
  );
}

/**
 * Dialog „Mit Depot verknüpfen“ (D9.4b, BANK-08): Ein Depotkonto der Bank bekommt eines der
 * eigenen aktiven Depots ohne Verknüpfung; jeder Abruf der Verbindung ergibt dort einen neuen
 * Depotstand. Die Kasse vom Verrechnungskonto ist ein Schalter, standardmäßig aus (D9.3c); ein
 * Verrechnungskonto, das schon die Kasse eines anderen Depots ist, bietet er nicht an. Ist das
 * Konto schon verknüpft, ändert er nur die Kasse; ein anderes Depot erst nach dem Lösen, damit
 * ein Fehler zwischen Lösen und Verknüpfen keine Lücke lässt. Er speichert selbst und schließt
 * sich mit dem Depot; scheitert es, bleibt er offen und nennt den Grund.
 */
@Component({
  selector: 'app-link-dialog',
  imports: [
    AppIcon,
    MatButtonModule,
    MatDialogModule,
    MatFormFieldModule,
    MatInputModule,
    MatSlideToggleModule,
    MatTooltipModule,
    NoticeBox,
    RouterLink,
  ],
  providers: [FORM_FIELD_DEFAULTS],
  template: `
    <h2 mat-dialog-title>{{ linked ? 'Verknüpfung ändern' : 'Mit Depot verknüpfen' }}</h2>
    <mat-dialog-content>
      <p class="lead">
        Depotkonto <strong>{{ data.account.masked }}</strong> · {{ data.connection.label }}
      </p>
      <p class="notice" data-read-only="dialog">
        <app-icon name="info" />
        {{ readOnly }}
      </p>
      @if (linked) {
        <p data-linked-depot>
          Verknüpft mit <strong>{{ linked.name }}</strong
          >.
        </p>
      } @else if (choices.length === 0) {
        <p class="hint" data-no-depot>
          Kein freies Depot. Lege unter
          <a routerLink="/depots" [mat-dialog-close]="undefined">Meine Depots</a> eines an;
          Beobachtungslisten und schon verknüpfte Depots stehen hier nicht.
        </p>
      } @else {
        <mat-form-field>
          <mat-label>Depot</mat-label>
          <select matNativeControl data-field="depot" (change)="depotId.set(chosen($event))">
            @for (depot of choices; track depot.id) {
              <option [value]="depot.id" [selected]="depot.id === depotId()">
                {{ depot.name }}
              </option>
            }
          </select>
        </mat-form-field>
      }
      <p class="hint">
        Jeder Abruf dieser Verbindung ergibt im Depot einen neuen Depotstand mit dem Bestand der
        Bank. Notizen bleiben, der Einstand auch, wenn die Bank keinen nennt.
      </p>
      <mat-slide-toggle
        data-field="cash"
        disabledInteractive
        [checked]="cashOn()"
        [disabled]="free().length === 0"
        [matTooltip]="cashTip()"
        (change)="cashOn.set($event.checked)"
        >Kasse vom Verrechnungskonto{{
          free().length === 1 ? ' ' + free()[0].masked : ''
        }}</mat-slide-toggle
      >
      @if (cashOn() && free().length > 1) {
        <mat-form-field>
          <mat-label>Verrechnungskonto</mat-label>
          <select matNativeControl data-field="cash-account" (change)="cashId.set(chosen($event))">
            @for (cash of free(); track cash.id) {
              <option [value]="cash.id" [selected]="cash.id === cashAccount()">
                {{ cash.masked }}
              </option>
            }
          </select>
        </mat-form-field>
      }
      @if (data.cashAccounts.length === 0) {
        <p class="hint" data-no-cash>{{ controls.cashNone }}</p>
      } @else if (free().length === 0) {
        <p class="hint" data-cash-taken>{{ controls.cashTaken }}</p>
      } @else {
        <p class="hint">
          Nur ein Saldo in Euro, der nicht im Minus ist, ersetzt die Kasse; sonst bleibt sie.
        </p>
      }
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
        [disabled]="busy() || depotId() === undefined"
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

    p {
      margin: 0;
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class LinkDialog {
  private readonly ref = inject<MatDialogRef<LinkDialog, Depot | undefined>>(MatDialogRef);
  protected readonly data = inject<LinkDialogData>(MAT_DIALOG_DATA);
  protected readonly controls = BANK_CONTROLS;
  protected readonly readOnly = READ_ONLY;

  /** Das Depot, das dieses Konto schon hält. */
  protected readonly linked = this.data.depots.find((depot) =>
    linkedTo(depot, this.data.connection.id, this.data.account.id),
  );
  /** Aktive Depots ohne Verknüpfung; Beobachtungslisten tragen keine Bank. */
  protected readonly choices = this.linked
    ? []
    : this.data.depots.filter(
        (depot) => depot.status === 'active' && depot.kind === 'depot' && !depot.bank_link,
      );
  protected readonly depotId = signal<number | undefined>(this.linked?.id ?? this.choices[0]?.id);

  /** Verrechnungskonten, die kein anderes Depot als Kasse hat (portfolio lehnt sie ab, 409). */
  protected readonly free = computed(() => {
    const target = this.depotId();
    return this.data.cashAccounts.filter(
      (cash) =>
        !this.data.depots.some(
          (depot) =>
            depot.id !== target &&
            depot.bank_link?.connection_id === this.data.connection.id &&
            depot.bank_link.cash_account_id === cash.id,
        ),
    );
  });
  protected readonly cashOn = signal(this.linked?.bank_link?.cash_account_id != null);
  protected readonly cashId = signal<number | undefined>(
    this.linked?.bank_link?.cash_account_id ?? undefined,
  );
  /** Das gewählte Verrechnungskonto, sonst das erste freie. */
  protected readonly cashAccount = computed(() => {
    const free = this.free();
    const id = this.cashId();
    return free.some((cash) => cash.id === id) ? id : free[0]?.id;
  });

  protected readonly busy = signal(false);
  protected readonly notice = signal<Notice | undefined>(undefined);
  /** Gesperrt mit disabledInteractive: die Tooltips nennen den Grund. */
  protected readonly cashTip = computed(() => {
    if (this.free().length > 0) {
      return BANK_CONTROLS.cash;
    }
    return this.data.cashAccounts.length === 0 ? BANK_CONTROLS.cashNone : BANK_CONTROLS.cashTaken;
  });
  protected readonly saveTip = computed(() => {
    if (this.busy()) {
      return CONTROLS.busy;
    }
    return this.depotId() === undefined ? BANK_CONTROLS.saveLinkBlocked : BANK_CONTROLS.saveLink;
  });

  protected chosen(event: Event): number {
    return Number((event.target as HTMLSelectElement).value);
  }

  protected async save(): Promise<void> {
    const target = this.depotId();
    if (target === undefined || this.busy()) {
      return;
    }
    this.busy.set(true);
    this.notice.set(undefined);
    const result = await setBankLink({
      path: { depot_id: target },
      body: {
        connection_id: this.data.connection.id,
        account_id: this.data.account.id,
        cash_account_id: this.cashOn() ? (this.cashAccount() ?? null) : null,
      },
    });
    this.busy.set(false);
    if (result.data) {
      this.ref.close(result.data);
      return;
    }
    this.notice.set({
      text: linkError(result.response?.status, detailOf(result.error)),
      error: true,
    });
  }
}
