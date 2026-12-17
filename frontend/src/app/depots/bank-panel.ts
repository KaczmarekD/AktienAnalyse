import { ChangeDetectionStrategy, Component, computed, inject, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatTooltipModule } from '@angular/material/tooltip';
import { RouterLink } from '@angular/router';

import {
  bankSourcesResource,
  connectionAccountsResource,
  depotBankImportsResource,
  listConnectionsResource,
} from '../api/@angular/common.gen';
import type { BankSync, Depot, HistoryEntry } from '../api/types.gen';
import { BankImportResult } from '../bank/bank-import';
import { IMPORT_OUTCOME, importShown, READ_ONLY } from '../bank/controls';
import { SyncDialog, SyncDialogData } from '../bank/sync-dialog';
import { DayTimePipe, MISSING, OrDashPipe } from '../shared/format';
import { loaded } from '../shared/resource';
import { AppIcon } from '../shared/ui/icon';
import { AppSection } from '../shared/ui/section';
import { Term } from '../shared/ui/term';
import { BANK_PANEL, REJECTED_FOLD } from './controls';

/**
 * Bereich „Bank“ eines verknüpften Depots (D9.4b, BANK-06 bis 08): Verbindung, Bank, Depotkonto
 * (maskiert), Kasse und der letzte Stand von der Bank; seit D9.6 der letzte Abruf: Wurde er nicht
 * übernommen, ein Hinweis mit Datum und den Zeilen, die das Depot nicht erkannt hat (ab
 * ``REJECTED_FOLD`` eingeklappt), der Meldung oder dem neueren Abruf. Nach einem Abruf aus dem
 * Bereich lädt er ihn neu. „Bestand von der Bank abrufen“ öffnet den
 * Abruf der Verbindung für dieses Depot (``SyncDialog`` mit ``depot``); nach einem fertigen Abruf
 * meldet ``fetched``, und die Seite lädt neu. Nicht bei einem archivierten Depot, einer beendeten
 * oder fehlenden Verbindung, nicht ohne depot-gateway. Verknüpfen, die Kasse ändern und lösen
 * geht auf der Seite der Bankverbindungen.
 */
@Component({
  selector: 'app-bank-panel',
  imports: [
    AppIcon,
    AppSection,
    BankImportResult,
    DayTimePipe,
    MatButtonModule,
    MatTooltipModule,
    OrDashPipe,
    RouterLink,
    Term,
  ],
  template: `
    @if (depot().bank_link; as link) {
      <app-section heading="Bank" data-bank-panel>
        <dl class="kv-list">
          <dt><app-term key="bank_connection" /></dt>
          <dd data-connection>{{ connection()?.label | orDash }}</dd>
          <dt><app-term key="bank" /></dt>
          <dd data-bank-name>{{ bankName() }}</dd>
          <dt><app-term key="depot_account" /></dt>
          <dd data-depot-account>{{ masked(link.account_id) }}</dd>
          <dt><app-term key="bank_cash" /></dt>
          <dd data-cash>
            {{
              link.cash_account_id
                ? 'Saldo vom Konto ' + masked(link.cash_account_id)
                : texts.cashOff
            }}
          </dd>
          <dt><app-term key="last_bank_state" /></dt>
          <dd data-last-bank>
            @if (lastBank(); as entry) {
              Depotstand {{ entry.version }} vom {{ entry.created_at | dayTime }}
            } @else {
              noch keiner
            }
          </dd>
          @if (lastImport(); as item) {
            <dt><app-term key="bank_import" /></dt>
            <dd data-last-import [attr.data-outcome]="item.outcome">
              {{ outcomes[item.outcome].label }}, Abruf vom {{ item.fetched_at | dayTime }}
            </dd>
          }
        </dl>
        @if (importNotice(); as item) {
          <app-bank-import [item]="item" [fold]="fold" />
        }
        @if (blocked(); as blocked) {
          <p class="hint" role="status" data-bank-state>{{ blocked }}</p>
        }
        <p class="hint" data-read-only="depot">{{ readOnly }}</p>
        <div class="cluster actions">
          @if (!blocked()) {
            <button
              matButton="outlined"
              type="button"
              data-action="bank-sync"
              [matTooltip]="texts.fetch"
              (click)="fetch()"
            >
              <app-icon name="download" />
              Bestand von der Bank abrufen
            </button>
          }
          <a routerLink="/bank">Zu den Bankverbindungen</a>
        </div>
      </app-section>
    }
  `,
  styles: `
    p {
      margin: var(--va-space-sm) 0 0;
    }

    app-bank-import {
      margin-top: var(--va-space-md);
    }

    .actions {
      margin-top: var(--va-space-md);
      align-items: center;
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BankPanel {
  readonly depot = input.required<Depot>();
  /** Der Verlauf des Depots, neuester zuerst; für den letzten Stand von der Bank. */
  readonly history = input<readonly HistoryEntry[] | undefined>(undefined);
  /** Archiviert: kein Abruf. */
  readonly readonly = input(false);
  /** Ein Abruf ist fertig; das Depot hat vielleicht einen neuen Depotstand. */
  readonly fetched = output<void>();

  private readonly dialog = inject(MatDialog);
  protected readonly texts = BANK_PANEL;
  protected readonly readOnly = READ_ONLY;
  protected readonly outcomes = IMPORT_OUTCOME;
  protected readonly fold = REJECTED_FOLD;

  /**
   * Die Resources hängen an der ID, nicht am Objekt der Verknüpfung: Lädt die Seite das Depot
   * neu, kommt ein neues Objekt, und sie sollen dann nicht neu anfragen.
   */
  private readonly connectionId = computed(() => this.depot().bank_link?.connection_id);
  private readonly connectionsResource = listConnectionsResource(() =>
    this.connectionId() === undefined ? undefined : {},
  );
  private readonly sourcesResource = bankSourcesResource(() =>
    this.connectionId() === undefined ? undefined : {},
  );
  private readonly accountsResource = connectionAccountsResource(() => {
    const id = this.connectionId();
    return id === undefined ? undefined : { path: { connection_id: id } };
  });
  /** D9.6: der letzte Abruf; an der ID des Depots, nach einem Abruf neu geladen. */
  private readonly depotId = computed(() => (this.depot().bank_link ? this.depot().id : undefined));
  private readonly importsResource = depotBankImportsResource(() => {
    const id = this.depotId();
    return id === undefined ? undefined : { path: { depot_id: id }, query: { limit: 1 } };
  });
  /** Nur ein Abruf seit der jetzigen Verknüpfung: Eine frühere galt einem anderen Konto. */
  protected readonly lastImport = computed(() => {
    const item = loaded(this.importsResource)?.[0];
    const link = this.depot().bank_link;
    if (!item || !link) {
      return undefined;
    }
    return Date.parse(item.created_at) >= Date.parse(link.linked_at) ? item : undefined;
  });
  protected readonly importNotice = computed(() => {
    const item = this.lastImport();
    return item && importShown(item) ? item : undefined;
  });

  protected readonly connection = computed(() => {
    const id = this.connectionId();
    return loaded(this.connectionsResource)?.find((item) => item.id === id);
  });
  protected readonly bankName = computed(() => {
    const connection = this.connection();
    if (!connection) {
      return MISSING;
    }
    const source = loaded(this.sourcesResource)?.find((item) => item.id === connection.source);
    return source?.name ?? connection.source;
  });
  protected readonly lastBank = computed(() =>
    (this.history() ?? [])
      .filter((entry) => entry.source === 'bank')
      .reduce<HistoryEntry | undefined>(
        (newest, entry) => (newest && newest.version > entry.version ? newest : entry),
        undefined,
      ),
  );
  /** Warum es gerade keinen Abruf gibt; ``undefined``, wenn er geht. */
  protected readonly blocked = computed(() => {
    if (this.readonly()) {
      return BANK_PANEL.archived;
    }
    if (this.connectionsResource.error()) {
      return BANK_PANEL.unavailable;
    }
    const connections = loaded(this.connectionsResource);
    if (!connections) {
      return 'Lade die Bankverbindung …';
    }
    const connection = this.connection();
    if (!connection) {
      return BANK_PANEL.gone;
    }
    return connection.status === 'active' ? undefined : BANK_PANEL.ended;
  });

  protected masked(id: number): string {
    return loaded(this.accountsResource)?.find((account) => account.id === id)?.masked ?? MISSING;
  }

  protected fetch(): void {
    const connection = this.connection();
    const link = this.depot().bank_link;
    if (!connection || !link || this.blocked()) {
      return;
    }
    const depot = this.depot();
    this.dialog
      .open<SyncDialog, SyncDialogData, BankSync | undefined>(SyncDialog, {
        data: {
          connection,
          bank: this.bankName(),
          depot: { id: depot.id, name: depot.name, accountId: link.account_id },
        },
        autoFocus: 'first-tabbable',
      })
      .afterClosed()
      .subscribe((result) => {
        if (result?.state === 'done') {
          this.importsResource.reload();
          this.fetched.emit();
        }
      });
  }
}
