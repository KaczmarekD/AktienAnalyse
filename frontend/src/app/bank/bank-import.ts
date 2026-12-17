import { ChangeDetectionStrategy, Component, computed, input, linkedSignal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatTooltipModule } from '@angular/material/tooltip';

import type { BankImport } from '../api/types.gen';
import { AppIcon } from '../shared/ui/icon';
import { IMPORT_CONTROLS, IMPORT_OUTCOME, IMPORT_TEXT, moreRows, rows, sentence } from './controls';

/**
 * Was aus einem Abruf im Depot wurde (D9.6), im Dialog „Bestand abrufen“ und im Bereich „Bank“
 * des Depots: nicht übernommen mit den Zeilen, die das Depot nicht erkannt hat, und ihrem Grund,
 * mit der Meldung oder weil ein neuerer Abruf schon da war; dazu die Anmerkungen des Abgleichs.
 * Gründe und Anmerkungen können Text der Bank zitieren (nur Text, nie HTML). ``fold``: ab so
 * vielen Zeilen eingeklappt. Ein übernommener Abruf zeigt nur seine Anmerkungen; ob es etwas
 * zu zeigen gibt, sagt ``importShown``.
 */
@Component({
  selector: 'app-bank-import',
  imports: [AppIcon, MatButtonModule, MatTooltipModule],
  template: `
    @let result = item();
    @if (result.outcome !== 'saved') {
      <div
        class="notice"
        [class.notice--error]="result.outcome !== 'outdated'"
        data-bank-import
        [attr.data-outcome]="result.outcome"
      >
        <p>
          <strong>{{ outcomes[result.outcome].label }}:</strong> {{ summary() }}
        </p>
        @if (result.rejected.length) {
          @if (folded()) {
            <button
              matButton
              type="button"
              data-action="toggle-rows"
              [attr.aria-expanded]="open()"
              [matTooltip]="open() ? controls.hideRows : controls.showRows"
              (click)="open.set(!open())"
            >
              <app-icon name="expand_more" />
              {{ text.toggle(result.rejected_total) }}
            </button>
          }
          @if (open()) {
            <ul class="divided-list" data-rejected>
              @for (row of result.rejected; track row.line) {
                <li [attr.data-line]="row.line">
                  <span class="line">{{ text.line(row.line) }}</span> {{ row.reason }}
                </li>
              }
            </ul>
            @if (more()) {
              <p class="hint" data-more>{{ text.more(more()) }}</p>
            }
          }
        }
      </div>
    }
    @if (result.warnings.length) {
      <div class="remarks" data-remarks>
        <p class="hint">{{ text.remarks }}</p>
        <ul class="hint">
          @for (warning of result.warnings; track $index) {
            <li>{{ warning }}</li>
          }
        </ul>
      </div>
    }
  `,
  styles: `
    :host {
      display: flex;
      flex-direction: column;
      gap: var(--va-space-sm);
    }

    .notice {
      flex-direction: column;
      align-items: stretch;
    }

    p,
    ul {
      margin: 0;
    }

    .remarks ul {
      padding-left: var(--va-space-lg);
    }

    .line {
      white-space: nowrap;
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class BankImportResult {
  readonly item = input.required<BankImport>();
  /** Ab so vielen Zeilen eingeklappt; ohne nie. */
  readonly fold = input<number | undefined>(undefined);

  protected readonly outcomes = IMPORT_OUTCOME;
  protected readonly controls = IMPORT_CONTROLS;
  protected readonly text = IMPORT_TEXT;
  protected readonly folded = computed(() => {
    const fold = this.fold();
    return fold !== undefined && this.item().rejected.length >= fold;
  });
  /** Die Zeilen sind sichtbar; eingeklappt erst auf Klick, nach einem neuen Ergebnis wieder zu. */
  protected readonly open = linkedSignal({
    source: this.item,
    computation: () => !this.folded(),
  });
  protected readonly more = computed(() => moreRows(this.item()));
  /** Was geschah, als ein Satz: Zeilen oder Meldung, dann die Erklärung. */
  protected readonly summary = computed(() => {
    const item = this.item();
    const text = IMPORT_OUTCOME[item.outcome].text;
    if (item.outcome === 'rejected') {
      return `${rows(item.rejected_total)} nicht erkannt. ${text}`;
    }
    if (item.outcome === 'failed' && item.message) {
      return `${sentence(item.message)} ${text}`;
    }
    return text;
  });
}
