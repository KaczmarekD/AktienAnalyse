// Wertlinie und Renditezerlegung im Titel-Detail (F3.2b, ADR-0011)
import { ChangeDetectionStrategy, Component, LOCALE_ID, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import '../locale';

import type { ValueHistoryV1 } from '../api/types.gen';
import { VALUE_HISTORY } from '../testing/fixtures';
import { controlsWithoutTooltip, headersWithoutScope } from '../testing/tooltips';
import { ValueHistory } from './value-history';

@Component({
  imports: [ValueHistory],
  template: `<app-value-history
    [history]="history()"
    [financial]="financial()"
    [price]="price()"
    currency="EUR"
  />`,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
class Host {
  readonly history = signal<ValueHistoryV1 | null>(VALUE_HISTORY);
  readonly financial = signal(false);
  readonly price = signal<number | null>(50);
}

function render(change?: (host: Host) => void): {
  fixture: ComponentFixture<Host>;
  element: HTMLElement;
} {
  TestBed.configureTestingModule({ providers: [{ provide: LOCALE_ID, useValue: 'de-DE' }] });
  const fixture = TestBed.createComponent(Host);
  change?.(fixture.componentInstance);
  fixture.detectChanges();
  return { fixture, element: fixture.nativeElement as HTMLElement };
}

function plain(element: Element | null | undefined): string {
  return (element?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

/** Zellen einer Zeile, mit Leerzeichen getrennt */
function cells(row: Element): string {
  return Array.from(row.querySelectorAll('th, td')).map(plain).join(' ');
}

function tooltip(
  fixture: ComponentFixture<unknown>,
  element: Element | undefined,
): string | undefined {
  return fixture.debugElement
    .queryAll(By.directive(MatTooltip))
    .find((debug) => debug.nativeElement === element)
    ?.injector.get(MatTooltip)
    .message.replace(/\s/g, ' ');
}

describe('ValueHistory', () => {
  it('draws the price against the lines from earnings and FCF', () => {
    const { fixture, element } = render();
    const svg = element.querySelector('app-value-chart svg[role="img"]');
    expect(svg?.getAttribute('aria-label')).toBe(
      'Kurs von 10,00 auf 40,00, Wert aus Gewinn von 11,00 auf 44,00, ' +
        'Wert aus FCF von 25,00 auf 25,00, 2021 bis 2024',
    );
    // Kurs und zwei Wertlinien; der Buchwert nur bei Finanzwerten
    expect(svg?.querySelectorAll('polyline')).toHaveLength(3);
    expect(plain(element.querySelector('.legend'))).toBe('Kurs Wert aus Gewinn Wert aus FCF');
    const dots = Array.from(svg?.querySelectorAll('circle[data-basis="earnings"]') ?? []);
    expect(dots).toHaveLength(4);
    expect(tooltip(fixture, dots[3])).toBe('31.12.2024: Wert aus Gewinn 44,00 EUR');
    // Die Achse beginnt bei null
    expect(plain(svg?.querySelector('text.axis'))).toBe('0');
  });

  it('says how many fiscal years each line covers and with which multiple', () => {
    const { element } = render();
    expect(plain(element.querySelector('[data-coverage="earnings"]'))).toBe(
      'Wert aus Gewinn: 4 Geschäftsjahre (2021 bis 2024), Median-Kurs-Gewinn-Verhältnis 11,0 aus 4 Jahren.',
    );
    expect(element.querySelector('[data-coverage="fcf"]')).not.toBeNull();
  });

  it('compares todays price with the newest value', () => {
    const { element } = render();
    // 50 gegen 44: 14 % darüber
    expect(plain(element.querySelector('[data-gap]'))).toBe(
      'Der Kurs liegt heute 14 % über dem Wert aus Gewinn zum Geschäftsjahr 2024.',
    );
  });

  it('shows only the book value line for financials', () => {
    const { element } = render((host) => host.financial.set(true));
    const svg = element.querySelector('app-value-chart svg[role="img"]');
    expect(svg?.querySelectorAll('polyline')).toHaveLength(2);
    expect(plain(element.querySelector('.legend'))).toBe('Kurs Wert aus Buchwert');
    const headers = Array.from(element.querySelectorAll('[data-section="fiscal-years"] th'));
    expect(headers.map(plain)).toEqual([
      'Stichtag',
      'Kurs',
      'Buchwert je Aktie',
      'Wert aus Buchwert',
    ]);
  });

  it('leaves the line empty when the history is too short', () => {
    const short: ValueHistoryV1 = {
      ...VALUE_HISTORY,
      lines: [],
      points: VALUE_HISTORY.points?.slice(0, 2),
    };
    const { element } = render((host) => host.history.set(short));
    expect(element.querySelector('app-value-chart')).toBeNull();
    expect(plain(element.querySelector('[data-short]'))).toBe(
      'Zu kurze Historie: Die Wertlinie braucht mindestens drei Geschäftsjahre mit Kurs und ' +
        'positivem Gewinn oder FCF. Gespeichert sind 2 Geschäftsjahre.',
    );
  });

  it('breaks the return down into its parts', () => {
    const { element } = render();
    const rows = Array.from(element.querySelectorAll('[data-section="decomposition"] tr'));
    expect(rows.map(cells)).toEqual([
      'Ausschüttungen 3,0 %',
      'Gewinnwachstum 4,0 %',
      'Aktienanzahl 1,0 %',
      'Bewertungsänderung 0,0 %',
      'Gesamtrendite p. a. 8,0 %',
    ]);
    expect(plain(element.querySelector('[data-section="decomposition"] caption'))).toBe(
      'Je Jahr, Geschäftsjahr 31.12.2021 bis 31.12.2024 (3,0 Jahre)',
    );
  });

  it('says why there is no breakdown', () => {
    const { element } = render((host) =>
      host.history.set({ ...VALUE_HISTORY, decomposition: null }),
    );
    expect(element.querySelector('[data-no-decomposition]')).not.toBeNull();
  });

  it('lists the fiscal years with price, figures and values', () => {
    const { element } = render();
    const rows = Array.from(element.querySelectorAll('[data-section="fiscal-years"] tbody tr'));
    expect(rows.map(cells)).toEqual([
      '31.12.2021 10,00 1,00 11,00 0,50 25,00',
      '30.12.2022 20,00 2,00 22,00 0,50 25,00',
      '29.12.2023 30,00 3,00 33,00 0,50 25,00',
      '31.12.2024 40,00 4,00 44,00 0,50 25,00',
    ]);
  });

  it('waits for the next weekly run without an annual statement', () => {
    const empty: ValueHistoryV1 = { points: [], lines: [], decomposition: null, closes: [] };
    const { element } = render((host) => host.history.set(empty));
    expect(element.querySelector('[data-section="value-chart"]')).toBeNull();
    expect(plain(element.querySelector('[data-empty]'))).toBe(
      'Noch keine Wertlinie: Für diesen Titel ist noch kein Jahresabschluss gespeichert. Er ' +
        'kommt mit dem nächsten Wochenlauf.',
    );
  });

  it('explains every header', () => {
    const { fixture } = render();
    expect(controlsWithoutTooltip(fixture)).toEqual([]);
    expect(headersWithoutScope(fixture)).toEqual([]);
  });
});
