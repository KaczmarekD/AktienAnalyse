import { formatDate, formatNumber } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  LOCALE_ID,
} from '@angular/core';
import { MatTooltipModule } from '@angular/material/tooltip';

import { DAY } from '../shared/format';

/** Ein Wert an einem Tag (ISO-Datum), z. B. Monatskurs oder Wert eines Geschäftsjahres. */
export interface DayValue {
  day: string;
  value: number;
}

/** Eine Wertlinie im Diagramm: je Geschäftsjahr ein Punkt, die Strichart folgt der Basis. */
export interface ChartLine {
  basis: 'earnings' | 'fcf' | 'book';
  label: string;
  points: DayValue[];
}

// Maße des Zeichenbereichs (viewBox), skaliert mit der Breite
const WIDTH = 640;
const HEIGHT = 240;
const LEFT = 52;
const RIGHT = 12;
const TOP = 12;
const BOTTOM = 26;
const TICKS = 3;

/**
 * Kurs gegen Wertlinie (F3.2b): Monatskurse als durchgezogene Linie in Tinte, je Wertlinie eine
 * eigene Strichart mit einem Punkt je Geschäftsjahr. Bedeutung ohne Farbe: Strichart und Legende
 * unterscheiden die Linien. Die Achse beginnt bei null, damit der Abstand zwischen Kurs und Wert
 * nicht größer aussieht, als er ist. Jeder Punkt hat einen Tooltip, das SVG eine Beschreibung.
 */
@Component({
  selector: 'app-value-chart',
  imports: [MatTooltipModule],
  template: `
    @if (shape(); as shape) {
      <ul class="legend">
        <li>
          <svg class="sample" viewBox="0 0 24 8" aria-hidden="true">
            <line class="price" x1="0" x2="24" y1="4" y2="4" /></svg
          >Kurs
        </li>
        @for (line of shape.lines; track line.basis) {
          <li [attr.data-legend]="line.basis">
            <svg class="sample" viewBox="0 0 24 8" aria-hidden="true">
              <line [class]="'value ' + line.basis" x1="0" x2="24" y1="4" y2="4" />
            </svg>
            {{ line.label }}
          </li>
        }
      </ul>
      <svg [attr.viewBox]="viewBox" role="img" [attr.aria-label]="shape.description">
        @for (tick of shape.ticks; track tick.y) {
          <line
            class="grid"
            [attr.x1]="left"
            [attr.x2]="right"
            [attr.y1]="tick.y"
            [attr.y2]="tick.y"
          />
          <text class="axis" [attr.x]="left - 6" [attr.y]="tick.y + 4" text-anchor="end">
            {{ tick.label }}
          </text>
        }
        @for (year of shape.years; track year.label) {
          <text class="axis" [attr.x]="year.x" [attr.y]="bottom + 18" text-anchor="middle">
            {{ year.label }}
          </text>
        }
        <polyline class="price" [attr.points]="shape.price" />
        @for (line of shape.lines; track line.basis) {
          <polyline [class]="'value ' + line.basis" [attr.points]="line.path" />
        }
        @for (dot of shape.priceDots; track dot.x) {
          <circle class="hit" [attr.cx]="dot.x" [attr.cy]="dot.y" r="6" [matTooltip]="dot.tip" />
        }
        @for (line of shape.lines; track line.basis) {
          @for (dot of line.dots; track dot.x) {
            <circle
              [class]="'dot ' + line.basis"
              [attr.data-basis]="line.basis"
              [attr.cx]="dot.x"
              [attr.cy]="dot.y"
              r="4"
              [matTooltip]="dot.tip"
            />
          }
        }
      </svg>
    } @else {
      <p class="hint">Zu wenige Kurse und Werte für ein Diagramm.</p>
    }
  `,
  styles: `
    :host {
      display: block;
    }

    svg {
      display: block;
      width: 100%;
      height: auto;
    }

    .legend {
      display: flex;
      flex-wrap: wrap;
      gap: var(--va-space-xs) var(--va-space-md);
      margin: 0 0 var(--va-space-xs);
      padding: 0;
      list-style: none;
      font: var(--mat-sys-body-small);
      color: var(--mat-sys-on-surface-variant);

      li {
        display: flex;
        align-items: center;
        gap: var(--va-space-2xs);
      }

      // Strichprobe der Legende, Maß nur hier
      .sample {
        width: 24px;
        height: 8px;
      }
    }

    polyline,
    line.price,
    line.value {
      fill: none;
      stroke-width: 2;
      stroke-linejoin: round;
      stroke-linecap: round;
    }

    .price {
      stroke: var(--mat-sys-on-surface);
    }

    .value {
      stroke: var(--mat-sys-on-surface);
    }

    // Strichart je Basis: Gewinn gestrichelt, FCF gepunktet, Buchwert lang gestrichelt
    .earnings {
      stroke-dasharray: 6 4;
    }

    .fcf {
      stroke-dasharray: 1 4;
    }

    .book {
      stroke-dasharray: 10 4;
    }

    .grid {
      stroke: var(--mat-sys-outline-variant);
      stroke-width: 1;
    }

    .axis {
      fill: var(--mat-sys-on-surface-variant);
      font: var(--mat-sys-body-small);
    }

    .dot {
      stroke: var(--mat-sys-on-surface);
      stroke-width: 2;
      stroke-dasharray: none;
      fill: var(--mat-sys-on-surface);
    }

    // FCF hohl, damit sich Punkte im selben Jahr unterscheiden
    .dot.fcf {
      fill: var(--mat-sys-surface-container-lowest);
    }

    .hit {
      fill: transparent;
      stroke: none;
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ValueChart {
  private readonly locale = inject(LOCALE_ID);

  /** Monatskurse, ältester zuerst */
  readonly closes = input.required<DayValue[]>();
  readonly lines = input.required<ChartLine[]>();
  readonly currency = input<string | null>(null);

  protected readonly viewBox = `0 0 ${WIDTH} ${HEIGHT}`;
  protected readonly left = LEFT;
  protected readonly right = WIDTH - RIGHT;
  protected readonly bottom = HEIGHT - BOTTOM;

  protected readonly shape = computed(() => {
    const closes = this.closes();
    const lines = this.lines().filter((line) => line.points.length > 0);
    if (closes.length < 2 || lines.length === 0) {
      return undefined;
    }
    const times = [...closes, ...lines.flatMap((line) => line.points)].map((p) => time(p.day));
    const start = Math.min(...times);
    const end = Math.max(...times);
    const values = [...closes, ...lines.flatMap((line) => line.points)].map((p) => p.value);
    const { step, top } = scale(Math.max(...values));
    const x = (day: string) =>
      round(LEFT + ((time(day) - start) / (end - start || 1)) * (WIDTH - LEFT - RIGHT));
    const y = (value: number) => round(HEIGHT - BOTTOM - (value / top) * (HEIGHT - TOP - BOTTOM));
    const unit = this.currency() ? ` ${this.currency()}` : '';
    const tip = (day: string, label: string, value: number) =>
      `${formatDate(day, DAY, this.locale)}: ${label} ${this.number(value)}${unit}`;

    const first = new Date(start).getUTCFullYear();
    const last = new Date(end).getUTCFullYear();
    const every = last - first > 8 ? 2 : 1;
    const years = [];
    for (let year = first + 1; year <= last; year += every) {
      years.push({ label: String(year), x: x(`${year}-01-01`) });
    }

    const ticks = [];
    for (let value = 0; value <= top + step / 2; value += step) {
      ticks.push({ y: y(value), label: this.number(value, '1.0-2') });
    }

    const describe = (label: string, points: DayValue[]) =>
      `${label} von ${this.number(points[0].value)} auf ${this.number(points[points.length - 1].value)}`;
    return {
      ticks,
      years,
      price: closes.map((p) => `${x(p.day)},${y(p.value)}`).join(' '),
      priceDots: closes.map((p) => ({
        x: x(p.day),
        y: y(p.value),
        tip: tip(p.day, 'Kurs', p.value),
      })),
      lines: lines.map((line) => ({
        basis: line.basis,
        label: line.label,
        path: line.points.map((p) => `${x(p.day)},${y(p.value)}`).join(' '),
        dots: line.points.map((p) => ({
          x: x(p.day),
          y: y(p.value),
          tip: tip(p.day, line.label, p.value),
        })),
      })),
      description:
        [describe('Kurs', closes), ...lines.map((line) => describe(line.label, line.points))].join(
          ', ',
        ) + `, ${first} bis ${last}`,
    };
  });

  private number(value: number, digits = '1.2-2'): string {
    return formatNumber(value, this.locale, digits);
  }
}

function time(day: string): number {
  return Date.parse(`${day}T00:00:00Z`);
}

/** Runde Schritte für die Achse ab null: 1, 2, 2,5 oder 5 mal einer Zehnerpotenz. */
function scale(max: number): { step: number; top: number } {
  const raw = (max > 0 ? max : 1) / TICKS;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((f) => f * power).find((s) => s >= raw) ?? 10 * power;
  return { step, top: Math.ceil(max / step) * step || step };
}

function round(value: number): number {
  return Math.round(value * 10) / 10;
}
