import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  input,
  output,
  untracked,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatTooltipModule } from '@angular/material/tooltip';
import { RouterLink } from '@angular/router';

import { connectionAccountsResource } from '../api/@angular/common.gen';
import type { BankAccount, Depot } from '../api/types.gen';
import { DayPipe } from '../shared/format';
import { CONTROLS } from '../shared/glossary/controls';
import { loaded, loadError } from '../shared/resource';
import { ACCOUNT_KIND, BANK_CONTROLS } from './controls';
import { linkedTo } from './link-dialog';

/** Wunsch, ein Depotkonto zu verknüpfen (oder die Kasse zu ändern), mit den Konten dazu. */
export interface LinkRequest {
  account: BankAccount;
  cashAccounts: BankAccount[];
}

/**
 * Die Konten einer Bankverbindung (D9.4a, D9.1): Depots und Verrechnungskonten, die ein Abruf
 * gesehen hat, nur maskiert („…4711“). ``version`` zählt die Abrufe der Seite; steigt sie,
 * lädt die Liste neu. Seit D9.4b mit ``depots`` (alle des Nutzers, auch archivierte): am
 * Depotkonto das verknüpfte Depot mit seiner Kasse, „Mit Depot verknüpfen“, „Ändern“ und
 * „Lösen“; am Verrechnungskonto, wessen Kasse es ist. Ohne ``depots`` (portfolio fehlt) nichts
 * davon. Eine beendete Verbindung verknüpft nicht neu, lösen geht. Ein archiviertes Depot hält
 * sein Konto, lösen erst nach dem Wiederherstellen.
 */
@Component({
  selector: 'app-bank-accounts',
  imports: [DayPipe, MatButtonModule, MatTooltipModule, RouterLink],
  template: `
    @if (accounts(); as accounts) {
      @if (accounts.length === 0) {
        <p class="hint" data-no-accounts>
          {{ active() ? 'Noch keine Konten. Sie kommen mit dem ersten Abruf.' : 'Keine Konten.' }}
        </p>
      } @else {
        <ul class="divided-list">
          @for (account of accounts; track account.id) {
            <li [attr.data-account]="account.id">
              <span class="masked">{{ account.masked }}</span>
              <span
                class="badge badge--muted"
                [attr.data-kind]="account.kind"
                tabindex="0"
                [matTooltip]="kinds[account.kind].tip"
                >{{ kinds[account.kind].label }}</span
              >
              <span class="hint">gesehen seit {{ account.first_seen_at | day }}</span>
              @if (depots()) {
                @if (account.kind === 'depot') {
                  @if (linked().get(account.id); as depot) {
                    <span class="link" data-linked>
                      verknüpft mit
                      <a [routerLink]="['/depots', depot.id]">{{ depot.name }}</a>
                      @if (depot.status === 'archived') {
                        (archiviert)
                      }
                      · Kasse
                      {{
                        depot.bank_link?.cash_account_id
                          ? 'vom Konto ' + maskedOf(depot.bank_link?.cash_account_id)
                          : 'aus'
                      }}
                    </span>
                    @if (depot.status === 'active') {
                      <span class="row-actions">
                        @if (active()) {
                          <button
                            matButton
                            type="button"
                            data-action="link"
                            disabledInteractive
                            [disabled]="busy()"
                            [matTooltip]="busy() ? busyTip : controls.changeLink"
                            (click)="ask(account, accounts)"
                          >
                            Ändern
                          </button>
                        }
                        <button
                          matButton
                          type="button"
                          data-action="unlink"
                          disabledInteractive
                          [disabled]="busy()"
                          [matTooltip]="busy() ? busyTip : controls.unlink"
                          (click)="release(depot)"
                        >
                          Lösen
                        </button>
                      </span>
                    }
                  } @else {
                    <span class="hint" data-unlinked>nicht verknüpft</span>
                    @if (active()) {
                      <span class="row-actions">
                        <button
                          matButton
                          type="button"
                          data-action="link"
                          disabledInteractive
                          [disabled]="busy()"
                          [matTooltip]="busy() ? busyTip : controls.link"
                          (click)="ask(account, accounts)"
                        >
                          Mit Depot verknüpfen
                        </button>
                      </span>
                    }
                  }
                } @else {
                  @for (depot of cashFor().get(account.id) ?? []; track depot.id) {
                    <span class="link" data-cash-for>
                      Kasse von <a [routerLink]="['/depots', depot.id]">{{ depot.name }}</a>
                    </span>
                  }
                }
              }
            </li>
          }
        </ul>
      }
    } @else if (error(); as error) {
      <p class="hint" role="status">{{ error }}</p>
    } @else {
      <p class="hint">Lade die Konten …</p>
    }
  `,
  styles: `
    .masked {
      font-variant-numeric: tabular-nums;
    }

    p {
      margin: 0;
    }

    .row-actions {
      margin-inline-start: auto;
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BankAccounts {
  readonly connectionId = input.required<number>();
  readonly version = input(0);
  /** Eine beendete Verbindung ruft nicht mehr ab; ohne Konten bleibt sie ohne. */
  readonly active = input(true);
  /** D9.4b: alle Depots des Nutzers; ``undefined``, solange sie fehlen. */
  readonly depots = input<readonly Depot[] | undefined>(undefined);
  /** Eine Aktion an dieser Verbindung läuft. */
  readonly busy = input(false);
  readonly link = output<LinkRequest>();
  readonly unlink = output<Depot>();

  protected readonly kinds = ACCOUNT_KIND;
  protected readonly controls = BANK_CONTROLS;
  protected readonly busyTip = CONTROLS.busy;
  private readonly resource = connectionAccountsResource(() => ({
    path: { connection_id: this.connectionId() },
  }));
  protected readonly accounts = computed(() => loaded(this.resource));
  protected readonly error = computed(() =>
    loadError(this.resource, 'Die Bankverbindung gibt es nicht mehr.'),
  );

  /** Je Depotkonto das Depot, das es hält. */
  protected readonly linked = computed(() => {
    const id = this.connectionId();
    const map = new Map<number, Depot>();
    for (const depot of this.depots() ?? []) {
      const accountId = depot.bank_link?.account_id;
      if (accountId !== undefined && linkedTo(depot, id, accountId)) {
        map.set(accountId, depot);
      }
    }
    return map;
  });
  /** Je Verrechnungskonto die Depots, deren Kasse es ist. */
  protected readonly cashFor = computed(() => {
    const id = this.connectionId();
    const map = new Map<number, Depot[]>();
    for (const depot of this.depots() ?? []) {
      const cash = depot.bank_link?.cash_account_id;
      if (depot.bank_link?.connection_id === id && cash != null) {
        map.set(cash, [...(map.get(cash) ?? []), depot]);
      }
    }
    return map;
  });

  constructor() {
    let first = true;
    effect(() => {
      this.version();
      if (first) {
        first = false;
        return;
      }
      untracked(() => this.resource.reload());
    });
  }

  protected maskedOf(id: number | null | undefined): string {
    return this.accounts()?.find((account) => account.id === id)?.masked ?? 'unbekannt';
  }

  protected ask(account: BankAccount, accounts: readonly BankAccount[]): void {
    // Gesperrt mit disabledInteractive: Der Klick kommt an, tut aber nichts
    if (this.busy()) {
      return;
    }
    this.link.emit({
      account,
      cashAccounts: accounts.filter((item) => item.kind === 'cash'),
    });
  }

  protected release(depot: Depot): void {
    if (!this.busy()) {
      this.unlink.emit(depot);
    }
  }
}
