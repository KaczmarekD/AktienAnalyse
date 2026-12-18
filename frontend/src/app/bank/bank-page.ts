import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatTooltipModule } from '@angular/material/tooltip';

import {
  bankSourcesResource,
  listConnectionsResource,
  listDepotsResource,
} from '../api/@angular/common.gen';
import { endConnection, setBankLink } from '../api/sdk.gen';
import type { BankConnection, BankSync, Depot } from '../api/types.gen';
import { detailOf } from '../depots/controls';
import { DayPipe } from '../shared/format';
import { CONTROLS } from '../shared/glossary/controls';
import { loaded, loadError } from '../shared/resource';
import { ConfirmData, ConfirmDialog } from '../shared/ui/confirm-dialog';
import { AppIcon } from '../shared/ui/icon';
import { Notice, NoticeBox } from '../shared/ui/notice';
import { PageHeader } from '../shared/ui/page-header';
import { AppSection } from '../shared/ui/section';
import { AppState } from '../shared/ui/state';
import { Term } from '../shared/ui/term';
import { BankAccounts, LinkRequest } from './bank-accounts';
import { ConnectionDialog, ConnectionDialogData } from './connection-dialog';
import {
  BANK_CONTROLS,
  CONNECTION_STATUS,
  CONNECTION_STATUS_TIP,
  linkError,
  READ_ONLY,
  sentence,
} from './controls';
import { LinkDialog, LinkDialogData } from './link-dialog';
import { SyncDialog, SyncDialogData } from './sync-dialog';

/** Antworten des web-api mit Grund in ``detail``. */
const REASONED = new Set([404, 409, 422]);

/**
 * Bankverbindungen (/bank, D9.4a, BANK-06 bis 08): je Verbindung eine Karte mit Bank,
 * Anmeldename, Status und den Konten, nur maskiert. Anlegen und Umbenennen im Dialog, Beenden
 * mit Rückfrage, „Bestand abrufen“ öffnet den Abruf mit PIN und Freigabe. Das System liest nur;
 * das steht auf der Seite und bei jeder Verbindung. Ohne angebotene Bank gibt es keine neue.
 * Seit D9.4b lädt sie alle Depots (auch archivierte): An jedem Depotkonto steht das verknüpfte
 * Depot; verknüpfen und die Kasse ändern im ``LinkDialog``, lösen mit Rückfrage.
 */
@Component({
  selector: 'app-bank-page',
  imports: [
    AppIcon,
    AppSection,
    AppState,
    BankAccounts,
    DayPipe,
    MatButtonModule,
    MatTooltipModule,
    NoticeBox,
    PageHeader,
    Term,
  ],
  templateUrl: './bank-page.html',
  styleUrl: './bank-page.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BankPage {
  private readonly dialog = inject(MatDialog);
  protected readonly controls = BANK_CONTROLS;
  protected readonly busyTip = CONTROLS.busy;
  protected readonly status = CONNECTION_STATUS;
  protected readonly statusTip = CONNECTION_STATUS_TIP;
  protected readonly readOnly = READ_ONLY;

  private readonly connectionsResource = listConnectionsResource(() => ({}));
  protected readonly connections = computed(() => loaded(this.connectionsResource));
  protected readonly connectionsError = computed(() =>
    loadError(this.connectionsResource, 'Keine Bankverbindungen gefunden.'),
  );
  private readonly sourcesResource = bankSourcesResource(() => ({}));
  /** Nur Banken: Datei-Formate gehören zum Import im Depot. */
  protected readonly banks = computed(() =>
    (loaded(this.sourcesResource) ?? []).filter((source) => source.kind === 'bank'),
  );
  /** Name der Bank je Quelle; eine Quelle, die der Server nicht mehr anbietet, mit ihrer ID. */
  private readonly names = computed(
    () => new Map((loaded(this.sourcesResource) ?? []).map((source) => [source.id, source.name])),
  );
  protected readonly noBank = computed(
    () => this.sourcesResource.hasValue() && this.banks().length === 0,
  );
  /** F08: warum „Neue Verbindung“ gesperrt ist, sonst undefined. */
  protected readonly createBlocked = computed(() => {
    if (this.sourcesResource.hasValue()) {
      return this.banks().length === 0 ? BANK_CONTROLS.noBank : undefined;
    }
    return this.sourcesResource.error() === undefined
      ? BANK_CONTROLS.createLoading
      : BANK_CONTROLS.createUnavailable;
  });
  /** Der leere Zustand fordert nur zu „Neue Verbindung“ auf, wenn das geht. */
  protected readonly emptyText = computed(() =>
    this.createBlocked() === undefined ? BANK_CONTROLS.empty : BANK_CONTROLS.emptyNoBank,
  );
  /** D9.4b: alle Depots, auch archivierte (sie halten ihr Konto weiter). */
  private readonly depotsResource = listDepotsResource(() => ({
    query: { include_archived: true },
  }));
  protected readonly depots = computed(() => loaded(this.depotsResource));
  protected readonly noDepots = computed(() => this.depotsResource.error() !== undefined);

  /** Je Verbindung die Zahl der Abrufe hier; die Konten laden danach neu. */
  protected readonly syncs = signal<Record<number, number>>({});
  /** Die ID der Verbindung, an der gerade eine Aktion läuft. */
  protected readonly busy = signal<number | undefined>(undefined);
  protected readonly notice = signal<Notice | undefined>(undefined);

  protected bankName(connection: BankConnection): string {
    return this.names().get(connection.source) ?? connection.source;
  }

  protected create(): void {
    // Gesperrt mit disabledInteractive: Der Klick kommt an, öffnet aber nichts
    if (this.createBlocked() !== undefined) {
      return;
    }
    this.openConnection({ banks: this.banks() }, 'Bankverbindung angelegt.');
  }

  protected rename(connection: BankConnection): void {
    if (this.busy() === connection.id) {
      return;
    }
    this.openConnection({ banks: this.banks(), connection }, 'Bankverbindung umbenannt.');
  }

  private openConnection(data: ConnectionDialogData, done: string): void {
    this.notice.set(undefined);
    this.dialog
      .open<ConnectionDialog, ConnectionDialogData, BankConnection>(ConnectionDialog, {
        data,
        autoFocus: 'first-tabbable',
      })
      .afterClosed()
      .subscribe((saved) => {
        if (saved) {
          this.notice.set({ text: done });
          this.connectionsResource.reload();
        }
      });
  }

  protected sync(connection: BankConnection): void {
    if (this.busy() === connection.id) {
      return;
    }
    this.notice.set(undefined);
    this.dialog
      .open<SyncDialog, SyncDialogData, BankSync | undefined>(SyncDialog, {
        data: { connection, bank: this.bankName(connection) },
        autoFocus: 'first-tabbable',
      })
      .afterClosed()
      .subscribe((result) => {
        if (result?.state === 'done') {
          this.syncs.update((counts) => ({
            ...counts,
            [connection.id]: (counts[connection.id] ?? 0) + 1,
          }));
        }
      });
  }

  /** D9.4b: ein Depotkonto verknüpfen oder die Kasse einer Verknüpfung ändern. */
  protected link(connection: BankConnection, request: LinkRequest): void {
    const depots = this.depots();
    if (!depots) {
      return;
    }
    this.notice.set(undefined);
    this.dialog
      .open<LinkDialog, LinkDialogData, Depot | undefined>(LinkDialog, {
        data: { connection, depots, ...request },
        autoFocus: 'first-tabbable',
      })
      .afterClosed()
      .subscribe((depot) => {
        if (depot) {
          this.notice.set({ text: 'Depot verknüpft.' });
          this.depotsResource.reload();
        }
      });
  }

  protected unlink(connection: BankConnection, depot: Depot): void {
    const data: ConfirmData = {
      title: 'Verknüpfung lösen?',
      text: `„${depot.name}“ bekommt danach keine Depotstände mehr von der Bank. Das Depot und seine bisherigen Depotstände bleiben.`,
      confirm: 'Lösen',
      confirmTip: BANK_CONTROLS.unlinkConfirm,
      cancelTip: BANK_CONTROLS.unlinkCancel,
    };
    this.dialog
      .open<ConfirmDialog, ConfirmData, boolean>(ConfirmDialog, { data })
      .afterClosed()
      .subscribe((yes) => {
        if (yes) {
          void this.unlinkNow(connection, depot);
        }
      });
  }

  private async unlinkNow(connection: BankConnection, depot: Depot): Promise<void> {
    this.busy.set(connection.id);
    this.notice.set(undefined);
    const result = await setBankLink({
      path: { depot_id: depot.id },
      body: { connection_id: null, account_id: null, cash_account_id: null },
    });
    this.busy.set(undefined);
    if (result.data) {
      this.notice.set({ text: 'Verknüpfung gelöst.' });
      this.depotsResource.reload();
      return;
    }
    this.notice.set({
      text: linkError(result.response?.status, detailOf(result.error), 'Lösen hat nicht geklappt.'),
      error: true,
    });
  }

  protected end(connection: BankConnection): void {
    if (this.busy() === connection.id) {
      return;
    }
    const data: ConfirmData = {
      title: 'Bankverbindung beenden?',
      text: `„${connection.label}“ ruft danach nichts mehr ab. Eine beendete Verbindung lässt sich nicht wieder aufnehmen; Depots und ihre Depotstände bleiben.`,
      confirm: 'Beenden',
      confirmTip: BANK_CONTROLS.endConfirm,
      cancelTip: BANK_CONTROLS.endCancel,
    };
    this.dialog
      .open<ConfirmDialog, ConfirmData, boolean>(ConfirmDialog, { data })
      .afterClosed()
      .subscribe((yes) => {
        if (yes) {
          void this.endNow(connection);
        }
      });
  }

  private async endNow(connection: BankConnection): Promise<void> {
    this.busy.set(connection.id);
    this.notice.set(undefined);
    const result = await endConnection({ path: { connection_id: connection.id } });
    this.busy.set(undefined);
    if (result.data) {
      this.notice.set({ text: 'Bankverbindung beendet.' });
      this.connectionsResource.reload();
      return;
    }
    const status = result.response?.status;
    const reason =
      status !== undefined && REASONED.has(status) ? detailOf(result.error) : undefined;
    this.notice.set({
      text: `Das hat nicht geklappt. ${reason ? sentence(reason) : 'Ist der Server erreichbar?'}`,
      error: true,
    });
  }
}
