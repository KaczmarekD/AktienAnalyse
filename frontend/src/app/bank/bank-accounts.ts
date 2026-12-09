import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  input,
  untracked,
} from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';

import { connectionAccountsResource } from '../api/@angular/common.gen';
import { DayPipe } from '../shared/format';
import { loaded, loadError } from '../shared/resource';
import { ACCOUNT_KIND } from './controls';

/**
 * Die Konten einer Bankverbindung (D9.4a, D9.1): Depots und Verrechnungskonten, die ein Abruf
 * gesehen hat, nur maskiert („…4711“). ``version`` zählt die Abrufe der Seite; steigt sie,
 * lädt die Liste neu.
 */
@Component({
  selector: 'app-bank-accounts',
  imports: [DayPipe, MatTooltipModule],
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
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BankAccounts {
  readonly connectionId = input.required<number>();
  readonly version = input(0);
  /** Eine beendete Verbindung ruft nicht mehr ab; ohne Konten bleibt sie ohne. */
  readonly active = input(true);

  protected readonly kinds = ACCOUNT_KIND;
  private readonly resource = connectionAccountsResource(() => ({
    path: { connection_id: this.connectionId() },
  }));
  protected readonly accounts = computed(() => loaded(this.resource));
  protected readonly error = computed(() =>
    loadError(this.resource, 'Die Bankverbindung gibt es nicht mehr.'),
  );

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
}
