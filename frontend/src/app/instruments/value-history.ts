import { formatNumber } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  LOCALE_ID,
} from '@angular/core';

import { MatTooltipModule } from '@angular/material/tooltip';

import type { ValueHistoryV1, ValueLineV1, ValuePointV1 } from '../api/types.gen';

import { DayPipe, NumPipe, PctPipe } from '../shared/format';
import { InfoTip } from '../shared/ui/info-tip';
import { AppSection } from '../shared/ui/section';
import { ChartLine, ValueChart } from './value-chart';

type Basis = ValueLineV1['basis'];

/** Name der Linie, der Basis je Aktie und des Multiples, je Basis */
interface BasisInfo {
  line: string;
  perShare: string;
  multiple: string;
  field: keyof ValuePointV1;
  perShareTip: string;
  lineTip: string;
}

const BASIS: Record<Basis, BasisInfo> = {
  earnings: {
    line: 'Wert aus Gewinn',
    perShare: 'Gewinn je Aktie',
    multiple: 'Kurs-Gewinn-Verhältnis',
    field: 'earnings_per_share',
    perShareTip: 'Gewinn des Geschäftsjahres geteilt durch die Aktienanzahl',
    lineTip: 'Gewinn je Aktie mal dem Median des Kurs-Gewinn-Verhältnisses der eigenen Historie',
  },
  fcf: {
    line: 'Wert aus FCF',
    perShare: 'FCF je Aktie',
    multiple: 'Kurs-FCF-Verhältnis',
    field: 'fcf_per_share',
    perShareTip: 'Free Cashflow des Geschäftsjahres geteilt durch die Aktienanzahl',
    lineTip: 'FCF je Aktie mal dem Median des Kurs-FCF-Verhältnisses der eigenen Historie',
  },
  book: {
    line: 'Wert aus Buchwert',
    perShare: 'Buchwert je Aktie',
    multiple: 'Kurs-Buchwert-Verhältnis',
    field: 'book_per_share',
    perShareTip: 'Eigenkapital zum Stichtag geteilt durch die Aktienanzahl',
    lineTip:
      'Buchwert je Aktie mal dem Median des Kurs-Buchwert-Verhältnisses der eigenen Historie',
  },
};

const TOTAL_TIP =
  'Rendite mit wieder angelegten Dividenden, je Jahr. Sie ist die Summe der Teile darüber.';

/** Teile der Renditezerlegung in der Reihenfolge der Tabelle */
const PARTS = [
  {
    key: 'dividends',
    label: 'Ausschüttungen',
    tip: 'Dividenden, zum Kurs am Ex-Tag wieder angelegt',
  },
  { key: 'earnings_growth', label: 'Gewinnwachstum', tip: 'Wachstum des Gewinns' },
  {
    key: 'share_count',
    label: 'Aktienanzahl',
    tip: 'Rückkäufe erhöhen den Gewinn je Aktie, neue Aktien senken ihn',
  },
  {
    key: 'valuation',
    label: 'Bewertungsänderung',
    tip: 'Änderung des Kurs-Gewinn-Verhältnisses',
  },
] as const;

/**
 * Wertlinie und Renditezerlegung im Titel-Detail (F3.2b, ADR-0011): Kurs gegen Gewinn bzw. FCF je
 * Aktie mal dem Median-Multiple der eigenen Historie, bei Finanzwerten gegen den Buchwert. Darunter,
 * wie viele Geschäftsjahre die Linie abdeckt, und woher die Rendite kam.
 */
@Component({
  selector: 'app-value-history',
  imports: [AppSection, DayPipe, InfoTip, MatTooltipModule, NumPipe, PctPipe, ValueChart],
  template: `
    @if (filled(); as history) {
      <app-section heading="Kurs und Wert" [level]="3" data-section="value-chart">
        <app-info-tip
          sectionInfo
          label="Was zeigt die Wertlinie?"
          text="Der Kurs gegen den Gewinn bzw. Free Cashflow je Aktie mal dem Median-Multiple der eigenen Historie, bei Finanzwerten gegen den Buchwert. Liegt der Kurs darüber, ist der Titel teurer als üblich. Nicht im Score."
        />
        @if (chartLines().length > 0) {
          <app-value-chart [closes]="closes()" [lines]="chartLines()" [currency]="currency()" />
          @for (line of lines(); track line.basis) {
            <p class="hint" [attr.data-coverage]="line.basis">{{ coverage(line) }}</p>
          }
          @if (gap(); as gap) {
            <p class="gap" data-gap>{{ gap }}</p>
          }
        } @else {
          <p class="message" data-short>{{ shortText() }}</p>
        }
      </app-section>

      <div class="parts">
        <app-section heading="Renditezerlegung" [level]="3" data-section="decomposition">
          <app-info-tip
            sectionInfo
            label="Was zeigt die Renditezerlegung?"
            text="Woher die Rendite zwischen zwei Geschäftsjahren kam. Die Teile sind auf ein Jahr gerechnet und ergeben zusammen die Gesamtrendite p. a."
          />
          @if (history.decomposition; as d) {
            <table class="data-table">
              <caption class="hint">
                Je Jahr, Geschäftsjahr
                {{
                  d.start | day
                }}
                bis
                {{
                  d.end | day
                }}
                ({{
                  d.years | num: '1.1-1'
                }}
                Jahre)
              </caption>
              <tbody>
                @for (part of parts; track part.key) {
                  <tr [attr.data-part]="part.key">
                    <th scope="row" [matTooltip]="part.tip">{{ part.label }}</th>
                    <td class="num">{{ d[part.key] | pct }}</td>
                  </tr>
                }
                <tr class="total" data-part="total">
                  <th scope="row" [matTooltip]="totalTip">Gesamtrendite p. a.</th>
                  <td class="num">{{ d.total | pct }}</td>
                </tr>
              </tbody>
            </table>
          } @else {
            <p class="message" data-no-decomposition>
              Keine Zerlegung: Sie braucht zwei Geschäftsjahre mit Kurs und positivem Gewinn,
              mindestens ein Jahr auseinander.
            </p>
          }
        </app-section>

        <app-section heading="Geschäftsjahre" [level]="3" data-section="fiscal-years">
          <table class="data-table">
            <thead>
              <tr>
                <th scope="col" matTooltip="Ende des Geschäftsjahres">Stichtag</th>
                <th
                  scope="col"
                  class="num"
                  matTooltip="Schlusskurs am letzten Handelstag bis zum Stichtag, höchstens 7 Tage davor"
                >
                  Kurs
                </th>
                @for (basis of bases(); track basis) {
                  <th scope="col" class="num" [matTooltip]="basisInfo[basis].perShareTip">
                    {{ basisInfo[basis].perShare }}
                  </th>
                  <th scope="col" class="num" [matTooltip]="basisInfo[basis].lineTip">
                    {{ basisInfo[basis].line }}
                  </th>
                }
              </tr>
            </thead>
            <tbody>
              @for (row of rows(); track row.end) {
                <tr>
                  <td>{{ row.end | day }}</td>
                  <td class="num">{{ row.price | num }}</td>
                  @for (cell of row.cells; track cell.basis) {
                    <td class="num">{{ cell.perShare | num }}</td>
                    <td class="num">{{ cell.value | num }}</td>
                  }
                </tr>
              }
            </tbody>
          </table>
          <p class="hint">
            Beträge je Aktie in {{ currency() ?? 'Handelswährung' }}, Aktienanzahl auf heutige
            Splits umgerechnet.
          </p>
        </app-section>
      </div>
    } @else {
      <p class="message" data-empty>
        Noch keine Wertlinie: Für diesen Titel ist noch kein Jahresabschluss gespeichert. Er kommt
        mit dem nächsten Wochenlauf.
      </p>
    }
  `,
  styles: `
    :host {
      display: block;
    }

    .parts {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(min(100%, 20rem), 1fr));
      gap: var(--va-space-lg);
      margin-top: var(--va-space-md);
    }

    .gap {
      font-weight: var(--va-weight-emphasis);
    }

    .total th,
    .total td {
      border-top: var(--va-rule);
      font-weight: var(--va-weight-emphasis);
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ValueHistory {
  private readonly locale = inject(LOCALE_ID);

  readonly history = input<ValueHistoryV1 | null>(null);
  /** Finanzwert (Branchenregel): nur die Linie aus dem Buchwert */
  readonly financial = input(false);
  /** Heutiger Kurs für den Abstand zur Wertlinie */
  readonly price = input<number | null>(null);
  readonly currency = input<string | null>(null);

  protected readonly parts = PARTS;
  protected readonly basisInfo = BASIS;
  protected readonly totalTip = TOTAL_TIP;

  /** Die Historie, sobald sie mindestens ein Geschäftsjahr hat */
  protected readonly filled = computed(() => {
    const history = this.history();
    return history != null && (history.points?.length ?? 0) > 0 ? history : undefined;
  });
  protected readonly bases = computed<Basis[]>(() =>
    this.financial() ? ['book'] : ['earnings', 'fcf'],
  );
  protected readonly lines = computed(() => {
    const bases = this.bases();
    return (this.history()?.lines ?? []).filter((line) => bases.includes(line.basis));
  });
  protected readonly closes = computed(() =>
    (this.history()?.closes ?? []).map((close) => ({ day: close.day, value: close.close })),
  );
  protected readonly chartLines = computed<ChartLine[]>(() =>
    this.lines().map((line) => ({
      basis: line.basis,
      label: BASIS[line.basis].line,
      points: (line.values ?? []).map((v) => ({ day: v.fiscal_year_end, value: v.value })),
    })),
  );
  protected readonly rows = computed(() => {
    const lines = this.lines();
    return (this.history()?.points ?? []).map((point) => ({
      end: point.fiscal_year_end,
      price: point.price ?? null,
      cells: this.bases().map((basis) => ({
        basis,
        perShare: (point[BASIS[basis].field] as number | null | undefined) ?? null,
        value:
          lines
            .find((line) => line.basis === basis)
            ?.values?.find((v) => v.fiscal_year_end === point.fiscal_year_end)?.value ?? null,
      })),
    }));
  });

  /** Abstand des heutigen Kurses zum jüngsten Wert der ersten Linie */
  protected readonly gap = computed(() => {
    const line = this.lines()[0];
    const latest = line?.values?.at(-1);
    const price = this.price();
    if (latest == null || price == null || latest.value <= 0) {
      return undefined;
    }
    const share = price / latest.value - 1;
    const pct = formatNumber(Math.abs(share) * 100, this.locale, '1.0-0');
    const year = latest.fiscal_year_end.slice(0, 4);
    const where = share >= 0 ? 'über' : 'unter';
    return `Der Kurs liegt heute ${pct} % ${where} dem ${BASIS[line.basis].line} zum Geschäftsjahr ${year}.`;
  });

  protected readonly shortText = computed(() => {
    const years = this.history()?.points?.length ?? 0;
    const basis = this.financial() ? 'Buchwert' : 'Gewinn oder FCF';
    return (
      `Zu kurze Historie: Die Wertlinie braucht mindestens drei Geschäftsjahre mit Kurs und ` +
      `positivem ${basis}. Gespeichert ${years === 1 ? 'ist 1 Geschäftsjahr' : `sind ${years} Geschäftsjahre`}.`
    );
  });

  protected coverage(line: ValueLineV1): string {
    const values = line.values ?? [];
    const first = values[0]?.fiscal_year_end.slice(0, 4);
    const last = values.at(-1)?.fiscal_year_end.slice(0, 4);
    const span = first === last ? first : `${first} bis ${last}`;
    const multiple = formatNumber(line.multiple, this.locale, '1.1-1');
    return (
      `${BASIS[line.basis].line}: ${values.length} Geschäftsjahre (${span}), ` +
      `Median-${BASIS[line.basis].multiple} ${multiple} aus ${line.multiple_years} Jahren.`
    );
  }
}
